import json
import re

import requests

import chatbot.constants.constants as CONSTANTS
from django.http import HttpResponse, JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt


# Authentication comes solely from the supplied Google token, never session cookies.
@method_decorator(csrf_exempt, name='dispatch')
class GoogleDriveProxyView(View):
    """Forward a token-authenticated Drive request without persisting anything."""

    http_method_names = ['post', 'options']
    upstream_url = None

    def get_query_params(self, data):
        return {}

    def fetch_page(self, access_token, data):
        """Shared upstream request for the public API and repository sync worker."""
        return requests.get(
            self.upstream_url,
            headers={'Authorization': f'Bearer {access_token}'},
            params=self.get_query_params(data),
            timeout=CONSTANTS.GOOGLE_DRIVE_REQUEST_TIMEOUT_SECONDS,
            allow_redirects=False,
        )

    def post(self, request):
        try:
            data = json.loads(request.body)
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'error': 'Invalid JSON body'}, status=400)

        access_token = data.get('access_token') if isinstance(data, dict) else None
        if (
            not isinstance(access_token, str)
            or not access_token
            or not access_token.isascii()
            or any(character.isspace() or ord(character) < 32 for character in access_token)
        ):
            return JsonResponse({'error': 'A valid access_token string is required'}, status=400)

        try:
            self.get_query_params(data)
        except ValueError as error:
            return JsonResponse({'error': str(error)}, status=400)

        try:
            upstream = self.fetch_page(access_token, data)
        except requests.Timeout:
            return JsonResponse({'error': 'Google Drive request timed out'}, status=504)
        except requests.RequestException:
            return JsonResponse({'error': 'Unable to reach Google Drive'}, status=502)

        response = HttpResponse(
            upstream.content,
            status=upstream.status_code,
            content_type=upstream.headers.get('Content-Type', 'application/json'),
        )
        response['Cache-Control'] = 'no-store'
        return response


class GoogleDriveFolderContentsView(GoogleDriveProxyView):
    """List one page of immediate folder children without importing them."""

    upstream_url = CONSTANTS.GOOGLE_DRIVE_FILES_URL

    def get_query_params(self, data):
        folder_id = data.get('folder_id')
        if not isinstance(folder_id, str) or not re.fullmatch(CONSTANTS.GOOGLE_DRIVE_FILE_ID_PATTERN, folder_id):
            raise ValueError('A valid folder_id string is required')
        params = {
            'q': f"'{folder_id}' in parents and trashed=false",
            'pageSize': CONSTANTS.GOOGLE_DRIVE_PAGE_SIZE,
            'fields': CONSTANTS.GOOGLE_DRIVE_FOLDER_CONTENTS_FIELDS,
            'supportsAllDrives': 'true',
            'includeItemsFromAllDrives': 'true',
        }
        if 'page_token' in data:
            page_token = data['page_token']
            if not isinstance(page_token, str) or not page_token.strip():
                raise ValueError('page_token must be a non-empty string when provided')
            params['pageToken'] = page_token
        return params
