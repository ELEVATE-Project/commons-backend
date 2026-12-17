"""Remove from S3 the original files that Google Drive repository imports saved there.

Run from commons-backend:
    python -m chatbot.scripts.repository_s3_cleanup.clear_repository_files              # all files
    python -m chatbot.scripts.repository_s3_cleanup.clear_repository_files --limit 10   # at most 10 files

Repository imports no longer save the original file to S3; it is downloaded from its Google Drive link when it is
needed. This removes the copies that earlier imports saved. A Media row is cleaned only when all of these hold:
  - source_provider is GOOGLE_DRIVE and it has a stored file (the file column);
  - its url is a Google Drive or Docs link, and the file can be downloaded from it now (only its start is read).
    This also covers subdocuments: one linked from a website has no Drive link, so S3, its only copy, is kept;
  - no other Media row or MediaImage uses the same stored file.
Thumbnails, Markdown copies and extracted images are kept.

For each row, in one transaction, its file column is emptied with QuerySet.update (no re-indexing, updated_at
unchanged), then the S3 object is deleted; if the delete fails, the row keeps its file. When the bucket keeps
versions, every version of the object is deleted, so the space is freed and not just hidden.

The bucket, region and credentials come from .env, as the application uses them: S3_BUCKET_NAME, AWS_REGION,
AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY. The five Google Drive download keys must be set too. Drive is
checked with a fixed 1-second delay between files. Every file's result (deleted, kept with the reason, or an
error) and the totals are logged.
"""
import argparse
import logging
import os
import time
from pathlib import Path

LOGGER = logging.getLogger(__name__)
DRIVE_CHECK_DELAY_SECONDS = 1
S3_ENV_KEYS = ('S3_BUCKET_NAME', 'AWS_REGION', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY')


def readable_size(size):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if size < 1024 or unit == 'GB':
            return f'{size:.0f} {unit}' if unit == 'B' else f'{size:.2f} {unit}'
        size /= 1024


class S3Bucket:
    """The application's S3 bucket, for finding and deleting every version of an object."""

    def __init__(self, client, name):
        self.client = client
        self.name = name
        self.versioned = False

    @classmethod
    def from_env(cls):
        import boto3
        return cls(
            boto3.client(
                's3',
                region_name=os.environ['AWS_REGION'],
                aws_access_key_id=os.environ['AWS_ACCESS_KEY_ID'],
                aws_secret_access_key=os.environ['AWS_SECRET_ACCESS_KEY'],
            ),
            os.environ['S3_BUCKET_NAME'],
        )

    def load_versioning(self):
        """'Enabled' or 'Suspended' when the bucket keeps (or kept) versions, else None."""
        status = self.client.get_bucket_versioning(Bucket=self.name).get('Status')
        self.versioned = status in ('Enabled', 'Suspended')
        return status

    def object_versions(self, key):
        """Every stored version of the object (delete markers included), each with its size; [] when absent."""
        if not self.versioned:
            from botocore.exceptions import ClientError
            try:
                head = self.client.head_object(Bucket=self.name, Key=key)
            except ClientError as e:
                if e.response.get('ResponseMetadata', {}).get('HTTPStatusCode') == 404:
                    return []
                raise
            return [{'version_id': None, 'size': head['ContentLength'], 'is_latest': True}]
        versions = []
        for page in self.client.get_paginator('list_object_versions').paginate(Bucket=self.name, Prefix=key):
            # Prefix also matches longer keys, so only this exact key is kept
            for item in page.get('Versions', []) + page.get('DeleteMarkers', []):
                if item['Key'] == key:
                    versions.append({
                        'version_id': item['VersionId'], 'size': item.get('Size', 0), 'is_latest': item['IsLatest'],
                    })
        return versions

    def delete(self, key, versions):
        """
        Delete the object, with every version, and return the bytes freed. Older versions go first and the
        current one last, so a failure part way leaves the file in place.
        """
        for version in sorted(versions, key=lambda item: item['is_latest']):
            if version['version_id'] is None:
                self.client.delete_object(Bucket=self.name, Key=key)
            else:
                self.client.delete_object(Bucket=self.name, Key=key, VersionId=version['version_id'])
        return sum(version['size'] for version in versions)


def candidate_media(limit=None):
    from chatbot.models.enums import SourceProviderChoices
    from chatbot.models.media_models import Media
    rows = (
        Media.objects.filter(source_provider=SourceProviderChoices.GOOGLE_DRIVE)
        .exclude(file='').exclude(file__isnull=True)
        .only('id', 'name', 'url', 'file', 'media_type', 'organization_id', 'source_provider')
        .order_by('pk')
    )
    return list(rows[:limit] if limit else rows)


def shared_with(media, key):
    """Another Media or MediaImage that uses the same stored file, so it must not be deleted."""
    from django.db.models import Q
    from chatbot.models.media_models import Media, MediaImage
    other = (
        Media.objects.filter(Q(file=key) | Q(markdown_file=key) | Q(thumbnail=key))
        .exclude(pk=media.pk).values_list('pk', flat=True).first()
    )
    if other:
        return f'media {other}'
    image = MediaImage.objects.filter(file=key).values_list('pk', flat=True).first()
    return f'media image {image}' if image else None


def run(bucket, limit=None, drive_delay=DRIVE_CHECK_DELAY_SECONDS):
    from botocore.exceptions import BotoCoreError, ClientError
    from django.db import connection, transaction
    from chatbot.models.media_models import Media
    from chatbot.utils.knowledge_service.media_file_source import (
        MediaFileUnavailable, check_drive_copy, drive_file_id,
    )

    try:
        versioning = bucket.load_versioning()
    except (ClientError, BotoCoreError) as e:
        # Without it, deleting might only hide the files and free no space
        LOGGER.error('Could not read whether bucket %s keeps versions (needs s3:GetBucketVersioning): %s',
                     bucket.name, e)
        return 1
    rows = candidate_media(limit)
    LOGGER.info('Database %s, bucket %s (versioning: %s): %s Drive-imported files with an S3 copy',
                connection.settings_dict['NAME'], bucket.name, versioning or 'never enabled', len(rows))
    counts = {'deleted': 0, 'kept': 0, 'error': 0}
    freed = 0
    next_drive_check = 0

    for media in rows:
        key = media.file.name
        try:
            kept_reason = None
            if not drive_file_id(media.url):
                kept_reason = 'no Google Drive link'
            else:
                kept_reason = shared_with(media, key)
                kept_reason = kept_reason and f'the stored file is also used by {kept_reason}'
            if not kept_reason:
                time.sleep(max(0, next_drive_check - time.monotonic()))
                try:
                    check_drive_copy(media)
                except MediaFileUnavailable as e:
                    kept_reason = f'not downloadable from Google Drive: {e}'
                finally:
                    next_drive_check = time.monotonic() + drive_delay
            if kept_reason:
                counts['kept'] += 1
                LOGGER.info('media %s kept: %s', media.pk, kept_reason)
                continue

            versions = bucket.object_versions(key)
            with transaction.atomic():
                # QuerySet.update: Media.save would index the file again
                if not Media.objects.filter(pk=media.pk, file=key).update(file=''):
                    counts['kept'] += 1
                    LOGGER.info('media %s kept: its file changed while this ran', media.pk)
                    continue
                # A failed delete raises, and the row keeps its file
                freed_now = bucket.delete(key, versions)
            counts['deleted'] += 1
            freed += freed_now
            LOGGER.info('media %s deleted: %s (%s freed)%s', media.pk, key, readable_size(freed_now),
                        '; the S3 object was already gone' if not versions else '')
        except (ClientError, BotoCoreError) as e:
            counts['error'] += 1
            LOGGER.error('media %s not cleaned, it keeps its file: S3: %s', media.pk, e)

    LOGGER.info('Complete: %s deleted, %s kept, %s errors; %s freed',
                counts['deleted'], counts['kept'], counts['error'], readable_size(freed))
    if counts['deleted']:
        LOGGER.info('The bucket size in the AWS console (S3 storage metrics) is updated about once a day')
    return 1 if counts['error'] else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--limit', type=int, help='At most this many files. Without it, all files are cleaned.')
    args = parser.parse_args()

    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[3] / '.env')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    missing = [name for name in S3_ENV_KEYS if not os.environ.get(name)]
    if missing:
        parser.error(f"{', '.join(missing)} not set in .env")
    if os.environ.get('STORAGE_CLOUD_PROVIDER', 'AWS').upper() != 'AWS':
        parser.error('STORAGE_CLOUD_PROVIDER in .env is not AWS; this cleans S3 only')

    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'shikshalokam_mohini.settings')
    import django
    django.setup()
    from chatbot.utils.knowledge_service.media_file_source import missing_drive_download_settings
    missing = missing_drive_download_settings()
    if missing:
        # Without them a cleaned file could not be downloaded again for indexing
        parser.error(f"Google Drive downloads are not set up: {', '.join(missing)} not set in .env")
    return run(S3Bucket.from_env(), args.limit)


if __name__ == '__main__':
    raise SystemExit(main())
