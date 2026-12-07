# Release 2.0.0 — Deployment Guide

This release tracks each Media file's indexing status (Queued, Processing, Embedding, Completed, Failed). The Vector service reports the status back to Commons through a callback. A repository import is marked PARTIAL when some of its files fail.

## 1. Add these keys to .env

Add them to the `commons-backend` secret in Vault for each environment; the deployment builds `.env` from it.

VECTOR_CALLBACK_ENABLED=True // optional, default True: tracks each file's indexing status. False writes no status.

VECTOR_CALLBACK_URL=https://<commons-host>/api/media/vector-callback/ // this Commons' callback endpoint, as the Vector service reaches it. Keep the trailing slash.

VECTOR_CALLBACK_TOKEN=<random-secret> // a new secret for each environment. Generate one with:

python3 -c "import secrets; print(secrets.token_urlsafe(32))"

Commons sends the URL and token with each file. The Vector service sends the token back with each callback, and a callback without it is refused with 401.

**Important:** the host in `VECTOR_CALLBACK_URL` must be in `ALLOWED_HOSTS`. If the Vector service reaches Commons through an internal hostname or IP instead of the public domain, add that to `ALLOWED_HOSTS`, or every callback is refused with 400.

## 2. Vector service

Deploy the Vector service release that supports `async_mode` on `POST /api/documents`. It needs no new keys: it takes the callback URL and token from each request.

Optional: set `INTERNAL_TOKEN_ENFORCED=true` on the Vector service so its write routes require the internal token. Commons already sends it; check that every other client of the Vector service sends it too before you switch it on.

The two services can be deployed in either order. An older Vector service ignores the new fields and indexes while Commons waits for the reply, and Commons sets Completed from that reply.

## 3. Run the migrations
.venv/bin/python manage.py migrate

- `0094_media_status`: adds the indexing status columns to Media.
- `0095_backfill_media_status`: marks every existing file Completed.
- `0096_media_repository`: links each file to the repository import that saved it.

## 4. Restart uvicorn and the Celery worker.
Both read these keys only when they start.

## 5. Check it works
Upload a file, or edit and save one in admin, then refresh the Media list. The **Indexing status** column goes Queued → Processing → Embedding → Completed.

- Celery log: a `payload:` line with `async_mode`, `callback_url` and `run_ref` (the token is never printed), then `Response status code: 202`.
- Commons log: `[VectorCallback] media_id=… status=EMBEDDING applied=True`, then COMPLETED.

The Vector servers must be able to reach `VECTOR_CALLBACK_URL` over HTTPS. Allow it in any firewall or security group between them.

**Note:** if `VECTOR_CALLBACK_URL` or `VECTOR_CALLBACK_TOKEN` is missing, nothing breaks. Commons waits for the Vector service's reply and sets Completed or Failed from it; only the Embedding step is skipped.
