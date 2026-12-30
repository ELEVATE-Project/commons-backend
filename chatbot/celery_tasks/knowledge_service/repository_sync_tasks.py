import time

from celery import shared_task
from django.utils import timezone

from chatbot.models import Company, CompanyBot, Media
from chatbot.models.repository_models import Repository
from chatbot.models.repository_sync_models import RepositorySync
from chatbot.utils.google_drive_sync import fetch_folder_snapshot, plan_sync
from chatbot.utils.repository_deletion import delete_repository_media, media_subtree
from chatbot.utils.repository_tokens import (
    load_repository_credentials, is_repository_auth_error,
    RepositoryAuthenticationRequired,
)
import chatbot.constants.constants as CONSTANTS


def wait_for_sync_indexing(media_id, timeout=CONSTANTS.REPOSITORY_SYNC_INDEXING_TIMEOUT_SECONDS):
    """A 202 vector response is acceptance, not completion; wait for callbacks."""
    deadline = time.monotonic() + timeout
    while True:
        statuses = list(media_subtree([media_id]).values_list('status', flat=True))
        if not statuses or CONSTANTS.MEDIA_STATUS_FAILED in statuses:
            return False
        if all(status in (None, '', CONSTANTS.COMPLETED) for status in statuses):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(CONSTANTS.REPOSITORY_SYNC_INDEXING_POLL_SECONDS)


@shared_task
def sync_google_drive_repository(sync_id, user_id=None):
    # Claim once so duplicate task delivery cannot perform overlapping writes.
    if not RepositorySync.objects.filter(pk=sync_id, status=CONSTANTS.REPOSITORY_SYNC_QUEUED).update(
        status=CONSTANTS.REPOSITORY_SYNC_RUNNING, start_time=timezone.now(),
    ):
        return
    run = RepositorySync.objects.select_related('repository__created_by').get(pk=sync_id)
    repository = run.repository
    started = time.monotonic()
    errors = []
    try:
        from googleapiclient.discovery import build
        from chatbot.celery_tasks.knowledge_service.google_drive_tasks import process_drive_file
        from chatbot.views.Media.google_drive_integration import extract_folder_id, get_default_extraction_bot
        from chatbot.views.Media.save_views import BatchMediaSaveView

        folder_id = extract_folder_id(repository.root_link)
        if not folder_id:
            raise ValueError('Repository does not contain a valid Google Drive folder URL.')
        credentials = load_repository_credentials(repository.pk, user_id=user_id)
        service = build('drive', 'v3', credentials=credentials)
        metadata = service.files().get(
            fileId=folder_id, fields=CONSTANTS.GOOGLE_DRIVE_FOLDER_VALIDATION_FIELDS, supportsAllDrives=True,
        ).execute()
        if metadata.get('trashed') or metadata.get('mimeType') != CONSTANTS.GOOGLE_DRIVE_FOLDER_MIME_TYPE:
            raise ValueError('Repository folder is unavailable; no files were removed.')
        snapshot = fetch_folder_snapshot(
            folder_id, credentials, lambda: load_repository_credentials(repository.pk, user_id=user_id),
        )
        run.total_files_scanned = len(snapshot)
        roots = list(Media.objects.filter(
            repository=repository, parent__isnull=True, source_provider=CONSTANTS.GOOGLE_DRIVE,
        ))
        if any(item.status not in (None, '', CONSTANTS.COMPLETED, CONSTANTS.MEDIA_STATUS_FAILED) for item in roots):
            raise ValueError('Some files are still indexing. Retry sync after indexing finishes.')
        additions, updates, removals = plan_sync(snapshot, roots)
        company = Company.objects.get(pk=repository.org_id)
        bot = CompanyBot.objects.filter(company=company, route=CONSTANTS.DOC_TEXT_EXTRACTOR_ROUTE).first()
        bot = bot or get_default_extraction_bot()
        if (additions or updates) and not bot:
            raise ValueError('No extraction bot is configured for this repository.')
        save_view = BatchMediaSaveView()
        save_view._source_doc_cache = {}
        for index, (file_info, existing) in enumerate(
            [(item, None) for item in additions] + updates
        ):
            result = process_drive_file(
                file_info=file_info, service=service, company=company, company_bot=bot,
                user_profile=repository.created_by, repository_id=str(repository.pk),
                folder_url=repository.root_link, session_id=str(run.pk), save_view=save_view,
                i=index, existing_media_id=existing.pk if existing else None,
            )
            if result.get('error_code') == CONSTANTS.GOOGLE_DRIVE_REAUTH_REQUIRED:
                raise RepositoryAuthenticationRequired()
            if existing and result.get('skipped'):
                result = {**result, 'success': False, 'message': 'Updated file type is unsupported; existing file retained.'}
            nested_failed = any(
                not item.get('success')
                for key in ('subdocument_results', 'source_document_results', 'image_results')
                for item in result.get(key, [])
            ) or save_view.has_failed_subdocuments(result.get('subdocument_results'))
            if result.get('success') and not result.get('skipped') and not nested_failed:
                if not result.get('media_id') or not wait_for_sync_indexing(result['media_id']):
                    result = {**result, 'success': False, 'message': 'Vector indexing failed or timed out; retry sync.'}
            if not result.get('success') or nested_failed:
                run.total_failures += 1
                errors.append(f"{file_info['name']}: {result.get('message', 'Extraction failed')}")
                # A partial PostgreSQL save must be retried even though updated_at advanced.
                failed_id = result.get('media_id') or (existing.pk if existing else None)
                if failed_id:
                    Media.objects.filter(pk=failed_id, repository=repository).update(
                        status=CONSTANTS.MEDIA_STATUS_FAILED,
                    )
            elif not result.get('skipped'):
                if existing:
                    run.files_updated += 1
                else:
                    run.files_added += 1
            run.save(update_fields=['total_files_scanned', 'files_added', 'files_updated', 'total_failures'])

        for item in removals:
            try:
                delete_repository_media(media_subtree([item.pk]))
                run.files_deleted += 1
            except Exception:
                run.total_failures += 1
                errors.append(f'{item.name}: cleanup failed; retained for retry.')
        if errors:
            run.status = CONSTANTS.PARTIAL if run.files_added + run.files_updated + run.files_deleted else CONSTANTS.FAILED
        else:
            run.status = CONSTANTS.COMPLETED
    except Exception as exc:
        run.total_failures += 1
        if is_repository_auth_error(exc) or getattr(getattr(exc, 'resp', None), 'status', None) == 401:
            run.error_code = CONSTANTS.GOOGLE_DRIVE_REAUTH_REQUIRED
            errors.append(CONSTANTS.GOOGLE_DRIVE_REAUTH_MESSAGE)
        else:
            errors.append(str(exc))
        run.status = CONSTANTS.FAILED
    finally:
        run.end_time = timezone.now()
        run.duration_ms = int((time.monotonic() - started) * 1000)
        run.error_message = '\n'.join(errors)[:CONSTANTS.REPOSITORY_SYNC_ERROR_MAX_LENGTH] or None
        run.save()
        values = {
            'last_sync_time': run.end_time,
            'last_error_message': run.error_message, 'updated_at': run.end_time,
            'total_resources': Media.objects.filter(repository=repository, parent__isnull=True).count(),
        }
        if run.status == CONSTANTS.COMPLETED:
            values['last_successful_sync'] = run.end_time
        else:
            values['last_failed_sync'] = run.end_time
        if run.status in (CONSTANTS.COMPLETED, CONSTANTS.PARTIAL):
            values['status'] = run.status
        Repository.objects.filter(pk=repository.pk).update(**values)
    return {'sync_id': str(run.pk), 'status': run.status}
