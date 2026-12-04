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
  (imported files and nested extracted documents), `result.count`, and
  `result.legacy_lookup` for the deletion confirmation.
- `DELETE /api/repositories/<uuid>/` removes those media records, their stored
  assets, vector entries, and the repository. Returns `result.id` and
  `result.deleted_files`. Original Google Drive files are preserved.

All three endpoints use the same organization/creator scope; superusers can
access all repositories. Session-authenticated deletion requires a CSRF token.
Active imports return 409. Cleanup failures return 502 and retain database
records for retry; some external files/vectors may already have been removed.

Apply migration `chatbot.0094_repository_files` before deploying the updated
backend and import workers. New imports persist repository membership. Older
imports require a connected Google Drive session to match current folder file
IDs within the same organization. Files moved or removed from Drive since their
original import cannot be recovered by this lookup; the preview displays this
limitation. A failed or inaccessible folder listing prevents deletion.

Failed repositories can be deleted without Google Drive access. For failed legacy
imports, only directly linked media and their descendants are cleaned up; unlinked
media and vector data remain. The confirmation dialog explains this limitation.
