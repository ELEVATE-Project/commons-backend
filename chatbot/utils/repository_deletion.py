"""Repository file resolution and retryable cleanup shared by preview and delete."""
from contextvars import ContextVar

from django.db import transaction
from rest_framework.exceptions import APIException

cleaned_media_ids = ContextVar('repository_cleaned_media_ids', default=frozenset())


class RepositoryConflict(APIException):
    status_code = 409
    default_detail = 'Wait for the repository import to finish before deleting it.'


class RepositoryCleanupError(APIException):
    status_code = 502
    default_detail = 'File cleanup failed. The repository was retained; retry deletion.'


def repository_files(repository):
    """Resolve persisted repository membership and nested extracted documents."""
    from chatbot.models.media_models import Media
    import chatbot.constants.constants as constants

    if repository.status.upper() in ('IN-PROGRESS', 'STARTED', 'PENDING', 'QUEUED'):
        raise RepositoryConflict()
    if repository.syncs.filter(status__in=constants.REPOSITORY_SYNC_ACTIVE_STATUSES).exists():
        raise RepositoryConflict()
    if repository.provider_type != constants.GOOGLE_DRIVE:
        raise RepositoryConflict('Only Google Drive repository deletion is supported.')

    ids = set(Media.objects.filter(repository=repository).values_list('pk', flat=True))
    # Include nested extracted/source documents, even for older imports.
    frontier = ids.copy()
    while frontier:
        children = set(Media.objects.filter(parent_id__in=frontier).values_list('pk', flat=True)) - ids
        ids.update(children)
        frontier = children
    return Media.objects.filter(pk__in=ids).order_by('id')


@transaction.atomic
def delete_repository_media(files):
    """Remove a media subtree only after successful vector and asset cleanup."""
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
    finally:
        cleaned_media_ids.reset(token)
    return len(media)


@transaction.atomic
def delete_repository(repository, files):
    count = delete_repository_media(files)
    repository.delete()
    return count


def media_subtree(root_ids):
    from chatbot.models import Media

    ids = set(root_ids)
    frontier = ids.copy()
    while frontier:
        frontier = set(Media.objects.filter(parent_id__in=frontier).values_list('pk', flat=True)) - ids
        ids.update(frontier)
    return Media.objects.filter(pk__in=ids)
