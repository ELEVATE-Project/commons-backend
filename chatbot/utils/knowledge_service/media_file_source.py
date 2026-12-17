"""
Where a Media file's bytes come from. A file in storage (S3) is read from there. A file imported from Google Drive
is not saved to storage: it is downloaded again from its public Drive link whenever it is needed (indexing,
re-indexing after an edit, its thumbnail and theme classification).
"""
import os
import re
from urllib.parse import parse_qs, urlparse

import requests
from django.utils.text import slugify

import chatbot.constants.constants as CONSTANTS

# The file id in a Drive or Docs link: .../d/<id>/... or ...?id=<id>
DRIVE_FILE_ID_PATTERN = re.compile(r'/d/([A-Za-z0-9_-]+)')


# Google Drive downloads, read from .env (see sample.env); until all five are set, Drive files are saved to storage.
# GOOGLE_DRIVE_FILE_DOWNLOAD_URL gets the file as uploaded. A native Google Docs, Sheets or Slides file (a link on
# GOOGLE_DOCS_HOSTNAME, of one of the GOOGLE_DOCS_KINDS) has no file of its own, so GOOGLE_DOCS_EXPORT_URL exports it.
GOOGLE_DRIVE_FILE_DOWNLOAD_URL = os.getenv('GOOGLE_DRIVE_FILE_DOWNLOAD_URL')
GOOGLE_DOCS_EXPORT_URL = os.getenv('GOOGLE_DOCS_EXPORT_URL')
GOOGLE_DOCS_HOSTNAME = os.getenv('GOOGLE_DOCS_HOSTNAME')
GOOGLE_DOCS_KINDS = tuple(kind.strip() for kind in os.getenv('GOOGLE_DOCS_KINDS', '').split(',') if kind.strip())
_download_timeout = os.getenv('GOOGLE_DRIVE_DOWNLOAD_TIMEOUT_SECONDS', '').strip()
GOOGLE_DRIVE_DOWNLOAD_TIMEOUT_SECONDS = int(_download_timeout) if _download_timeout.isdigit() else None
# How much of a file check_drive_copy reads: enough to tell it can be downloaded, without downloading all of it
DRIVE_CHECK_BYTES = 64 * 1024


class MediaFileUnavailable(Exception):
    """The file is not in storage and could not be downloaded from Google Drive."""


def missing_drive_download_settings():
    """The Google Drive download keys not set in .env (or, for the timeout, not a whole number of seconds)."""
    settings = {
        'GOOGLE_DRIVE_FILE_DOWNLOAD_URL': GOOGLE_DRIVE_FILE_DOWNLOAD_URL,
        'GOOGLE_DOCS_EXPORT_URL': GOOGLE_DOCS_EXPORT_URL,
        'GOOGLE_DOCS_HOSTNAME': GOOGLE_DOCS_HOSTNAME,
        'GOOGLE_DOCS_KINDS': GOOGLE_DOCS_KINDS,
        'GOOGLE_DRIVE_DOWNLOAD_TIMEOUT_SECONDS': GOOGLE_DRIVE_DOWNLOAD_TIMEOUT_SECONDS,
    }
    return [name for name, value in settings.items() if not value]


def drive_download_configured():
    """True when Google Drive files can be downloaded, so an imported Drive file need not be saved to storage."""
    return not missing_drive_download_settings()


def drive_file_id(url):
    """The Google Drive file id in a Drive or Docs link, or None for any other link."""
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.netloc not in (CONSTANTS.GOOGLE_DRIVE_HOSTNAME, GOOGLE_DOCS_HOSTNAME):
        return None
    match = DRIVE_FILE_ID_PATTERN.search(parsed.path)
    if match:
        return match.group(1)
    return (parse_qs(parsed.query).get('id') or [None])[0]


def google_docs_kind(url):
    """'document', 'spreadsheets' or 'presentation' for a Docs, Sheets or Slides link; None otherwise."""
    parsed = urlparse(url)
    kind = parsed.path.strip('/').split('/')[0]
    return kind if parsed.netloc == GOOGLE_DOCS_HOSTNAME and kind in GOOGLE_DOCS_KINDS else None


def download_drive_file(url, file_format, check_only=False):
    """
    The bytes of a public Google Drive file, downloaded without signing in. The file as uploaded is tried first;
    a native Google Docs, Sheets or Slides file has none, so it is then exported in file_format, as the import did.
    With check_only, only the start of the file is read and returned: enough to tell it can be downloaded.
    """
    file_id = drive_file_id(url)
    kind = google_docs_kind(url)
    # The addresses can be set in .env; one with an unknown {placeholder} fails the file instead of the task
    try:
        download_urls = [GOOGLE_DRIVE_FILE_DOWNLOAD_URL.format(file_id=file_id)]
        if kind and file_format:
            download_urls.append(
                GOOGLE_DOCS_EXPORT_URL.format(kind=kind, file_id=file_id, file_format=file_format)
            )
    except (KeyError, IndexError, ValueError) as e:
        raise MediaFileUnavailable(
            f"GOOGLE_DRIVE_FILE_DOWNLOAD_URL or GOOGLE_DOCS_EXPORT_URL in .env is not valid: {e!r}"
        ) from e
    for download_url in download_urls:
        try:
            response = requests.get(download_url, timeout=GOOGLE_DRIVE_DOWNLOAD_TIMEOUT_SECONDS, stream=check_only)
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
    Raises MediaFileUnavailable when the Drive download settings are not set in .env or it has no Drive link.
    """
    missing = missing_drive_download_settings()
    if missing:
        raise MediaFileUnavailable(
            f"Media {media.id} has no stored file and Google Drive downloads are not set up: "
            f"{', '.join(missing)} not set in .env"
        )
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
