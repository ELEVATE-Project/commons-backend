"""Associate media with public Google Drive repositories within each organization.

Run from commons-backend:
    python -m chatbot.scripts.repository_backfill.backfill_media_repository --dry-run
    python -m chatbot.scripts.repository_backfill.backfill_media_repository [--org-id 123]

Uses gdown without API keys, OAuth, or saved cookies. Request spacing is configured
by GOOGLE_DRIVE_REPOSITORY_REQUEST_DELAY_SECONDS, default 1 second. Each HTTP
request timeout is configured by GOOGLE_DRIVE_REPOSITORY_REQUEST_TIMEOUT_SECONDS,
default 30 seconds. Failed requests are not retried.
Only public content is visible. No files are downloaded. Each repository is fetched
and applied independently, matching media only in its own organization. A failed
fetch skips only that repository. Existing matching associations are corrected;
unmatched rows are retained. Repositories are processed in primary-key order; if
multiple repositories in one organization contain the same file, the last
successfully processed repository wins.
With --dry-run, Drive is still queried and proposed changes are logged, but no
database updates or row locks are performed. Both modes write fetched IDs to
a uniquely named repository_file_ids_<UTC timestamp>_<suffix>.json beside this
script. Each run creates a new file, then updates it after each repository fetch.
Files from previous runs are preserved.
"""
import argparse
from datetime import datetime, timezone
from contextlib import nullcontext
import importlib
import json
import logging
import math
import os
import re
import time
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

import requests

LOGGER = logging.getLogger(__name__)
OUTPUT_DIR = Path(__file__).resolve().parent


def drive_id(url):
    parsed = urlparse(url or '')
    if parsed.hostname not in ('drive.google.com', 'docs.google.com'):
        return None
    match = re.search(r'/(?:folders|d)/([A-Za-z0-9_-]+)(?:/|$)', parsed.path)
    value = match.group(1) if match else parse_qs(parsed.query).get('id', [None])[0]
    return value if value and re.fullmatch(r'[A-Za-z0-9_-]+', value) else None


class ThrottledSession(requests.Session):
    """Apply request spacing and a timeout without retrying failed requests."""

    def __init__(self, delay, timeout=30):
        super().__init__()
        self.delay = delay
        self.timeout = timeout
        self.next_request = 0

    def request(self, method, url, **kwargs):
        time.sleep(max(0, self.next_request - time.monotonic()))
        try:
            kwargs['timeout'] = self.timeout
            response = super().request(method, url, **kwargs)
            if response.ok:
                return response
            try:
                reasons = {entry.get('reason') for entry in
                           response.json().get('error', {}).get('errors', [])}
            except (ValueError, AttributeError, TypeError):
                reasons = set()
            raise RuntimeError(f'Drive HTTP {response.status_code}; reasons={sorted(reasons, key=str)}')
        except (requests.Timeout, requests.ConnectionError):
            raise RuntimeError('Drive request timed out or could not connect') from None
        finally:
            self.next_request = time.monotonic() + self.delay


class PublicDriveClient:
    def __init__(self, delay, timeout=30):
        self.delay = delay
        self.timeout = timeout
        self.next_request = 0

    def file_ids(self, root_link):
        import gdown
        root_id = drive_id(root_link)
        if not root_id:
            raise ValueError('Invalid Google Drive root_link')
        if '/d/' in urlparse(root_link).path:
            raise ValueError('Repository root_link must point to a Drive folder')
        # gdown 6.0.0 has no public session/timeout argument for folder discovery.
        # Scope its session factory replacement to this standalone, serial call.
        folder_module = importlib.import_module('gdown.download_folder')
        with ThrottledSession(self.delay, self.timeout) as session:
            session.next_request = self.next_request

            def make_session(*, proxy=None, use_cookies=False, user_agent=None):
                if use_cookies:
                    raise ValueError('Authenticated cookies are disabled')
                if user_agent:
                    session.headers['User-Agent'] = user_agent
                return session, None

            with patch.object(folder_module, '_get_session', make_session):
                try:
                    files = gdown.download_folder(
                        id=root_id, quiet=True, skip_download=True, use_cookies=False,
                    )
                except gdown.exceptions.DownloadError as exc:
                    raise RuntimeError(f'gdown could not list folder {root_id}: {exc}') from exc
                finally:
                    self.next_request = session.next_request
        if files is None:
            raise RuntimeError(f'gdown could not list folder {root_id}')
        return {file.id for file in files}


def create_file_ids_path():
    """Reserve a timestamped filename; a random suffix prevents collisions."""
    timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    with tempfile.NamedTemporaryFile(
        dir=OUTPUT_DIR, prefix=f'repository_file_ids_{timestamp}_',
        suffix='.json', delete=False,
    ) as output:
        return Path(output.name)


def save_file_ids(snapshot, output_path):
    """Atomically checkpoint discovery results beside the script."""
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', dir=output_path.parent,
            prefix='.repository_file_ids-', suffix='.tmp', delete=False,
        ) as output:
            temporary_path = Path(output.name)
            json.dump(snapshot, output, indent=2, ensure_ascii=False)
            output.write('\n')
        temporary_path.replace(output_path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def run(client, dry_run=False, org_id=None):
    from django.db import transaction
    from django.db.models import Q
    from chatbot.models.media_models import Media
    from chatbot.models.repository_models import Repository

    if dry_run:
        LOGGER.info('Dry run: fetching Drive details and previewing changes; database writes are disabled')
    repositories = Repository.objects.filter(provider_type='GOOGLE_DRIVE')
    if org_id is not None:
        repositories = repositories.filter(org_id=org_id)
    repositories = list(repositories.order_by('pk'))
    snapshot = {
        'dry_run': dry_run,
        'org_id_filter': org_id,
        'repositories': {
            str(repository.pk): {
                'org_id': repository.org_id,
                'root_link': repository.root_link,
                'status': 'not_fetched',
                'file_ids': [],
            }
            for repository in repositories
        },
    }
    output_path = create_file_ids_path()
    save_file_ids(snapshot, output_path)
    LOGGER.info('Saving fetched file IDs to %s', output_path)
    total, failures = 0, 0
    for repository in repositories:
        organization_id = repository.org_id
        try:
            file_ids = client.file_ids(repository.root_link)
        except (RuntimeError, ValueError, KeyError, requests.RequestException) as exc:
            snapshot['repositories'][str(repository.pk)].update(status='failed', error=str(exc))
            save_file_ids(snapshot, output_path)
            LOGGER.error('Skipping repository %s (org %s): %s', repository.pk, organization_id, exc)
            failures += 1
            continue
        snapshot['repositories'][str(repository.pk)].update(
            status='success', file_ids=sorted(file_ids),
        )
        save_file_ids(snapshot, output_path)
        LOGGER.info('Repository %s (org %s): %s file IDs fetched from Google Drive',
                    repository.pk, organization_id, len(file_ids))
        # organization_id is the owning organization, unlike sharing mappings.
        candidates = Media.objects.filter(organization_id=organization_id).filter(
            Q(source_provider='GOOGLE_DRIVE') | Q(source_provider__isnull=True) | Q(source_provider=''))
        with nullcontext() if dry_run else transaction.atomic():
            rows = candidates if dry_run else candidates.select_for_update()
            ids = []
            for pk, url, current_repository in rows.values_list('pk', 'url', 'repository_id').iterator():
                if drive_id(url) in file_ids and current_repository != repository.pk:
                    ids.append(pk)
            if not dry_run:
                for offset in range(0, len(ids), 1000):
                    # QuerySet.update avoids Media.save's vector indexing side effects.
                    candidates.filter(pk__in=ids[offset:offset + 1000]).update(repository_id=repository.pk)
        total += len(ids)
    LOGGER.info('%s: %s media row updates; %s failed repositories',
                'Dry run' if dry_run else 'Complete', total, failures)
    return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dry-run', action='store_true',
                        help='Fetch Drive details and log proposed changes without database writes.')
    parser.add_argument('--org-id', type=int)
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[3] / '.env')
    try:
        delay = float(os.getenv('GOOGLE_DRIVE_REPOSITORY_REQUEST_DELAY_SECONDS', '1'))
        if not math.isfinite(delay) or delay <= 0:
            raise ValueError
    except ValueError:
        parser.error('GOOGLE_DRIVE_REPOSITORY_REQUEST_DELAY_SECONDS must be a positive finite number')
    try:
        timeout = float(os.getenv('GOOGLE_DRIVE_REPOSITORY_REQUEST_TIMEOUT_SECONDS', '30'))
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError
    except ValueError:
        parser.error('GOOGLE_DRIVE_REPOSITORY_REQUEST_TIMEOUT_SECONDS must be a positive finite number')
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'shikshalokam_mohini.settings')
    import django
    django.setup()
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    return run(PublicDriveClient(delay, timeout), args.dry_run, args.org_id)


if __name__ == '__main__':
    raise SystemExit(main())
