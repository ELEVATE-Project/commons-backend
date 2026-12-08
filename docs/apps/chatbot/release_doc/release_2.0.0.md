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
.venv/bin/python manage.py migrate chatbot 0095
.venv/bin/python manage.py showmigrations chatbot
```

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
