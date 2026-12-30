
# Release 2.0.0 — Deployment Guide

This release tracks each Media file's indexing status. Commons sets Queued when a file is saved; the Vector service reports the rest (Processing, then Completed or Failed) through a callback, and Commons saves each status as it is sent. For Failed, the error says the stage it failed at. A repository import is marked PARTIAL when some of its files fail.

Files imported from Google Drive are no longer saved to S3: Commons downloads each one from its Google Drive link when it needs it. This needs no `.env` keys, but the Commons servers must be able to reach `drive.usercontent.google.com` and `docs.google.com` over HTTPS.

Google Drive repositories now support manual sync from the repository actions menu. Sync reconciles imported resources with the current folder contents in the background. It requires the token encryption key below; see Manual Repository Sync for usage and verification.

The main AI steps — Google Drive import, theme classification, and batch file extract/save — can now send traces to Langfuse, a dashboard that shows what the AI did step by step, including the tokens it used and what that cost. This is fully optional: with no Langfuse keys set, nothing else changes. See LLM Observability (Langfuse) below.

## 1. Add these keys to .env

Add them to the `commons-backend` secret in Vault for each environment; the deployment builds `.env` from it.

```
# Indexing status (callback from the Vector service)
VECTOR_CALLBACK_URL=https://<commons-host>/api/media/vector-callback/
INTERNAL_ACCESS_TOKEN=<same value as INTERNAL_API_TOKEN in the Vector service's .env>

# Largest file, in MB, that can be uploaded
MAX_UPLOAD_FILE_SIZE_MB=100

# Encrypt saved Google Drive refresh tokens for manual repository sync
REPOSITORY_TOKEN_ENCRYPTION_KEY=<Fernet key shared by Commons and its Celery workers>
```

- `VECTOR_CALLBACK_URL`: this Commons' callback endpoint, as the Vector service reaches it. Keep the trailing slash. Its host must be in `ALLOWED_HOSTS`, or every callback is refused with 400: if the Vector service reaches Commons through an internal hostname or IP instead of the public domain, add that to `ALLOWED_HOSTS`.
- `INTERNAL_ACCESS_TOKEN`: must be the same value as `INTERNAL_API_TOKEN` in the Vector service's `.env`, or every callback is refused with 401. If it is already set, keep it.
- Without `VECTOR_CALLBACK_URL` or `INTERNAL_ACCESS_TOKEN`, nothing breaks, but no indexing status is tracked.
- `MAX_UPLOAD_FILE_SIZE_MB`: the largest file, in MB, that Upload media, Add media and repository imports accept; without it, 100 is used. It replaces `max_file_size_mb` in the Doc Text Extractor bot's other params, which is no longer read.
- `REPOSITORY_TOKEN_ENCRYPTION_KEY`: required to save and read Google Drive refresh tokens. Generate once per environment with `.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'` and save it in Vault. Keep the same value across app instances and Celery workers and retain it across deployments. Replacing it makes existing saved tokens unreadable, requiring users to reconnect Google Drive.

## 2. Vector service

Deploy the Vector service release that supports `callback_url` on `POST /api/documents`. It needs no new keys: it takes the callback URL from each request and authenticates the callback with its existing `INTERNAL_API_TOKEN`.

Optional: set `INTERNAL_TOKEN_ENFORCED=true` on the Vector service so its write routes require the internal token. Commons already sends it; check that every other client of the Vector service sends it too before you switch it on.

Deploy the Vector service first. An older Vector service ignores `callback_url` and indexes while Commons waits for the reply; it sends no status, so those files show Not tracked.

## 3. Run the migrations
.venv/bin/python manage.py migrate

- `0094_repository_files`, `0095_repository_delete_log`: see Repository Deletion below.
- `0096_media_status`: adds the indexing status columns to Media.
- `0097_backfill_media_status`: marks every existing file Completed.
- `0098_media_file_blank`: lets a Media file be empty, for files imported from Google Drive. It changes no columns.
- `0099_repository_tokens`: stores encrypted Google Drive refresh tokens per repository and user.
- `0100_repository_syncs`: stores sync runs, statuses, file counts, timing and errors.

## 4. Restart uvicorn and the Celery worker.
Both read these keys only when they start.

## 5. Check it works
Upload a file, or edit and save one in admin, then refresh the Media list. The **Indexing status** column goes Queued → Processing → Completed.

- Celery log: a `payload:` line with `callback_url` and `run_ref`, then `Response status code: 202`.
- Commons log: `[VectorCallback] media_id=… status=PROCESSING applied=True`, then `status=COMPLETED`. A failure logs `[VectorCallback] media_id=… indexing FAILED: Failed at <stage>: <reason>`.
- Vector service log `Callback … refused by the upload service: 401`: Commons' `INTERNAL_ACCESS_TOKEN` and the Vector service's `INTERNAL_API_TOKEN` are not the same value.

The Vector servers must be able to reach `VECTOR_CALLBACK_URL` over HTTPS. Allow it in any firewall or security group between them.

**Note:** if `VECTOR_CALLBACK_URL` or `INTERNAL_ACCESS_TOKEN` is missing, nothing breaks. Files are indexed while Commons waits for the Vector service's reply, as before, and no status is written (Not tracked).

## 6. Remove the S3 copies of Google Drive imports (after steps 1–5)

Files imported from Google Drive before this release still have their original file in S3. This script deletes those S3 copies; the files are then downloaded from Google Drive when they are needed, like new imports. Files uploaded any other way are never touched.

It needs no new `.env` keys. It uses the existing `S3_BUCKET_NAME`, `AWS_REGION`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`.

Run it on each environment's own server, from the `commons-backend` folder. It deletes as soon as it runs; there is no preview.

```
# 1. Delete 10 first, then check them in S3 and on the resource page
.venv/bin/python -m chatbot.scripts.repository_s3_cleanup.clear_repository_files --limit 10

# 2. Delete the rest (a second run skips files already cleaned)
.venv/bin/python -m chatbot.scripts.repository_s3_cleanup.clear_repository_files
```

- A file's S3 copy is deleted only when its Google Drive copy can still be downloaded. These are kept, and logged with the reason: files whose Drive copy was deleted or made private, files with no Drive link (such as documents linked from a website, for which S3 is the only copy), and files whose S3 copy another file also uses.
- Only the original file is deleted. Thumbnails, Markdown copies and extracted images stay.
- The log shows each file's result and the totals at the end: files deleted, kept and failed, and the space freed. The bucket size in the AWS console updates about once a day.
- The app's AWS user needs `s3:GetBucketVersioning` and `s3:DeleteObject`, and for a bucket that keeps versions, also `s3:ListBucketVersions` and `s3:DeleteObjectVersion`: every version is deleted, so the space is freed.

# Repository Deletion and Media Backfill

## 1. Features

- Added repository file preview and deletion through the repository listing UI.
- Deletion uses persisted `Media.repository_id` links and includes nested extracted documents. It no longer requires a Google Drive connection or live folder lookup.
- Deletion removes linked media, their stored files, thumbnails, extracted images, and vector entries. Original Google Drive files remain intact.
- Related database rows are removed through Django's cascade relationships. Media history is retained.
- Active imports cannot be deleted. Cleanup failures retain database records for retry, although external assets already removed are not restored.
- Added `repository_delete_log` to record successful API deletions: repository UUID, authenticated user ID, deletion timestamp, and deleted media count, including nested documents. The log and database deletion share one transaction.
- Added a standalone backfill script for existing Google Drive media.

### API endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/repositories/?page=1&limit=10` | List accessible repositories |
| GET | `/api/repositories/<uuid>/` | Preview linked media and nested documents |
| DELETE | `/api/repositories/<uuid>/` | Delete repository and imported resources |

All endpoints require authentication. Non-superusers are scoped to their company and creator profile; superusers can access all repositories. Session-authenticated DELETE requests require CSRF protection. The `orgId` query parameter does not change this scope.

## 2. Install dependencies

Run commands from the `commons-backend` project root using the environment configured for the target database.

For environments managed with uv:

```bash
uv sync --locked
```

For environments installed from the pinned requirements file instead:

```bash
.venv/bin/python -m pip install -r requirement.txt
```

The backfill requires `gdown==6.0.0`. This version is pinned because the script uses its folder-discovery session interface.

## 3. Apply database migrations

```bash
.venv/bin/python manage.py migrate
.venv/bin/python manage.py showmigrations chatbot
```

Already done if you ran the migrations above. Apply through `0100_repository_syncs`. Do not target an earlier migration: targeting `0098` removes the token and sync tables, and targeting `0095` also drops the indexing status columns.

- `0094_repository_files` adds the nullable media-to-repository relationship.
- `0095_repository_delete_log` creates the deletion audit table.

## 4. Preview the backfill

The script loads `commons-backend/.env` for Django/database configuration. Confirm it points to the intended environment.

```bash
.venv/bin/python -m chatbot.scripts.repository_backfill.backfill_media_repository --dry-run
```

Dry-run mode fetches Drive file IDs and reports proposed update totals without writing database mappings or taking row locks. It still creates a JSON snapshot.

## 5. Apply the backfill

For all Google Drive repositories:

```bash
.venv/bin/python -m chatbot.scripts.repository_backfill.backfill_media_repository
```

### Matching and failure behavior

- Processes existing repository rows independently in primary-key order; it does not create repositories for subfolders.
- Fetches public Drive folder contents recursively without OAuth, API keys, saved cookies, or downloading files.
- Only considers media with `source_provider='GOOGLE_DRIVE'` and `organization_id` matching the repository's `org_id`.
- Extracts Drive file IDs from media URLs and assigns matching rows to that repository. Existing different associations may be replaced; unmatched rows are retained.
- Writes updates in a transaction per repository, using batches of up to 1,000 rows and bypassing `Media.save()` indexing side effects.
- A failed fetch skips only that repository and processing continues. No automatic retries are performed. The command exits with code 1 if any repository fetch failed, even if other repositories were updated successfully.
- Request delay is fixed at **1 second** and timeout at **10 seconds**. The timeout applies to individual connection/read waits, not the total duration of a repository import. No environment settings are required for these values.
- A backfill failure does not change `Repository.status`.

### Output

Each run writes a new snapshot beside the script:

```text
chatbot/scripts/repository_backfill/repository_file_ids_<UTC timestamp>_<suffix>.json
```

Snapshots retain their existing structure: `dry_run`, `org_id_filter`, and `repositories`, with each repository containing `org_id`, `root_link`, `status`, and `file_ids`; failures also include `error`. Previous snapshots are preserved.

Terminal output includes one fetched-file summary per successful repository, errors, and a final update count. A JSON `success` means file discovery succeeded; the JSON is not a database mapping audit.

## 6. Verify mappings before enabling deletion

Run in PostgreSQL:

```sql
SELECT
    COUNT(*) AS total_google_drive_media,
    COUNT(*) FILTER (WHERE repository_id IS NOT NULL) AS linked_media,
    COUNT(*) FILTER (WHERE repository_id IS NULL) AS unlinked_media,
    COUNT(*) FILTER (
        WHERE repository_id IS NULL AND organization_id IS NULL
    ) AS unlinked_without_organization
FROM chatbot_media
WHERE source_provider = 'GOOGLE_DRIVE';
```

This verifies linkage counts, not ownership correctness. Review unmapped rows and failed snapshot entries. Private/inaccessible folders, invalid URLs, missing organizations, and files absent from current folder contents can leave records unmatched.

If multiple repositories in the same organization contain the same Drive file, the **last successfully processed matching repository wins**. Review these overlaps before deletion: the script cannot establish original import ownership from file IDs alone. Files appearing in different organizations are matched independently.

The final update total counts write operations, not distinct media records. Overlapping files can cause the same row to be updated more than once, including on repeated runs. Dry runs do not simulate earlier writes when evaluating later repositories, so their totals can differ from an actual run.

Unlinked media are not automatically discovered by repository deletion, unless they are descendants of linked media. Existing mappings on non-Google-Drive rows are not cleared by this script.


Repositories stuck in `IN-PROGRESS` remain blocked from deletion. Investigate the import outcome before changing their status; the backfill does not repair import statuses.

# Manual Repository Sync

## 1. Features and usage

In the Google Drive repository list, open a repository's actions menu, choose **Sync File**, and confirm. The request is queued for Celery; refresh the browser later to see updated repository data. This is a manual operation, with no recurring schedule added by this release.

- Scans the Google Drive folder recursively, including all pages and subfolders, and matches imported files by Drive file ID within the repository.
- Imports new supported files. Reprocesses existing files when Drive's `modifiedTime` is newer than the media's `updated_at`, or when their indexing status is Failed. Unchanged files are skipped.
- Removes imported files that are no longer in the folder, including their nested extracted documents, stored assets and vector entries. It does not delete original Google Drive files or unrelated media.
- Completes folder discovery before changing files. An inaccessible folder, incomplete listing or invalid metadata stops the sync before removals. Missing or duplicate Drive IDs in existing linked media also stop reconciliation.
- Rejects overlapping imports or syncs for the same repository. Repository deletion is blocked while a sync is Queued or Running. If linked source files are still indexing, the worker fails the run and asks the user to retry after indexing finishes.
- Records each run as `MANUAL`, progressing through `QUEUED` → `RUNNING` → `COMPLETED`, `PARTIAL` or `FAILED`. Successful file operations are retained when other operations fail; a sync is not one atomic replacement of the repository.

## 2. Google Drive connection and deployment

Apply migrations through `0100_repository_syncs`, configure `REPOSITORY_TOKEN_ENCRYPTION_KEY` as described above, and restart uvicorn and Celery. The worker needs the existing Google OAuth client configuration and access to Google Drive and Google's token endpoint. No Celery Beat schedule is required.

Each user must connect a Google account with access to the repository's folder. App permissions, including superuser access, do not grant Google Drive access or permission to reuse another user's saved connection. Refresh tokens are stored encrypted; access tokens are refreshed for use by the current process.

Existing repositories without a saved connection prompt the user to connect Google Drive. An expired or revoked connection prompts reconnection; lost folder access requires restoring access or connecting an account that can access the folder. After connecting, retry **Sync File**.

## 3. API and results

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/repositories/<uuid>/sync/` | Queue a manual sync; no request body required. Returns 202 with the run in `result`. |
| GET | `/api/repositories/<uuid>/sync/` | Return the latest run in `result`, or `null` if no run exists. |

Both endpoints require authentication and use the repository listing's access scope. Session-authenticated POST requests require CSRF protection. The repository list and detail responses also include `sync_status` and `latest_sync`; the original repository import `status` is separate from the sync result.

The run includes `total_files_scanned`, `files_added`, `files_updated`, `files_deleted`, `total_failures`, `start_time`, `end_time`, `duration_ms`, `error_code` and `error_message`. Added, updated and deleted counts refer to source files, not every nested document. Unsupported new files are skipped and do not count as additions. Worker completion updates the repository's resource count and last-sync timestamps; partial and failed runs update `last_failed_sync`.

POST returns 409 if an import or sync is active; 400 for unsupported providers or a missing/invalid Google connection; 403 when the connected account cannot access the folder; and 503 when access verification or task queueing fails. Connection errors include `GOOGLE_DRIVE_CONNECTION_REQUIRED`, `GOOGLE_DRIVE_REAUTH_REQUIRED` or `GOOGLE_DRIVE_ACCESS_DENIED` in `error_code`.

With asynchronous Vector indexing enabled, each added or updated file waits for indexing of itself and its nested documents to finish. The wait polls every 2 seconds for up to 1,200 seconds per source file. Indexing failures or timeouts count as failures and mark the media Failed for a later retry. These timings are code constants, not new `.env` settings.

## 4. Verify manual sync

1. Use a test Google Drive repository with completed indexing and a connected Google account. Add one supported file, modify one existing file, and move one imported file out of the folder.
2. Choose **Sync File**, confirm, and check that POST returns 202. Read the sync endpoint until the run finishes; verify its added, updated and deleted counts and any errors.
3. Refresh the repository and Media lists. Confirm the new and changed content is indexed, the removed file and its nested resources are gone from Commons, and the original Drive files remain intact.
4. Run sync again without further changes. Expect `COMPLETED` with no additions, updates or deletions, provided the earlier run completed successfully.
5. Check that a second sync request and repository deletion are rejected while a run is active. For a user without a saved connection, confirm the UI offers Google Drive connection and allows retry afterward.

# LLM Observability (Langfuse)

## 1. What this is

Langfuse is a dashboard that shows what happened during each AI step in Commons: Google Drive import, theme classification, and batch file extract/save. For each one, it shows how long it took, what was sent to the AI model, what the model answered, and how many tokens (and how much money) it used. This makes it much easier to see why something failed or ran slowly, without digging through server logs.

This only watches — it does not change what Commons does. If the keys below are missing, or Langfuse itself has a problem, file import, extraction and classification still work exactly the same; nothing is sent anywhere, and nothing fails because of it.

## 2. Add these keys to .env

```
# Langfuse account keys — get these from your Langfuse project settings
LANGFUSE_SECRET_KEY=""
LANGFUSE_PUBLIC_KEY=""
LANGFUSE_HOST="https://cloud.langfuse.com"

# Optional: choose which AI steps get traced (default: all)
LANGFUSE_TRACE_MODE=all
LANGFUSE_TRACE_NAMES=
```

- `LANGFUSE_SECRET_KEY` / `LANGFUSE_PUBLIC_KEY`: copy these from your Langfuse project. Leave both blank to turn tracing off completely — nothing is sent to Langfuse, and nothing else in Commons is affected.
- `LANGFUSE_HOST`: which Langfuse server to send traces to. Use `https://cloud.langfuse.com` for Langfuse Cloud, or your own self-hosted URL.
- `LANGFUSE_TRACE_MODE`: which AI steps to trace.
    - `all` (default): trace every step.
    - `none` or `off`: trace nothing. Same effect as leaving the keys blank.
    - `include`: trace only the step names listed in `LANGFUSE_TRACE_NAMES`.
    - `exclude`: trace every step except the ones listed in `LANGFUSE_TRACE_NAMES`.
- `LANGFUSE_TRACE_NAMES`: a comma-separated list of step names, only used with `include` or `exclude`. The step names are: `google_drive_import`, `theme_classification`, `batch_media_extract`, `batch_media_save`.
    - Example: `LANGFUSE_TRACE_MODE=include` with `LANGFUSE_TRACE_NAMES=theme_classification,google_drive_import` traces only those two steps and nothing else.

## 3. Restart uvicorn and the Celery worker

Both read these keys only when they start.

## 4. Verify it works

1. Set `LANGFUSE_SECRET_KEY`, `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_HOST`, then restart uvicorn and the Celery worker.
2. Trigger one of the traced steps — for example, import a Google Drive folder, or upload and save a file.
3. Open your Langfuse project in the browser. A new trace should appear named after the step (for example `google_drive_import`), with the smaller steps inside it and, for each AI call, the tokens used and the cost.
4. To check that turning it off is also safe: clear `LANGFUSE_SECRET_KEY`/`LANGFUSE_PUBLIC_KEY` (or set `LANGFUSE_TRACE_MODE=none`), restart, and repeat the same action. It should finish exactly as before — the only difference is no new trace appears in Langfuse.
