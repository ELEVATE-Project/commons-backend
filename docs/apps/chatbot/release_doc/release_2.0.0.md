# Release 2.0.0 — Deployment Guide

This release tracks each Media file's indexing status. Commons sets Queued when a file is saved; the Vector service reports the rest (Processing, then Completed or Failed) through a callback, and Commons saves each status as it is sent. For Failed, the error says the stage it failed at. A repository import is marked PARTIAL when some of its files fail.

## 1. Add these keys to .env

Add them to the `commons-backend` secret in Vault for each environment; the deployment builds `.env` from it.

VECTOR_CALLBACK_ENABLED=True // optional, default True: tracks each file's indexing status when `VECTOR_CALLBACK_URL` and `INTERNAL_ACCESS_TOKEN` are also set. False writes no status.

VECTOR_CALLBACK_URL=https://<commons-host>/api/media/vector-callback/ // this Commons' callback endpoint, as the Vector service reaches it. Keep the trailing slash.

INTERNAL_ACCESS_TOKEN=<the Vector service's INTERNAL_API_TOKEN> // must be the same value as `INTERNAL_API_TOKEN` in the Vector service's .env. If it is already set, keep it.

Commons sends `VECTOR_CALLBACK_URL` with each file, and `INTERNAL_ACCESS_TOKEN` in the `internal_access_token` header on every upload, update and delete. The Vector service's callback carries its `INTERNAL_API_TOKEN` in the same header (spelled `internal-access-token`), and Commons checks it against `INTERNAL_ACCESS_TOKEN`; a callback without the matching token is refused with 401. Without `VECTOR_CALLBACK_URL` or `INTERNAL_ACCESS_TOKEN`, no indexing status is tracked.

**Important:** the host in `VECTOR_CALLBACK_URL` must be in `ALLOWED_HOSTS`. If the Vector service reaches Commons through an internal hostname or IP instead of the public domain, add that to `ALLOWED_HOSTS`, or every callback is refused with 400.

## 2. Vector service

Deploy the Vector service release that supports `callback_url` on `POST /api/documents`. It needs no new keys: it takes the callback URL from each request and authenticates the callback with its existing `INTERNAL_API_TOKEN`.

Optional: set `INTERNAL_TOKEN_ENFORCED=true` on the Vector service so its write routes require the internal token. Commons already sends it; check that every other client of the Vector service sends it too before you switch it on.

Deploy the Vector service first. An older Vector service ignores `callback_url` and indexes while Commons waits for the reply; it sends no status, so those files show Not tracked.

## 3. Run the migrations
.venv/bin/python manage.py migrate

- `0094_media_status`: adds the indexing status columns to Media.
- `0095_backfill_media_status`: marks every existing file Completed.
- `0096_media_repository`: links each file to the repository import that saved it.

## 4. Restart uvicorn and the Celery worker.
Both read these keys only when they start.

## 5. Check it works
Upload a file, or edit and save one in admin, then refresh the Media list. The **Indexing status** column goes Queued → Processing → Completed.

- Celery log: a `payload:` line with `callback_url` and `run_ref`, then `Response status code: 202`.
- Commons log: `[VectorCallback] media_id=… status=PROCESSING applied=True`, then `status=COMPLETED`. A failure logs `[VectorCallback] media_id=… indexing FAILED: Failed at <stage>: <reason>`.
- Vector service log `Callback … refused by the upload service: 401`: Commons' `INTERNAL_ACCESS_TOKEN` and the Vector service's `INTERNAL_API_TOKEN` are not the same value.

The Vector servers must be able to reach `VECTOR_CALLBACK_URL` over HTTPS. Allow it in any firewall or security group between them.

**Note:** if `VECTOR_CALLBACK_URL` or `INTERNAL_ACCESS_TOKEN` is missing, nothing breaks. Files are indexed while Commons waits for the Vector service's reply, as before, and no status is written (Not tracked).
