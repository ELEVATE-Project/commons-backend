GOOGLE_DRIVE = 'GOOGLE_DRIVE'
ONE_DRIVE = 'ONE_DRIVE'
LOCAL = 'LOCAL'
COMPLETED = 'COMPLETED'
FAILED = 'FAILED'
# Repository import status when some files of the import failed and the rest succeeded.
PARTIAL = 'PARTIAL'
# Where a file of a repository import failed, as kept in Repository.failed_files: IMPORT before it was saved
# (download, size check, extraction or save), INDEXING once it was saved and handed to the Vector service.
REPOSITORY_FAILURE_STAGE_IMPORT = 'IMPORT'
REPOSITORY_FAILURE_STAGE_INDEXING = 'INDEXING'
REPOSITORY_LISTING_MAX_PAGE_SIZE = 100
GOOGLE_DRIVE_DOWNLOAD_URL_PREFIX = 'https://drive.google.com/uc?export=download&id='
FILE_NOT_FOUND = 'NOT_FOUND'
HTTPS = 'https'
GOOGLE_DRIVE_HOSTNAME = 'drive.google.com'
HTTPS_PROTOCOL = "https://"
GOOGLE_DRIVE_FOLDER_MIME_TYPE = 'application/vnd.google-apps.folder'
GOOGLE_DRIVE_OPEN_URL_PREFIX = 'https://drive.google.com/open?id='
GOOGLE_SIGN_IN_HOSTNAME = 'accounts.google.com'
DRIVE_ACCESS_PUBLIC = 'public'
DRIVE_ACCESS_PRIVATE = 'private'
DRIVE_ACCESS_NOT_FOUND = 'not_found'
GOOGLE_DRIVE_ANYONE_PERMISSION_TYPE = 'anyone'
GOOGLE_DRIVE_FILE_DOWNLOAD_URL = 'https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t'
GOOGLE_DOCS_EXPORT_URL = 'https://docs.google.com/{kind}/d/{file_id}/export?format={file_format}'
GOOGLE_DOCS_HOSTNAME = 'docs.google.com'
GOOGLE_DOCS_KINDS = ('document', 'spreadsheets', 'presentation')
GOOGLE_DRIVE_DOWNLOAD_TIMEOUT_SECONDS = 300
DEFAULT_METADATA_SEARCH_TOP_K = 20
MIN_ANY_OF_BRANCHES = 2
THEME_CLASSIFIER_ROUTE = '/theme_classifier'
DOC_TEXT_EXTRACTOR_ROUTE = '/tag_extractor'
MISCELLANEOUS_THEME_CODE = 'Miscellaneous'
EXTRACTION_PLACEHOLDER_PREFIX = 'Extracted from '
TITLE_KEY = 'TITLE'
DOCUMENT_TYPE_KEY = 'DOCUMENT_TYPE'
KEY_ENTITIES_KEY = 'KEY ENTITIES'
MEDIA_THEME_FIELDS = ['primary_theme', 'primary_theme_name', 'primary_theme_reasoning', 'needs_review']
NO_TEXT_FALLBACK_REASONING = (
    'Assigned automatically because no text could be read: no description, extracted text or readable file.'
)
SEARCH_TEXT_MAX_CHARS = 2000
THEME_CODE_HASH_LENGTH = 12
NEAR_DUPLICATE_NEIGHBOUR_FLOOR = 0.3
NEAR_DUPLICATE_NEIGHBOUR_LIMIT = 10
SECONDARY_THEME_LOCK_KEY = 7401202605
VECTOR_THEME_SYNC_DELAY_SECONDS = 10
ADMIN_THEME_WAIT_TIMEOUT_SECONDS = 30
THEME_WAIT_MAX_POLL_SECONDS = 3.0
SECONDARY_THEME_MIN_WORDS = 2
SECONDARY_THEME_MAX_WORDS = 4
MAX_SECONDARY_THEME_COUNT = 10
MAX_SECONDARY_CANDIDATE_LIMIT = 500
SECONDARY_DESCRIPTION_MAX_CHARS = 800
CANDIDATE_DESCRIPTION_MAX_CHARS = 120
DEFAULT_MAX_VALIDATION_RETRIES = 2
DEFAULT_SUMMARY_MAX_CHARS = 3000
TYPED_VALUE_KEYS = frozenset({'type', 'value'})
PAYLOAD_LOG_PREVIEW_CHARS = 1000
STOP_WORDS = frozenset({'and', 'or', 'of', 'the', 'a', 'an', 'for', 'in', 'on', 'to'})
MATCHED_SECONDARY_FIELD = 'matched_secondary_themes'
NEW_SECONDARY_FIELD = 'new_secondary_themes'
THEME_MAPPING_TIMEOUT_MS = 120000
THEME_MAPPING_POLL_MS = 2000
VECTOR_DB_VERIFY_TIMEOUT_SECONDS = 30
VECTOR_DB_UPLOAD_TIMEOUT_SECONDS = 300
# Media.status values Commons writes itself; every other status is saved as the Vector service sends it.
# QUEUED: the file was saved. FAILED: the file could not be handed to the Vector service. The Vector
# service sends FAILED too, and a repository import with a FAILED file is marked PARTIAL.
MEDIA_STATUS_QUEUED = 'QUEUED'
MEDIA_STATUS_FAILED = 'FAILED'
# Longest Media.status (the column's max_length); a longer one from a callback is refused
MEDIA_STATUS_MAX_LENGTH = 20
# Longest Media.failed_reason kept
MEDIA_FAILED_REASON_MAX_LENGTH = 2000
# Media.failed_reason when the stage the file failed at is known
MEDIA_FAILED_REASON_FORMAT = 'Failed at {stage}: {reason}'
MAX_BIGINT = (2 ** 63) - 1
PORTAL_STATIC_PATH = '/chatbot/static/portal/'
PORTAL_STATIC_PATH_PREFIXES = (PORTAL_STATIC_PATH.lstrip('/'), 'static/portal/')
THEME_LIST_CACHE_KEY = 'resource_themes:list:v1'
PRIMARY_THEME_LIST_CACHE_KEY = 'resource_themes:primary:list:v1'

# Google Drive API and repository synchronization settings.
GOOGLE_DRIVE_ACCESS_DENIED = 'GOOGLE_DRIVE_ACCESS_DENIED'
GOOGLE_DRIVE_ACCESS_DENIED_MESSAGE = 'Your Google account can no longer access this repository’s folder. Ask the owner to grant access, or connect another account that has access.'
GOOGLE_DRIVE_CONNECTION_REQUIRED = 'GOOGLE_DRIVE_CONNECTION_REQUIRED'
GOOGLE_DRIVE_CONNECTION_MESSAGE = 'You have not connected a Google account for this repository. Permission to manage it in this app does not grant Google Drive access. Connect a Google account that can access this folder, then retry sync.'
GOOGLE_DRIVE_REAUTH_REQUIRED = 'GOOGLE_DRIVE_REAUTH_REQUIRED'
GOOGLE_DRIVE_REAUTH_MESSAGE = 'Your Google Drive connection has expired or is invalid. Connect Google Drive again, then retry sync.'
GOOGLE_DRIVE_CONNECTION_ERROR_CODES = (
    GOOGLE_DRIVE_CONNECTION_REQUIRED, GOOGLE_DRIVE_REAUTH_REQUIRED, GOOGLE_DRIVE_ACCESS_DENIED,
)
GOOGLE_DRIVE_RECONNECT_ACCESS_DENIED = 'access_denied'
GOOGLE_DRIVE_RECONNECT_FAILED = 'failed'
GOOGLE_DRIVE_RECONNECT_CANCELLED = 'cancelled'
GOOGLE_DRIVE_RECONNECT_SUCCESS = 'success'
GOOGLE_DRIVE_RECONNECT_OUTCOMES = {
    'accessDenied': GOOGLE_DRIVE_RECONNECT_ACCESS_DENIED,
    'failed': GOOGLE_DRIVE_RECONNECT_FAILED,
    'cancelled': GOOGLE_DRIVE_RECONNECT_CANCELLED,
    'success': GOOGLE_DRIVE_RECONNECT_SUCCESS,
}
GOOGLE_DRIVE_QUOTA_ERROR_REASONS = frozenset({
    'rateLimitExceeded', 'userRateLimitExceeded', 'dailyLimitExceeded', 'quotaExceeded',
})
GOOGLE_DRIVE_FOLDER_VALIDATION_FIELDS = 'id,mimeType,trashed'
GOOGLE_DRIVE_ABOUT_URL = 'https://www.googleapis.com/drive/v3/about'
GOOGLE_DRIVE_FILES_URL = 'https://www.googleapis.com/drive/v3/files'
GOOGLE_DRIVE_AUTH_TIMEOUT_SECONDS = 10
GOOGLE_DRIVE_REQUEST_TIMEOUT_SECONDS = 30
GOOGLE_DRIVE_PAGE_SIZE = 1000
GOOGLE_DRIVE_FOLDER_CONTENTS_FIELDS = 'kind,nextPageToken,incompleteSearch,files(id,name,mimeType,size,modifiedTime,md5Checksum,parents,webViewLink)'
GOOGLE_DOCS_HOSTNAME = 'docs.google.com'
GOOGLE_DRIVE_FILE_ID_PATTERN = r'[A-Za-z0-9_-]+'
GOOGLE_EXPORT_MIME_TYPES = {
    'application/vnd.google-apps.document': 'application/pdf',
    'application/vnd.google-apps.spreadsheet': 'text/csv',
    'application/vnd.google-apps.presentation': 'application/pdf',
}
REPOSITORY_SYNC_QUEUED = 'QUEUED'
REPOSITORY_SYNC_RUNNING = 'RUNNING'
REPOSITORY_SYNC_MANUAL = 'MANUAL'
REPOSITORY_SYNC_ACTIVE_STATUSES = (REPOSITORY_SYNC_QUEUED, REPOSITORY_SYNC_RUNNING)
REPOSITORY_STATUS_IN_PROGRESS = 'IN-PROGRESS'
REPOSITORY_BUSY_STATUSES = (REPOSITORY_STATUS_IN_PROGRESS, 'STARTED', 'PENDING', *REPOSITORY_SYNC_ACTIVE_STATUSES)
REPOSITORY_SYNC_INDEXING_TIMEOUT_SECONDS = 1200
REPOSITORY_SYNC_INDEXING_POLL_SECONDS = 2
REPOSITORY_SYNC_ERROR_MAX_LENGTH = 10000
