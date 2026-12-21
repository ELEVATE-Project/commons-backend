from celery import shared_task
from django.db import transaction
import os
from chatbot.models import LLMProvider
from chatbot.utils.database_util import update_single_file, delete_single_file, upsert_single_file, \
    is_document_indexed, VECTOR_STATUS_TRACKED
import logging

from chatbot.utils.knowledge_service.media_file_source import MediaFileUnavailable, get_media_file_content
from chatbot.utils.knowledge_service.openai_vector_store.vector_store_utils import upload_file_to_openai, \
    add_file_to_vector_store, delete_file_from_vector_store

logger = logging.getLogger('django')
S3_BASE_URL = os.getenv('S3_MEDIA_URL')
# Read once at import, so a changed value needs a Celery worker restart
THEME_SYNC_MAX_RETRIES = int(os.getenv('THEME_SYNC_MAX_RETRIES', 5))
THEME_SYNC_RETRY_BASE_SECONDS = int(os.getenv('THEME_SYNC_RETRY_BASE_SECONDS', 15))


class ThemeSyncDecision:
    DONE = 'done'
    RETRY = 'retry'
    FAIL = 'fail'


def decide_theme_sync(status_code):
    if 200 <= status_code < 300:
        return ThemeSyncDecision.DONE
    if status_code in (408, 429) or status_code >= 500:
        return ThemeSyncDecision.RETRY
    return ThemeSyncDecision.FAIL


def prepare_vector_db_data(media_id, company_slug=None):
    """Helper method to prepare data for vector DB operations"""
    from chatbot.models import KeyValue, Media, Company
    media = Media.objects.get(id=media_id)
    kvs = KeyValue.objects.filter(media=media)
    company_obj = None
    if company_slug:
        company_obj = Company.objects.filter(slug=company_slug).first()
    company_obj = company_obj or media.organization

    metadata = {
        'source': 'file',
        'url': str(media.url) if media.url is not None else S3_BASE_URL + media.file.name,
        'markdown_url':  "" if not media.markdown_file else S3_BASE_URL + media.markdown_file.name,
        'company': company_obj.slug,
        'created_at': str(media.created_at),
        'type': media.media_type,
        'priority': media.priority,
        'updated_at': str(media.updated_at)
    }

    # From storage, or from Google Drive for a file imported from there, which is not saved to storage
    file_name, file_content = get_media_file_content(media)
    metadata['file_size'] = len(file_content)

    # Add organization_url if organization exists
    if company_obj and company_obj.url:
        metadata['organization_url'] = company_obj.url

    for kv in kvs:
        metadata[kv.key] = kv.value
    metadata['tags'] = list(media.tags.values_list('name', flat=True))

    return media, file_name, file_content, metadata


def record_indexing_reply(media, status_code, response_text):
    """
    Act on the reply to sending the file, when statuses are tracked; returns status_code.
    202: the Vector service indexes in the background, and its callbacks set the status.
    Any other 2xx: indexed without a callback (an older Vector service, or the OpenAI store), so the
    status is cleared to not tracked. Anything else: FAILED, which can mark its repository PARTIAL.
    """
    if not VECTOR_STATUS_TRACKED or status_code == 202:
        return status_code
    from chatbot.models import Media
    if isinstance(status_code, int) and 200 <= status_code < 300:
        Media.update_status(media.id, None, media.updated_at)
    else:
        record_indexing_failure(media, f"Vector DB returned status {status_code}: {response_text}")
    return status_code


def record_indexing_failure(media, reason):
    """FAILED with the reason, when statuses are tracked; a FAILED file can mark its repository PARTIAL."""
    logger.error(f"[VectorIndex] media_id={media.id} indexing FAILED: {reason}")
    if not VECTOR_STATUS_TRACKED:
        return
    from chatbot.models import Media
    from chatbot.constants.constants import MEDIA_STATUS_FAILED
    if Media.update_status(media.id, MEDIA_STATUS_FAILED, media.updated_at, reason=reason) and media.repository_id:
        from chatbot.views.Media.google_drive_integration import roll_up_repository_indexing_failures
        roll_up_repository_indexing_failures(media.repository_id)


@shared_task
@transaction.atomic
def save_in_vector_db(media_id, company_slug=None):
    from chatbot.models.media_models import Media

    # Hold the row lock through publication so repository cleanup waits for us.
    # A queued task that starts after deletion must not publish stale data.
    if not Media.objects.select_for_update().filter(pk=media_id).first():
        return 404
    print(f"Save in vector for media_id: {media_id}, company_slug: {company_slug}")
    try:
        media, file_name, file_content, metadata = prepare_vector_db_data(
            media_id=media_id,
            company_slug=company_slug
        )
    except MediaFileUnavailable as e:
        # A Google Drive file that was deleted or made private cannot be indexed
        record_indexing_failure(Media.objects.get(pk=media_id), f"File not available: {e}")
        return 404
    if media and media.company_bot and media.company_bot.provider == LLMProvider.OPENAI:
        status_code, upload_response = upload_file_to_openai(
            file_name=file_name, file_content=file_content
        )
        if status_code != 200 or not upload_response:
            return record_indexing_reply(media, 500, 'OpenAI file upload failed')

        file_id = upload_response.get("id")
        if not file_id:
            logger.error("OpenAI upload succeeded but file_id missing")
            return record_indexing_reply(media, 500, 'OpenAI upload succeeded but file_id missing')

        from chatbot.models.media_models import Media
        Media.objects.filter(id=media.id).update(
            external_file_id=file_id
        )
        media.refresh_from_db()

        status_code, vector_response = add_file_to_vector_store(
            media=media, metadata=metadata
        )

        return record_indexing_reply(media, status_code, vector_response)
    else:
        status_code, response_text = upsert_single_file(file_name, file_content, metadata, media)
        print(status_code, response_text)
        return record_indexing_reply(media, status_code, response_text)


@shared_task
@transaction.atomic
def update_in_vector_db(media_id, company_slug=None):
    from chatbot.models.media_models import Media

    if not Media.objects.select_for_update().filter(pk=media_id).first():
        return 404
    print('Update in vector for media_id: {}'.format(media_id))
    media, file_name, file_content, metadata = prepare_vector_db_data(
        media_id=media_id,
        company_slug=company_slug
    )
    status_code, response_text = update_single_file(media_id, file_name, file_content, metadata, media)
    print("Updated in vector DB:", status_code, response_text)
    return status_code

@shared_task
def delete_from_vector_db(media_id):
    print('Deleting from vector for media_id: {}'.format(media_id))
    from chatbot.models import Media

    try:
        media = Media.objects.get(id=media_id)
    except Media.DoesNotExist:
        return 404

    if media.company_bot and media.company_bot.provider == LLMProvider.OPENAI:
        status_code, response = delete_file_from_vector_store(
            media=media
        )

        return status_code
    else:
        company_slug = media.organization.slug if media and media.organization else None
        status_code, response_text = delete_single_file(media_id, company_slug)
        print(status_code, response_text)
        return status_code


@shared_task(bind=True, max_retries=3)
def generate_media_preview(self, media_id):
    """
    Generate preview/thumbnail for uploaded media
    """
    import tempfile
    from chatbot.models import Media

    try:
        from chatbot.utils.media_preview import ThumbnailGenerator
        from django.core.files.base import ContentFile
        from io import BytesIO

        media = Media.objects.get(id=media_id)

        temp_file = None

        if not media.file:
            # A file imported from Google Drive is not in storage; its thumbnail is made from the Drive copy
            try:
                file_name, file_content = get_media_file_content(media)
            except MediaFileUnavailable as e:
                logger.info(f"No file found for media_id {media_id}: {e}")
                return None
            temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(file_name)[1])
            temp_file.write(file_content)
            temp_file.close()
            file_path = temp_file.name
        else:
            try:
                file_path = media.file.path
            except (NotImplementedError, AttributeError):
                logger.info(f"File is on S3, downloading for media_id {media_id}")
                temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(media.file.name)[1])
                media.file.open('rb')
                temp_file.write(media.file.read())
                media.file.close()
                temp_file.close()
                file_path = temp_file.name

        thumbnail = ThumbnailGenerator.generate_thumbnail(file_path)

        if thumbnail:
            buffer = BytesIO()
            thumbnail.save(buffer, format='JPEG', quality=85)
            buffer.seek(0)

            filename = f"thumb_{media.id}.jpg"
            media.thumbnail.save(filename, ContentFile(buffer.getvalue()), save=False)

            Media.objects.filter(pk=media.id).update(thumbnail=media.thumbnail)

            logger.info(f"Successfully generated preview for media_id {media_id}")
            return f"Preview generated for {media.name}"
        else:
            logger.info(f"Could not generate preview for media_id {media_id}")
            return None

    except Media.DoesNotExist:
        logger.error(f"Media with id {media_id} does not exist")
        return None
    except Exception as e:
        logger.error(f"Error generating preview for media_id {media_id}: {str(e)}")
        raise self.retry(exc=e, countdown=60)
    finally:
        if temp_file and os.path.exists(temp_file.name):
            try:
                os.unlink(temp_file.name)
            except Exception as e:
                logger.info(f"Could not delete temp file: {str(e)}")


@shared_task(bind=True, max_retries=THEME_SYNC_MAX_RETRIES)
def sync_media_theme_to_vector_db(self, media_id):
    from chatbot.models.media_models import Media

    log_prefix = f"[ThemeClassifier] media_id={media_id}"
    media = Media.objects.select_related('organization', 'company_bot').filter(id=media_id).first()
    if not media:
        logger.warning(f"{log_prefix} vector sync skipped: media not found")
        return None
    if not (media.company_bot and media.company_bot.provider):
        logger.warning(f"{log_prefix} vector sync skipped: media has no company bot or provider")
        return None

    attempt = self.request.retries + 1
    can_retry = self.request.retries < self.max_retries
    countdown = THEME_SYNC_RETRY_BASE_SECONDS * (2 ** self.request.retries)
    # update_in_vector_db replaces an existing document; a new upload's first indexing may still be running.
    if is_document_indexed(media_id) is False:
        if can_retry:
            logger.info(f"{log_prefix} vector sync waiting for the first indexing attempt={attempt} retry_in={countdown}s")
            raise self.retry(countdown=countdown)
        logger.error(f"{log_prefix} vector sync failed: document is not in the vector DB, nothing to update")
        return None

    theme_code = media.primary_theme_id
    company_slug = media.organization.slug if media.organization else None
    try:
        status_code = update_in_vector_db(media_id, company_slug)
    except Exception as e:
        logger.exception(f"{log_prefix} vector sync failed theme={theme_code!r}: {e}")
        return None
    decision = decide_theme_sync(status_code)

    if decision == ThemeSyncDecision.DONE:
        logger.info(f"{log_prefix} vector sync done theme={theme_code!r} status={status_code} attempt={attempt}")
        return status_code

    if decision == ThemeSyncDecision.RETRY and can_retry:
        logger.warning(
            f"{log_prefix} vector sync pending theme={theme_code!r} status={status_code} "
            f"attempt={attempt} retry_in={countdown}s"
        )
        raise self.retry(countdown=countdown)

    logger.error(f"{log_prefix} vector sync failed theme={theme_code!r} status={status_code} attempt={attempt}")
    return status_code
