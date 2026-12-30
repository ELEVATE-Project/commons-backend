# Chatbot URLs and Routing

## Overview

The chatbot application exposes several HTTP API endpoints and WebSocket routes to facilitate various chatbot functionalities.

## HTTP URL Routing

- Defined in `chatbot/urls.py`.
- Uses Django REST Framework views for API endpoints.
- Endpoints support profile management, chat sessions, media handling, transcription, translation, story management, and more.
- Includes both standard RESTful routes and specialized views for media batch operations, tracking, and document uploads.

### Example Endpoints

- `/api/profile/`: Create or update user profile.
- `/api/login/`: Login endpoint.
- `/api/save-company-chat/`: Save chat messages.
- `/api/chatsession/`: Manage chat sessions.
- `/api/text_translate/`: Text translation API.

## WebSocket Routing

- Defined in `chatbot/routing.py`.
- Maps WebSocket URL patterns to specialized consumer classes handling different chatbot conversational models.
- Examples:
  - `ws/common/` mapped to `AsyncSocketConsumer` for standard chats.
  - `ws/shikshalokam_chaupal/` for Chaupal-specific bots.
  - `ws/guided_guest/`, `ws/free_flow/`, and others.

## Summary

This routing setup provides comprehensive access to chatbot functionalities both synchronously over HTTP and asynchronously via WebSocket for real-time communication.

---

## Repository preview and deletion

- `GET /api/repositories/` lists repositories visible to the authenticated user.
- `GET /api/repositories/<uuid>/` returns `result.repository`, `result.data`
  (imported files and nested extracted documents), and `result.count` for the
  deletion confirmation.
- `DELETE /api/repositories/<uuid>/` removes those media records, their stored
  assets, vector entries, and the repository. Returns `result.id` and
  `result.deleted_files`. Original Google Drive files are preserved.

All three endpoints use the same organization/creator scope; superusers can
access all repositories. Session-authenticated deletion requires a CSRF token.
Active imports return 409. Cleanup failures return 502 and retain database
records for retry; some external files/vectors may already have been removed.

Apply `chatbot.0095_repository_delete_log` before deploying the deletion audit
logging. Successful API deletions write to `repository_delete_log` in the same
transaction, recording `repository_id`, the authenticated user's `user_id`,
`deleted_at`, and `deleted_media_count` (including nested documents). IDs are
stored independently so the log survives deletion of the repository or user.

Repository preview and deletion use persisted `Media.repository_id` links and
include nested extracted documents. Google Drive access is not required, including
for failed imports. Deletion retains the existing file confirmation dialog.

### Repository sync

- `POST /api/repositories/<uuid>/sync/` queues a manual sync and returns HTTP 202
  with `result` containing the `repository_syncs` row.
- `GET /api/repositories/<uuid>/sync/` returns the latest sync in `result`, or
  `null` when no sync has run. The Sync File button polls this endpoint.

Both endpoints use the repository listing's access scope. Session-authenticated
POST requests require CSRF. Concurrent imports/syncs return 409. Queue failures
return 503 and mark the run failed so it can be retried.

`repositories.status` tracks the import only and is preserved during sync.
Sync progress is tracked in `repository_syncs.status` (`QUEUED`, `RUNNING`,
`COMPLETED`, `PARTIAL`, or `FAILED`). Repository listings expose the latest run
as `sync_status`; active runs also block repository deletion.

The worker uses the same folder-listing implementation as
`/google-drive/folder-contents/`, with credentials loaded and refreshed on the
server. It reads every page and nested folder before reconciliation. Failed,
malformed, or incomplete listings abort the run before any deletion.

Source files are matched by Google Drive ID from `Media.url`, within the selected
repository. New supported files use the existing AI extraction/save pipeline.
Files with Drive `modifiedTime` newer than `Media.updated_at` are extracted again
and updated in place, retaining their media IDs. Failed saves are retried even
when the local timestamp is newer. The timestamp comparison uses local database
save time as requested; it is not a stored remote revision or content checksum.

Missing source files and their extracted descendants are removed from the vector
store, storage, and PostgreSQL. Cleanup failure retains the database rows for
retry. A successfully listed empty folder removes all its imported source files.
Unsupported files remain in the snapshot, so they are not mistaken for removals.
The existing import rules for supported file types and public file access apply.

Each run records scanned/added/updated/deleted/failure counts, start/end times,
duration, and errors in `repository_syncs`. Vector callbacks, when configured,
must reach `COMPLETED` before a file counts as successful. Sync does not finish
successfully merely because the vector service returned HTTP 202.

Apply migrations through `chatbot.0099_repository_syncs` and restart the web
process and Celery workers before using sync. Workers need the existing extraction
and vector tasks registered, stored repository credentials, and access to the
configured cache, storage, AI, and vector services.

Before rollout, run `chatbot.scripts.repository_backfill.backfill_media_repository`
without `--dry-run` and review failed repositories and unmatched media. Each repository is processed
independently and matches media in its own organization. If repositories in the
same organization contain the same file, the last successfully processed repository
in primary-key order receives the link. JSON snapshots and dry runs do not persist repository membership. Unlinked
media cannot be identified by deletion and will remain in the database.
New imports already persist repository membership.

Migration `chatbot.0094_repository_files` adds the media-to-repository link only.
Deploy this backend and restart import workers together. If the previous version
of `0094` was already applied, editing it does not remove the existing
`files_tracked` database column; that database needs separate schema cleanup.

Sync authentication failures retain status `FAILED` and expose
`error_code: GOOGLE_DRIVE_REAUTH_REQUIRED`. The repository page prompts the user
to connect Google Drive through `/google-drive/auth/?reconnect=1`. Successful
OAuth authorization replaces encrypted credentials in `repository_tokens` for
the signed-in user and returns to the repository list, where sync can be retried.
Cancelled or unsuccessful authorization leaves saved tokens unchanged. Apply
migration `0099_repository_syncs` before deploying this flow.
