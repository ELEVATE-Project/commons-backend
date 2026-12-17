
# Release 2.0.0 — Deployment Guide

This release tracks each Media file's indexing status. Commons sets Queued when a file is saved; the Vector service reports the rest (Processing, then Completed or Failed) through a callback, and Commons saves each status as it is sent. For Failed, the error says the stage it failed at. A repository import is marked PARTIAL when some of its files fail.

## 1. Add these keys to .env

Add them to the `commons-backend` secret in Vault for each environment; the deployment builds `.env` from it.

```
# Indexing status (callback from the Vector service)
VECTOR_CALLBACK_URL=https://<commons-host>/api/media/vector-callback/
INTERNAL_ACCESS_TOKEN=<same value as INTERNAL_API_TOKEN in the Vector service's .env>

# Google Drive downloads: files imported from Google Drive are no longer saved to S3
GOOGLE_DRIVE_FILE_DOWNLOAD_URL=https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t
GOOGLE_DOCS_EXPORT_URL=https://docs.google.com/{kind}/d/{file_id}/export?format={file_format}
GOOGLE_DOCS_HOSTNAME=docs.google.com
GOOGLE_DOCS_KINDS=document,spreadsheets,presentation
GOOGLE_DRIVE_DOWNLOAD_TIMEOUT_SECONDS=300
```

- `VECTOR_CALLBACK_URL`: this Commons' callback endpoint, as the Vector service reaches it. Keep the trailing slash. Its host must be in `ALLOWED_HOSTS`, or every callback is refused with 400: if the Vector service reaches Commons through an internal hostname or IP instead of the public domain, add that to `ALLOWED_HOSTS`.
- `INTERNAL_ACCESS_TOKEN`: must be the same value as `INTERNAL_API_TOKEN` in the Vector service's `.env`, or every callback is refused with 401. If it is already set, keep it.
- Without `VECTOR_CALLBACK_URL` or `INTERNAL_ACCESS_TOKEN`, nothing breaks, but no indexing status is tracked.
- Google Drive keys: copy them as written; Commons fills in `{file_id}`, `{kind}` and `{file_format}`. In a hand-written `.env`, put the two URLs in single quotes because they contain `&` (the deployment's `json2env.sh` quotes Vault values itself). Until all five are set, Google Drive imports are still saved to S3. The Commons servers must be able to reach `drive.usercontent.google.com` and `docs.google.com` over HTTPS.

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

It needs no new `.env` keys. It uses the existing `S3_BUCKET_NAME`, `AWS_REGION`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, and the five Google Drive keys from step 1.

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

# Release 2.0.0 — Repository Deletion and Media Backfill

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
.venv/bin/python manage.py migrate chatbot 0098
.venv/bin/python manage.py showmigrations chatbot
```

Already done if you ran the migrations above. Do not migrate to 0095: that undoes `0096_media_status` and drops the indexing status columns.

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

