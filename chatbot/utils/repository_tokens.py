"""Persist encrypted refresh tokens; keep OAuth access tokens in memory only."""
import json
import os

import requests

from cryptography.fernet import Fernet, InvalidToken
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone
from google.auth.transport.requests import Request
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials


import chatbot.constants.constants as CONSTANTS


class RepositoryAuthenticationRequired(Exception):
    error_code = CONSTANTS.GOOGLE_DRIVE_REAUTH_REQUIRED
    message = CONSTANTS.GOOGLE_DRIVE_REAUTH_MESSAGE

    def __init__(self):
        super().__init__(self.message)


class RepositoryConnectionRequired(RepositoryAuthenticationRequired):
    error_code = CONSTANTS.GOOGLE_DRIVE_CONNECTION_REQUIRED
    message = CONSTANTS.GOOGLE_DRIVE_CONNECTION_MESSAGE


class RepositoryAccessDenied(Exception):
    error_code = CONSTANTS.GOOGLE_DRIVE_ACCESS_DENIED

    def __init__(self):
        super().__init__(CONSTANTS.GOOGLE_DRIVE_ACCESS_DENIED_MESSAGE)


def is_repository_auth_error(exc):
    return isinstance(exc, RepositoryAuthenticationRequired) or (
        isinstance(exc, RefreshError) and not getattr(exc, 'retryable', False)
    )


def _cipher():
    key = os.environ.get('REPOSITORY_TOKEN_ENCRYPTION_KEY')
    if not key:
        raise ImproperlyConfigured('REPOSITORY_TOKEN_ENCRYPTION_KEY is required.')
    try:
        return Fernet(key.encode('ascii'))
    except (ValueError, UnicodeError) as exc:
        raise ImproperlyConfigured('Invalid repository token encryption key.') from exc


def encrypt_token(value):
    return _cipher().encrypt(value.encode('utf-8')).decode('ascii')


def decrypt_token(value):
    return _cipher().decrypt(value.encode('ascii')).decode('utf-8')


def _credential_defaults(credentials):
    # Reconnection may use another Google account; never retain its predecessor's token.
    if not credentials.refresh_token:
        raise RepositoryAuthenticationRequired()
    return {'encrypted_refresh_token': encrypt_token(credentials.refresh_token)}


def save_repository_credentials(repository, credentials, user_id=None):
    from chatbot.models.repository_models import Repository
    from chatbot.models.repository_token_models import RepositoryToken

    with transaction.atomic():
        # Serialize creation even without a repository/user unique constraint.
        Repository.objects.select_for_update().get(pk=repository.pk)
        stored, _ = RepositoryToken.objects.update_or_create(
            repository=repository,
            user_id=user_id,
            defaults=_credential_defaults(credentials),
        )
    return stored


def credentials_from_refresh_token(refresh_token):
    """Exchange a refresh token for credentials used only by the current process."""
    from chatbot.views.Media.google_drive_integration import (
        GOOGLE_DRIVE_SCOPES, get_client_secret_path,
    )

    if not refresh_token:
        raise RepositoryAuthenticationRequired()
    with open(get_client_secret_path()) as client_file:
        config = json.load(client_file)
    client = config.get('web') or config.get('installed')
    credentials = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri=client['token_uri'],
        client_id=client['client_id'],
        client_secret=client['client_secret'],
        scopes=GOOGLE_DRIVE_SCOPES,
    )
    try:
        credentials.refresh(Request())
    except RefreshError as exc:
        if is_repository_auth_error(exc):
            raise RepositoryAuthenticationRequired() from exc
        raise
    return credentials


def load_repository_credentials(repository_id, *, user_id=None):
    from chatbot.models.repository_token_models import RepositoryToken

    try:
        stored = RepositoryToken.objects.get(repository_id=repository_id, user_id=user_id)
    except RepositoryToken.DoesNotExist as exc:
        raise RepositoryConnectionRequired() from exc
    try:
        refresh_token = (decrypt_token(stored.encrypted_refresh_token)
                         if stored.encrypted_refresh_token else None)
    except (InvalidToken, UnicodeError, ValueError) as exc:
        raise RepositoryAuthenticationRequired() from exc
    credentials = credentials_from_refresh_token(refresh_token)
    if credentials.refresh_token != refresh_token:
        # Preserve a rotated refresh token without overwriting a concurrent reconnection.
        RepositoryToken.objects.filter(
            pk=stored.pk, encrypted_refresh_token=stored.encrypted_refresh_token,
        ).update(**_credential_defaults(credentials), updated_at=timezone.now())
    return credentials


def validate_repository_sync_access(repository_id, *, user_id=None):
    """Require access to this repository's folder before accepting a manual sync."""
    from chatbot.models.repository_models import Repository
    from chatbot.views.Media.google_drive_integration import extract_folder_id

    credentials = load_repository_credentials(repository_id, user_id=user_id)
    repository = Repository.objects.get(pk=repository_id)
    folder_id = extract_folder_id(repository.root_link)
    if not folder_id:
        raise RepositoryAccessDenied()
    # Google may reject a revoked token even when its stored expiry is in the future.
    for attempt in range(2):
        response = requests.get(
            f'{CONSTANTS.GOOGLE_DRIVE_FILES_URL}/{folder_id}',
            params={'fields': CONSTANTS.GOOGLE_DRIVE_FOLDER_VALIDATION_FIELDS, 'supportsAllDrives': 'true'},
            headers={'Authorization': f'Bearer {credentials.token}'},
            timeout=CONSTANTS.GOOGLE_DRIVE_AUTH_TIMEOUT_SECONDS,
        )
        if response.status_code in (403, 404):
            # Quota failures must remain retryable rather than prompting reconnection.
            reasons = {
                error.get('reason')
                for error in response.json().get('error', {}).get('errors', [])
            }
            if reasons & CONSTANTS.GOOGLE_DRIVE_QUOTA_ERROR_REASONS:
                response.raise_for_status()
            raise RepositoryAccessDenied()
        if response.status_code != 401:
            response.raise_for_status()
            folder = response.json()
            if folder.get('trashed') or folder.get('mimeType') != CONSTANTS.GOOGLE_DRIVE_FOLDER_MIME_TYPE:
                raise RepositoryAccessDenied()
            return
        if attempt == 0:
            credentials = load_repository_credentials(repository_id, user_id=user_id)
    raise RepositoryAuthenticationRequired()
