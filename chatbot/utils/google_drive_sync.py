"""Complete folder snapshots and repository-scoped reconciliation planning."""
import re
from urllib.parse import parse_qs, urlparse

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from chatbot.views.Media.google_drive_changes import GoogleDriveFolderContentsView


import chatbot.constants.constants as CONSTANTS


def drive_file_id(url):
    parsed = urlparse(url or '')
    if parsed.hostname not in (CONSTANTS.GOOGLE_DRIVE_HOSTNAME, CONSTANTS.GOOGLE_DOCS_HOSTNAME):
        return None
    match = re.search(rf'/d/({CONSTANTS.GOOGLE_DRIVE_FILE_ID_PATTERN})(?:/|$)', parsed.path)
    candidate = match.group(1) if match else parse_qs(parsed.query).get('id', [None])[0]
    return candidate if candidate and re.fullmatch(CONSTANTS.GOOGLE_DRIVE_FILE_ID_PATTERN, candidate) else None


def fetch_folder_snapshot(folder_id, credentials, refresh_credentials):
    """Use folder-contents API logic for every page/subfolder; fail closed."""
    api = GoogleDriveFolderContentsView()
    folders = [folder_id]
    visited = set()
    files = {}
    while folders:
        current = folders.pop()
        if current in visited:
            continue
        visited.add(current)
        page_token = None
        seen_tokens = set()
        while True:
            if not credentials.valid:
                credentials = refresh_credentials()
            data = {'folder_id': current}
            if page_token:
                data['page_token'] = page_token
            response = api.fetch_page(credentials.token, data)
            if response.status_code == 401:
                from chatbot.utils.repository_tokens import RepositoryAuthenticationRequired
                raise RepositoryAuthenticationRequired()
            if response.status_code != 200:
                raise ValueError(f'Folder listing failed (HTTP {response.status_code}); no files were removed.')
            payload = response.json()
            if not isinstance(payload, dict) or payload.get('incompleteSearch'):
                raise ValueError('Incomplete Drive listing; no files were removed.')
            entries = payload.get('files')
            if not isinstance(entries, list):
                raise ValueError('Invalid Drive listing; no files were removed.')
            for item in entries:
                if not isinstance(item, dict) or not all(item.get(key) for key in ('id', 'name', 'mimeType')):
                    raise ValueError('Invalid Drive file metadata; no files were removed.')
                if item['mimeType'] == CONSTANTS.GOOGLE_DRIVE_FOLDER_MIME_TYPE:
                    folders.append(item['id'])
                else:
                    modified = parse_datetime(item.get('modifiedTime', ''))
                    if modified is None or timezone.is_naive(modified):
                        raise ValueError('Missing or invalid Drive modification time; no files were removed.')
                    files[item['id']] = item
            page_token = payload.get('nextPageToken')
            if not page_token:
                break
            if not isinstance(page_token, str) or page_token in seen_tokens:
                raise ValueError('Invalid Drive pagination; no files were removed.')
            seen_tokens.add(page_token)
    return files


def plan_sync(snapshot, media):
    """Match source roots by Drive ID, preserving unrelated and nested media."""
    existing = {}
    for item in media:
        file_id = drive_file_id(item.url)
        if file_id is None:
            raise ValueError(f'Media {item.pk} has no identifiable Drive file; sync stopped.')
        if file_id in existing:
            raise ValueError(f'Multiple media rows reference Drive file {file_id}; sync stopped.')
        existing[file_id] = item
    additions = []
    updates = []
    for file_id, metadata in snapshot.items():
        item = existing.get(file_id)
        if item is None:
            additions.append(metadata)
        elif parse_datetime(metadata['modifiedTime']) > item.updated_at or item.status == CONSTANTS.MEDIA_STATUS_FAILED:
            updates.append((metadata, item))
    removed = [item for file_id, item in existing.items() if file_id not in snapshot]
    return additions, updates, removed
