"""Repository file resolution and retryable cleanup shared by preview and delete."""
from contextvars import ContextVar
from urllib.parse import parse_qs, urlparse

from django.db import transaction
from rest_framework.exceptions import APIException

cleaned_media_ids = ContextVar('repository_cleaned_media_ids', default=frozenset())


class RepositoryConflict(APIException):
    status_code = 409
    default_detail = 'Wait for the repository import to finish before deleting it.'


class RepositoryCleanupError(APIException):
    status_code = 502
    default_detail = 'File cleanup failed. The repository was retained; retry deletion.'


class RepositoryDriveConnectionRequired(RepositoryConflict):
    default_detail = {
        'detail': 'Connect Google Drive to identify the files in this older repository. No import is needed. After connecting, click Delete again to review the files.',
        'code': 'google_drive_connection_required',
    }


def drive_file_id(url):
    parsed = urlparse(url or '')
    if parsed.hostname not in ('drive.google.com', 'docs.google.com'):
        return None
    parts = parsed.path.split('/')
    if 'd' in parts:
        index = parts.index('d') + 1
        if index < len(parts):
            return parts[index]
    return parse_qs(parsed.query).get('id', [None])[0]


def repository_files(repository, request):
    from chatbot.models.media_models import Media
    import chatbot.constants.constants as constants

    if repository.status.upper() in ('IN-PROGRESS', 'STARTED', 'PENDING', 'QUEUED'):
        raise RepositoryConflict()
    if repository.provider_type != constants.GOOGLE_DRIVE:
        raise RepositoryConflict('Only Google Drive repository deletion is supported.')

    ids = set(Media.objects.filter(repository=repository).values_list('pk', flat=True))
    if not repository.files_tracked:
        from chatbot.models.repository_models import Repository

        # Older imports did not retain the folder association. Resolve only
        # unassigned Google Drive files in this organization, never by name.
        from chatbot.views.Media.google_drive_integration import (
            extract_folder_id, get_drive_service, get_all_files_in_folder,
        )
        try:
            service = get_drive_service(request)
            if service is None:
                raise RepositoryDriveConnectionRequired()
            folder_id = extract_folder_id(repository.root_link)
            if not folder_id:
                raise RepositoryConflict('The repository has an invalid Google Drive folder URL.')
            remote_ids = {item['id'] for item in get_all_files_in_folder(service, folder_id, strict=True)}
            # A Drive file can occur in multiple legacy imports, potentially
            # for different bots. Only a unique repository match establishes
            # ownership of an unassigned Media row.
            other_repositories = Repository.objects.filter(
                org_id=repository.org_id,
                provider_type=constants.GOOGLE_DRIVE,
                files_tracked=False,
            ).exclude(pk=repository.pk)
            for root_link in other_repositories.values_list('root_link', flat=True):
                other_folder_id = extract_folder_id(root_link)
                if not other_folder_id:
                    raise RepositoryConflict('A legacy repository has an invalid Google Drive folder URL.')
                remote_ids.difference_update(
                    item['id'] for item in get_all_files_in_folder(service, other_folder_id, strict=True)
                )
        except RepositoryConflict:
            raise
        except Exception as exc:
            raise RepositoryCleanupError('Could not list all Drive files. The repository was retained.') from exc
        candidates = Media.objects.filter(
            organization_id=repository.org_id,
            source_provider=constants.GOOGLE_DRIVE,
            repository__isnull=True,
        ).values_list('pk', 'url')
        ids.update(pk for pk, url in candidates if drive_file_id(url) in remote_ids)

    # Include nested extracted/source documents, even for older imports.
    frontier = ids.copy()
    while frontier:
        children = set(Media.objects.filter(parent_id__in=frontier).values_list('pk', flat=True)) - ids
        ids.update(children)
        frontier = children
    return Media.objects.filter(pk__in=ids).order_by('id')


@transaction.atomic
def delete_repository(repository, files):
    from chatbot.celery_tasks.knowledge_service.media_tasks import delete_from_vector_db

    # Wait for vector writers and keep queued writers blocked until the rows
    # are removed. Use a fresh queryset even if the preview evaluated files.
    media = list(files.select_for_update().order_by('pk'))
    # Do not delete database records until every external cleanup succeeds.
    # External deletion is idempotent; a partial failure can be retried.
    try:
        for item in media:
            result = delete_from_vector_db(item.pk)
            if not isinstance(result, int) or not (200 <= result < 300 or result == 404):
                raise RepositoryCleanupError()
        for item in media:
            assets = [item.file, item.markdown_file, item.thumbnail]
            assets.extend(image.file for image in item.images.all())
            for asset in assets:
                if asset and asset.name:
                    asset.storage.delete(asset.name)
    except RepositoryCleanupError:
        raise
    except Exception as exc:
        raise RepositoryCleanupError() from exc

    token = cleaned_media_ids.set(frozenset(item.pk for item in media))
    try:
        files.delete()
        repository.delete()
    finally:
        cleaned_media_ids.reset(token)
    return len(media)
