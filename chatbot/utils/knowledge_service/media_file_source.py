"""
Where a Media file's bytes come from. A file in storage (S3) is read from there. A file imported from Google Drive
is not saved to storage: it is downloaded again from its public Drive link whenever it is needed (indexing,
re-indexing after an edit, its thumbnail and theme classification).
"""
import re
from urllib.parse import parse_qs, urlparse

import requests
from django.utils.text import slugify

import chatbot.constants.constants as CONSTANTS

# The file id in a Drive or Docs link: .../d/<id>/... or ...?id=<id>
DRIVE_FILE_ID_PATTERN = re.compile(r'/d/([A-Za-z0-9_-]+)')
# How much of a file check_drive_copy reads: enough to tell it can be downloaded, without downloading all of it
DRIVE_CHECK_BYTES = 64 * 1024


class MediaFileUnavailable(Exception):
    """The file is not in storage and could not be downloaded from Google Drive."""


def drive_file_id(url):
    """The Google Drive file id in a Drive or Docs link, or None for any other link."""
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.netloc not in (CONSTANTS.GOOGLE_DRIVE_HOSTNAME, CONSTANTS.GOOGLE_DOCS_HOSTNAME):
        return None
    match = DRIVE_FILE_ID_PATTERN.search(parsed.path)
    if match:
        return match.group(1)
    return (parse_qs(parsed.query).get('id') or [None])[0]


def google_docs_kind(url):
    """'document', 'spreadsheets' or 'presentation' for a Docs, Sheets or Slides link; None otherwise."""
    parsed = urlparse(url)
    kind = parsed.path.strip('/').split('/')[0]
    return kind if parsed.netloc == CONSTANTS.GOOGLE_DOCS_HOSTNAME and kind in CONSTANTS.GOOGLE_DOCS_KINDS else None


def download_drive_file(url, file_format, check_only=False):
    """
    The bytes of a public Google Drive file, downloaded without signing in. The file as uploaded is tried first;
    a native Google Docs, Sheets or Slides file has none, so it is then exported in file_format, as the import did.
    With check_only, only the start of the file is read and returned: enough to tell it can be downloaded.
    """
    file_id = drive_file_id(url)
    kind = google_docs_kind(url)
    download_urls = [CONSTANTS.GOOGLE_DRIVE_FILE_DOWNLOAD_URL.format(file_id=file_id)]
    if kind and file_format:
        download_urls.append(
            CONSTANTS.GOOGLE_DOCS_EXPORT_URL.format(kind=kind, file_id=file_id, file_format=file_format)
        )
    for download_url in download_urls:
        try:
            response = requests.get(download_url, timeout=CONSTANTS.GOOGLE_DRIVE_DOWNLOAD_TIMEOUT_SECONDS, stream=check_only)
            with response:
                # A missing, private or not downloadable file gets an HTML page instead of the file
                if response.status_code == 200 and not response.headers.get('Content-Type', '').startswith('text/html'):
                    return next(response.iter_content(DRIVE_CHECK_BYTES), b'') if check_only else response.content
        except requests.RequestException as e:
            raise MediaFileUnavailable(f"Google Drive file {file_id} could not be downloaded: {e}") from e
    raise MediaFileUnavailable(
        f"Google Drive file {file_id} could not be downloaded; it may have been deleted or made private"
    )


def _drive_file_extension(media):
    """
    The extension a Media downloaded from Google Drive is given ('.pdf', or '' when its type is unknown).
    Raises MediaFileUnavailable when it has no Google Drive link.
    """
    if not drive_file_id(media.url):
        raise MediaFileUnavailable(f"Media {media.id} has no stored file and no Google Drive link")
    from chatbot.models.enums import FileTypeChoices
    return FileTypeChoices.get_extension_mapping().get(media.media_type, '')


def check_drive_copy(media):
    """
    Raises MediaFileUnavailable unless the file can be downloaded from its Google Drive link, as
    get_media_file_content would download it. Only the start of the file is read.
    """
    download_drive_file(media.url, _drive_file_extension(media).lstrip('.'), check_only=True)


def get_media_file_content(media):
    """
    The file's name and bytes: read from storage when the file is saved there, otherwise downloaded from its
    Google Drive link. The name ends with the file's extension, which the Vector service and the extractors go by.
    """
    if media.file:
        try:
            with media.file.open('rb') as file:
                return media.file.name.split('/')[-1], file.read()
        except FileNotFoundError:
            # Removed from storage by the repository file cleanup, which another copy of this row may have run on:
            # a Google Drive file is downloaded from its link instead. Any other file stays not found.
            if not drive_file_id(media.url):
                raise
    extension = _drive_file_extension(media)
    content = download_drive_file(media.url, extension.lstrip('.'))
    return f"{slugify(media.name)[:40] or media.id}{extension}", content
