import os
import tempfile
import time
import uuid

from celery import shared_task
from django.core.cache import cache

from chatbot.celery_tasks.knowledge_service.tag_tasks import get_auto_extracted_data
from chatbot.models import CompanyBot, FileTypeChoices, Profile
from chatbot.utils.knowledge_service.auto_tag_utils import TagProcessor
from chatbot.utils.knowledge_service.base.extraction_config import MAX_UPLOAD_FILE_SIZE_MB
from chatbot.utils.knowledge_service.cache_manager import CacheManager
from chatbot.utils.tracing.langfuse_client import leaf_span, stage_trace, update_trace_output
from chatbot.views.Media.save_views import BatchMediaSaveView
import chatbot.constants.constants as CONSTANTS
import chatbot.constants.dialogue_messages as MESSAGES

def _get_status_cache_key(session_id):
    return CacheManager.get_cache_key(session_id, 'google_drive_import', 'status')


def _set_import_status(session_id, payload):
    cache.set(_get_status_cache_key(session_id), payload, timeout=7200)


def _merge_extraction_result(item, ai_result):
    if not isinstance(ai_result, dict):
        return item

    enhanced = ai_result.get('enhanced_data')
    if not isinstance(enhanced, dict):
        enhanced = {}

    # Support both response shapes:
    # - current AI extractor output with top-level summary/title/description
    # - older or nested output under enhanced_data
    source = ai_result

    # Extract tags from multiple possible field names
    raw_tags = source.get('tags') or source.get('auto_tags') or enhanced.get('tags') or enhanced.get('auto_tags') or []
    item['auto_tags'] = [
        tag.get('text') if isinstance(tag, dict) else tag
        for tag in raw_tags
    ]

    title = source.get('title') or enhanced.get('title')
    summary = source.get('summary') or enhanced.get('summary')
    description = source.get('description') or enhanced.get('description')

    if title:
        item['title'] = title
    if summary:
        item['summary'] = summary
    if description:
        item['description'] = description
    if 'extracted_text' in source or 'extracted_text' in enhanced:
        item['extracted_text'] = source.get('extracted_text') or enhanced.get('extracted_text') or ''
    if source.get('media_type') or enhanced.get('media_type'):
        item['media_type'] = source.get('media_type') or enhanced.get('media_type')

    key_values = source.get('key_values') or enhanced.get('enhanced_key_values')
    if isinstance(key_values, list):
        item['key_values'] = key_values
    if isinstance(source.get('subdocument'), list) or isinstance(enhanced.get('subdocument'), list):
        item['subdocument'] = source.get('subdocument') if isinstance(source.get('subdocument'), list) else enhanced.get('subdocument')
    if isinstance(source.get('failed_links'), list) or isinstance(enhanced.get('failed_links'), list):
        item['failed_links'] = source.get('failed_links') if isinstance(source.get('failed_links'), list) else enhanced.get('failed_links')
    if isinstance(source.get('images'), list) or isinstance(enhanced.get('images'), list):
        item['images'] = source.get('images') if isinstance(source.get('images'), list) else enhanced.get('images')
    if isinstance(source.get('url'), list) or isinstance(enhanced.get('url'), list):
        item['url'] = source.get('url') if isinstance(source.get('url'), list) else enhanced.get('url')
    if isinstance(source.get('source_documents'), list) or isinstance(enhanced.get('source_documents'), list):
        item['source_documents'] = source.get('source_documents') if isinstance(source.get('source_documents'), list) else enhanced.get('source_documents')

    return item


def _failed_file_entry(result, file_id, file_name, file_size, file_url):
    """
    What the repository keeps about a file the import failed on. The reason is kept as it was raised, for
    developers; the repository listing shows users a message in its place (chatbot.utils.repository_failures).
    """
    return {
        'name': file_name,
        'size': file_size,
        'source_file_id': file_id,
        'source_url': file_url,
        'reason': (result.get('message') or '')[:CONSTANTS.MEDIA_FAILED_REASON_MAX_LENGTH],
        # A file with a Media row was saved, so it failed when it was handed to the Vector service
        'stage': (
            CONSTANTS.REPOSITORY_FAILURE_STAGE_INDEXING if result.get('media_id')
            else CONSTANTS.REPOSITORY_FAILURE_STAGE_IMPORT
        ),
        'media_id': result.get('media_id'),
    }


def _format_item_for_save(item, organization_slug):
    filename = item.get('filename') or ''
    filename_base = os.path.splitext(filename)[0] if filename else ''
    display_name = filename_base or item.get('name') or item.get('title')
    ai_title = str(item.get('title')).strip() if (item.get('title') and str(item.get('title')).strip()) else display_name
    fallback_description = f"Extracted from {item['filename']}" if item.get('filename') else ''
    summary = item.get('summary')
    description = item.get('description')
    final_description = summary.strip() if isinstance(summary, str) and summary.strip() else (
        description.strip() if isinstance(description, str) and description.strip() else fallback_description
    )

    return {
        'filename': item.get('filename'),
        'file_index': item.get('file_index'),
        'file_key': item.get('file_key'),
        'name': ai_title,
        'title': ai_title,
        'summary': final_description,
        'description': final_description,
        'media_type': item.get('media_type'),
        'priority': item.get('priority') or 'P1',
        'organization_slug': organization_slug,
        'organization_id': item.get('organization_id'),
        'extracted_text': item.get('extracted_text') or item.get('exact_content') or '',
        'key_values': item.get('key_values') or [],
        'auto_tags': item.get('auto_tags') or [],
        'manual_tags': item.get('manual_tags') or [],
        'subdocument': item.get('subdocument') or [],
        'source_documents': item.get('source_documents') or [],
        'images': item.get('images') or [],
        'source_url': item.get('source_url'),
        'source_provider': item.get('source_provider'),
        'repository_id': item.get('repository_id'),
        'source_folder_url': item.get('source_folder_url'),
        'source_file_id': item.get('source_file_id'),
    }


@shared_task
def process_google_drive_import(
    *,
    session_id,
    folder_url,
    folder_id,
    company_id=None,
    company_bot_id=None,
    profile_id=None,
    repository_id=None,
    user_id=None,
):
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    from chatbot.models import Company, Media
    from chatbot.models.repository_models import Repository
    from chatbot.views.Media.google_drive_integration import (
        download_drive_file,
        get_all_files_in_folder,
        get_default_extraction_bot,
        is_drive_file_public,
        probe_drive_item_access,
        resolve_company_from_import,
        roll_up_repository_indexing_failures,
        upsert_repository_from_drive_import,
    )

    _set_import_status(session_id, {
        'status': 'STARTED',
        'message': 'Google Drive import queued.',
        'session_id': session_id,
    })

    with stage_trace(
        'google_drive_import',
        session_id=str(repository_id) if repository_id else session_id,
        user_id=str(profile_id) if profile_id else None,
        metadata={
            'folder_url': folder_url,
            'folder_id': folder_id,
            'company_id': company_id,
            'repository_id': repository_id,
        },
        input={'folder_url': folder_url, 'folder_id': folder_id},
    ) as stage_span:
        try:
            if repository_id:
                from chatbot.utils.repository_tokens import load_repository_credentials
                credentials = load_repository_credentials(repository_id, user_id=user_id)
            else:
                raise ValueError('Google Drive credentials are unavailable.')
            service = build('drive', 'v3', credentials=credentials)
        except Exception as exc:
            message = f'Failed to initialize Google Drive client: {exc}'
            _set_import_status(session_id, {
                'status': CONSTANTS.FAILED,
                'message': message,
                'session_id': session_id,
            })
            return {
                'session_id': session_id,
                'repository_id': repository_id,
                'successful': 0,
                'failed': 0,
                'error': message,
            }
        company = resolve_company_from_import(company_id)
        company_bot = CompanyBot.objects.filter(id=company_bot_id).first() if company_bot_id else None
        if not company_bot and company:
            company_bot = CompanyBot.objects.filter(company=company, route='/tag_extractor').first()
        company_bot = company_bot or get_default_extraction_bot()
        user_profile = Profile.objects.filter(id=profile_id).first() if profile_id else None

        if not company_bot:
            _set_import_status(session_id, {
                'status': CONSTANTS.FAILED,
                'message': MESSAGES.NO_COMPANY_BOT_FOR_DRIVE_IMPORT_MESSAGE,
                'session_id': session_id,
            })
            if repository_id:
                upsert_repository_from_drive_import(
                    folder_url=folder_url,
                    folder_meta={'id': folder_id},
                    company=company,
                    repository_id=repository_id,
                    status=CONSTANTS.FAILED,
                    total_resources=0,
                    error_message=MESSAGES.NO_COMPANY_BOT_FOR_DRIVE_IMPORT_MESSAGE,
                    created_by=user_profile,
                    updated_by=user_profile,
                )
            return

        try:
            folder_meta = service.files().get(
                fileId=folder_id,
                fields="id, name, mimeType, permissions"
            ).execute()
            if not is_drive_file_public(folder_id, folder_meta):
                _set_import_status(session_id, {
                    'status': CONSTANTS.FAILED,
                    'message': MESSAGES.NOT_PUBLIC_DRIVE_FOLDER_MESSAGE,
                    'session_id': session_id,
                })
                # A non-public folder must not leave a repository row behind; remove
                # the IN-PROGRESS row created when the import was queued.
                if repository_id:
                    Repository.objects.filter(id=repository_id).delete()
                return
        except HttpError as exc:
            # Drive answers 404 both for ids that don't exist and for folders the
            # user has no access to; a private folder must report as not public.
            if probe_drive_item_access(folder_id) == CONSTANTS.DRIVE_ACCESS_PRIVATE:
                _set_import_status(session_id, {
                    'status': CONSTANTS.FAILED,
                    'message': MESSAGES.NOT_PUBLIC_DRIVE_FOLDER_MESSAGE,
                    'session_id': session_id,
                })
                # A non-public folder must not leave a repository row behind; remove
                # the IN-PROGRESS row created when the import was queued.
                if repository_id:
                    Repository.objects.filter(id=repository_id).delete()
                return
            _set_import_status(session_id, {
                'status': CONSTANTS.FAILED,
                'message': f'Failed to read Google Drive folder: {exc}',
                'session_id': session_id,
            })
            if repository_id:
                upsert_repository_from_drive_import(
                    folder_url=folder_url,
                    folder_meta={'id': folder_id},
                    company=company,
                    repository_id=repository_id,
                    status=CONSTANTS.FAILED,
                    total_resources=0,
                    error_message=f'Failed to read Google Drive folder: {exc}',
                    created_by=user_profile,
                    updated_by=user_profile,
                )
            return

        try:
            all_files = get_all_files_in_folder(service, folder_id)
        except HttpError as exc:
            _set_import_status(session_id, {
                'status': CONSTANTS.FAILED,
                'message': f'Failed to read Google Drive folder: {exc}',
                'session_id': session_id,
            })
            if repository_id:
                upsert_repository_from_drive_import(
                    folder_url=folder_url,
                    folder_meta=folder_meta,
                    company=company,
                    repository_id=repository_id,
                    status=CONSTANTS.FAILED,
                    total_resources=0,
                    error_message=f'Failed to read Google Drive folder: {exc}',
                    created_by=user_profile,
                    updated_by=user_profile,
                )
            return

        if not all_files:
            _set_import_status(session_id, {
                'status': CONSTANTS.FAILED,
                'message': MESSAGES.EMPTY_DRIVE_FOLDER_MESSAGE,
                'session_id': session_id,
            })
            # An empty folder must not leave a repository row behind; remove the
            # IN-PROGRESS row created when the import was queued.
            if repository_id:
                Repository.objects.filter(id=repository_id).delete()
            return

        save_view = BatchMediaSaveView()
        save_view._source_doc_cache = {}
        processed_results = []
        failed_files = []
        imported_files = {}

        for i, file_info in enumerate(all_files):
            result = process_drive_file(
                file_info=file_info, service=service, company=company, company_bot=company_bot,
                user_profile=user_profile, repository_id=repository_id, folder_url=folder_url,
                session_id=session_id, save_view=save_view, i=i,
            )
            if not result.get('skipped'):
                processed_results.append(result)
                # The name, size and link the repository keeps for the file. Drive gives no size for
                # native Google Docs/Sheets/Slides.
                file_id, file_name = file_info['id'], file_info['name']
                file_size = int(file_info.get('size') or 0) or None
                file_url = f"{CONSTANTS.HTTPS_PROTOCOL}{CONSTANTS.GOOGLE_DRIVE_HOSTNAME}/file/d/{file_id}/view?usp=sharing"
                if result.get('media_id'):
                    imported_files[str(result['media_id'])] = {'name': file_name, 'size': file_size}
                if not result.get('success'):
                    failed_files.append(_failed_file_entry(result, file_id, file_name, file_size, file_url))

        success_count = sum(1 for result in processed_results if result.get('success'))
        failed_count = len(processed_results) - success_count
        # Unsupported files were skipped before processing, so they never count as failed.
        if not success_count:
            final_status = CONSTANTS.FAILED
            error_message = MESSAGES.DRIVE_IMPORT_ALL_FAILED_MESSAGE
        elif failed_count:
            final_status = CONSTANTS.PARTIAL
            error_message = MESSAGES.DRIVE_IMPORT_PARTIAL_MESSAGE.format(
                failed_count=failed_count, total_count=len(processed_results)
            )
        else:
            final_status = CONSTANTS.COMPLETED
            error_message = None

        repository = upsert_repository_from_drive_import(
            folder_url=folder_url,
            folder_meta=folder_meta,
            company=company,
            repository_id=repository_id,
            status=final_status,
            total_resources=len(all_files),
            error_message=error_message,
            failed_files=failed_files,
            imported_files=imported_files,
            created_by=user_profile,
            updated_by=user_profile,
        )
        if repository:
            # Link the saved files to the repository, so an indexing failure reported later rolls up to it
            media_ids = [result['media_id'] for result in processed_results if result.get('media_id')]
            Media.objects.filter(id__in=media_ids).update(repository=repository)
            # Counts the indexing failures the Vector service reported while the import was running
            final_status = roll_up_repository_indexing_failures(repository.id) or final_status

        _set_import_status(session_id, {
            'status': final_status,
            'message': f'Google Drive import finished. {success_count} succeeded, {failed_count} failed.',
            'session_id': session_id,
            'repository_id': str(repository.id) if repository else None,
            'results': processed_results,
        })

        update_trace_output({
            'status': final_status,
            'successful': success_count,
            'failed': failed_count,
            'repository_id': str(repository.id) if repository else None,
        })

        return {
            'session_id': session_id,
            'repository_id': str(repository.id) if repository else None,
            'successful': success_count,
            'failed': failed_count,
        }


def process_drive_file(*, file_info, service, company, company_bot, user_profile,
                       repository_id, folder_url, session_id, save_view, i=0,
                       existing_media_id=None):
    """Use the same download, AI extraction, and persistence flow for import and sync."""
    from chatbot.views.Media.google_drive_integration import download_drive_file

    file_id = file_info['id']
    original_name = file_info['name']
    file_url = f"{CONSTANTS.HTTPS_PROTOCOL}{CONSTANTS.GOOGLE_DRIVE_HOSTNAME}/file/d/{file_id}/view?usp=sharing"

    # Skip clearly unsupported files before downloading them. Extensionless
    # files (e.g. native Google Docs) pass here and are re-checked after the
    # export MIME type is known below.
    if '.' in original_name:
        prelim_ext = original_name.rsplit('.', 1)[-1].lower()
        if not FileTypeChoices.is_valid_extension(prelim_ext):
            print(
                f"[DriveImport] Ignoring unsupported file '{original_name}' "
                f"(extension: '{prelim_ext}')"
            )
            return {'success': True, 'skipped': True}

    tmp_path = None
    with leaf_span(
        f'process_file:{file_id} {original_name}',
        input={'file_id': file_id, 'file_name': original_name},
    ) as file_span:
        try:
            # Drive gives the size before download; native Google Docs/Sheets/Slides have none
            file_size = int(file_info.get('size') or 0)
            if file_size > MAX_UPLOAD_FILE_SIZE_MB * 1024 * 1024:
                raise ValueError(
                    f"File size ({file_size / (1024 * 1024):.2f} MB) "
                    f"exceeds the {MAX_UPLOAD_FILE_SIZE_MB} MB limit"
                )
            metadata, content = download_drive_file(service, file_id)
            file_url = metadata.get('webViewLink') or file_url
            original_mime_type = metadata.get('mimeType', '')
            exported_mime_type = CONSTANTS.GOOGLE_EXPORT_MIME_TYPES.get(original_mime_type, original_mime_type)
            if '.' in original_name:
                extension = original_name.rsplit('.', 1)[-1].lower()
            else:
                # No extension (e.g. native Google Docs/Sheets/Slides that were
                # exported). Derive the extension from the exported MIME type.
                mime_to_ext = {
                    str(mime): ext.lstrip('.')
                    for mime, ext in FileTypeChoices.get_extension_mapping().items()
                }
                extension = mime_to_ext.get(exported_mime_type, '')

            # Only allow the supported document types. Any other file is ignored
            # entirely — do not process, cache, or persist it.
            if not FileTypeChoices.is_valid_extension(extension):
                print(
                    f"[DriveImport] Ignoring unsupported file '{original_name}' "
                    f"(extension: '{extension or 'none'}')"
                )
                return {'success': True, 'skipped': True}

            # Ensure the filename carries the resolved extension.
            if '.' not in original_name:
                original_name = f"{original_name}.{extension}"

            with tempfile.NamedTemporaryFile(delete=False, suffix=f".{extension}") as tmp:
                tmp.write(content)
                tmp_path = tmp.name

            file_index = int(time.time() * 1000000) + i
            file_key = CacheManager.cache_file_content(
                content=content,
                name=original_name,
                size=len(content),
                session_id=session_id,
                file_index=file_index,
            )

            master_tags = TagProcessor.get_master_tags(
                company=company,
                other_params=company_bot.other_params if company_bot else None,
            )
            other_data = {
                'master_tag': master_tags,
                'original_filename': original_name,
                'repository_id': repository_id,
            }

            actual_media_type = FileTypeChoices.get_mime_from_extension(extension) or FileTypeChoices.TXT.value
            base_name = original_name.rsplit('.', 1)[0] if '.' in original_name else original_name
            item = {
                'filename': original_name,
                'file_index': file_index,
                'name': base_name,
                'media_type': actual_media_type,
                'description': f'Extracted from {original_name}',
                'priority': 'P1',
                'tags': [],
                'manual_tags': [],
                'auto_tags': [],
                'key_values': [],
                'subdocument': [],
                'images': [],
                'failed_links': [],
                'organization': company.name if company else '',
                'organization_slug': company.slug if company else '',
                'organization_id': company.id if company else None,
                'source_url': file_url,
                'source_provider': CONSTANTS.GOOGLE_DRIVE,
                'repository_id': repository_id,
                'source_folder_url': folder_url,
                'source_file_id': file_id,
                'file_key': file_key,
                'status': 'success',
                'session_id': session_id,
            }

            ai_result = get_auto_extracted_data(
                file_path=tmp_path,
                company_bot_id=company_bot.id,
                file_extension=extension,
                other_data=other_data,
            )
            if not isinstance(ai_result, dict) or not ai_result or ai_result.get('error') or ai_result.get('success') is False:
                raise ValueError('AI extraction failed; the file was not saved.')
            item = _merge_extraction_result(item, ai_result)

            result = save_view.save_single_item_with_vector_db_wait_safe(
                item_data=_format_item_for_save(item, company.slug if company else ''),
                company_bot_id=company_bot.id,
                user_profile=user_profile,
                session_id=session_id,
                bypass_similarity=existing_media_id is not None,
                existing_media_id=existing_media_id,
            )
            if file_span:
                file_span.update(output=result)
            return result
        except Exception as exc:
            from chatbot.utils.repository_tokens import is_repository_auth_error
            auth_failed = is_repository_auth_error(exc) or getattr(getattr(exc, 'resp', None), 'status', None) == 401
            if file_span:
                file_span.update(level='ERROR', status_message=str(exc))
            return {
                'error_code': CONSTANTS.GOOGLE_DRIVE_REAUTH_REQUIRED if auth_failed else None,
                'success': False,
                'filename': original_name,
                'message': CONSTANTS.GOOGLE_DRIVE_REAUTH_MESSAGE if auth_failed else str(exc),
                'file_index': i,
                'session_id': session_id,
            }
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)
