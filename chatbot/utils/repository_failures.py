"""
The files a PARTIAL repository import failed on, as the repository listing shows them. A failure reason is kept
for developers (in Repository.import_files and Media.failed_reason) and is never shown to users: each is shown as
the message for users of the first rule its reason matches, or as a message for where the file failed.
"""
import re

import chatbot.constants.constants as CONSTANTS
import chatbot.constants.dialogue_messages as MESSAGES

# (pattern, message): the reasons Commons and the Vector service give, and the message shown for each.
# Named groups fill the message's placeholders. More specific rules come first.
_FAILURE_RULES = tuple(
    (re.compile(pattern, re.IGNORECASE), message)
    for pattern, message in (
        # Commons, before the file is saved: Google Drive, the size limit and the duplicate check
        (r'^not_public$', MESSAGES.REPOSITORY_FILE_NOT_PUBLIC_MESSAGE),
        (r'File size \((?P<size>[\d.]+) MB\) exceeds the (?P<limit>\d+) MB limit',
         MESSAGES.REPOSITORY_FILE_TOO_LARGE_MESSAGE),
        (r"EXACT DUPLICATE FOUND[^\n]*\n\s*•\s*'(?P<title>[^\n]+)'", MESSAGES.REPOSITORY_FILE_DUPLICATE_OF_MESSAGE),
        (r'DUPLICATE (FOUND|CONTENT DETECTED)', MESSAGES.REPOSITORY_FILE_DUPLICATE_MESSAGE),
        # Any other similarity check failure: the check itself could not run
        (r'^Similarity check failed:', MESSAGES.REPOSITORY_FILE_DUPLICATE_CHECK_FAILED_MESSAGE),
        (r'<HttpError 404\b', MESSAGES.REPOSITORY_FILE_NOT_FOUND_IN_DRIVE_MESSAGE),
        (r'<HttpError \d+|^File not available:', MESSAGES.REPOSITORY_FILE_DOWNLOAD_FAILED_MESSAGE),
        # The Vector service, reading the file (its callbacks arrive as "Failed at <stage>: <reason>")
        (r'Missing required column: (?P<column>[^\n]+)', MESSAGES.REPOSITORY_FILE_CSV_COLUMN_MISSING_MESSAGE),
        (r'Uploaded file is empty|Empty file content|empty or contains no readable text|'
         r'No content could be extracted|Could not extract any text|No valid chunks',
         MESSAGES.REPOSITORY_FILE_NO_TEXT_MESSAGE),
        (r"Unsupported file type: '\.?(?P<extension>[^'.\s]+)'", MESSAGES.REPOSITORY_FILE_UNSUPPORTED_FORMAT_MESSAGE),
        (r'Unsupported file type', MESSAGES.REPOSITORY_FILE_UNSUPPORTED_MESSAGE),
        (r'File exceeds the maximum allowed size|is too large \(', MESSAGES.REPOSITORY_FILE_TOO_LARGE_TO_INDEX_MESSAGE),
        # A library missing on the Vector service is its problem, not the file's
        (r'No module named|Import [^\n]* failed|OCR libraries not available',
         MESSAGES.REPOSITORY_FILE_SERVER_PROBLEM_MESSAGE),
        (r'Error processing (PDF|DOCX|XLSX|CSV|text/markdown file)', MESSAGES.REPOSITORY_FILE_UNREADABLE_MESSAGE),
        # Commons, handing the file to the Vector service
        (r'status 504|save timeout|Request timeout', MESSAGES.REPOSITORY_FILE_INDEXING_TIMED_OUT_MESSAGE),
        (r'status 503|Connection error', MESSAGES.REPOSITORY_FILE_SEARCH_UNAVAILABLE_MESSAGE),
        # Commons, saving the file
        (r'^(Media save failed|File not found in cache|Unexpected error|Critical processing error)',
         MESSAGES.REPOSITORY_FILE_SAVE_FAILED_MESSAGE),
    )
)


def failure_message(reason, saved):
    """
    The message users are shown for a file that failed with reason: saved says whether the file was saved
    (has a Media row), so failed when it was handed to the Vector service.
    """
    reason = (reason or '').strip()
    for pattern, message in _FAILURE_RULES:
        match = pattern.search(reason)
        if match:
            return message.format(**{key: value.strip() for key, value in match.groupdict().items()})
    return MESSAGES.REPOSITORY_FILE_INDEXING_FAILED_MESSAGE if saved else MESSAGES.REPOSITORY_FILE_IMPORT_FAILED_MESSAGE


def _listed_file(name, size, source_url, reason, saved):
    """A failed file as the listing gets it: its size is in bytes, or None when it is not known."""
    return {
        'name': name,
        'size': size,
        'source_url': source_url,
        'reason': failure_message(reason, saved),
    }


def repository_failed_files(repository):
    """
    The files the repository's last import failed on, in the order it processed them: each it could not import,
    and each the Vector service reported FAILED afterwards (which is how a COMPLETED import becomes PARTIAL), with
    the Vector service's reason when it gave one. Then the repository's other FAILED files, under their titles.
    Only files saved directly in the repository count, as in roll_up_repository_indexing_failures.
    """
    from chatbot.models.media_models import Media

    failed_media = {
        media['id']: media
        for media in Media.objects.filter(
            repository=repository, status=CONSTANTS.MEDIA_STATUS_FAILED
        ).order_by('id').values('id', 'name', 'url', 'failed_reason')
    }

    files = []
    for entry in repository.import_files or []:
        media = failed_media.pop(entry.get('media_id'), None)
        if media is None and entry.get('reason') is None:
            continue  # imported, and not reported FAILED since
        reason = (media and media['failed_reason']) or entry.get('reason')
        files.append(_listed_file(
            entry.get('name'), entry.get('size'), entry.get('source_url'), reason, saved=bool(entry.get('media_id')),
        ))

    # Imports before import_files was kept recorded neither name nor size: the file's title is shown
    for media in failed_media.values():
        files.append(_listed_file(media['name'], None, media['url'], media['failed_reason'], saved=True))
    return files
