import django_filters
from math import ceil
from urllib.parse import urlencode
from rest_framework import generics
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status
from chatbot.filter.drf_filter import ChatSessionProfileFilter
from chatbot.models import ChatSession, BotVernacular, SessionFlowName, ChatType
from chatbot.models.company_models import CompanyChat, CompanyBot, Flow
from chatbot.models.profile_models import Profile
from chatbot.models.repository_models import Repository
from chatbot.models.repository_sync_models import RepositorySync
from chatbot.serializer.base_serializer import ChatSessionSerializer
from chatbot.serializer.company_serializer import (
    CompanyBotSerializer, BotVernacularSerializer, ImageConfigurationSerializer,
    FlowLanguagesSerializer, FlowConnectionInfoSerializer
)
from chatbot.serializer.profile_serializer import ProfileSerializer, CompanyChatSerializer
from chatbot.serializer.repository_serializer import RepositorySerializer, RepositorySyncSerializer
from chatbot.utils.company_utils import get_user_company, get_user_profile
import chatbot.constants.constants as CONSTANTS


class CompanyChatListCreateView(generics.ListCreateAPIView):
    queryset = CompanyChat.objects.all().order_by('created_at')
    serializer_class = CompanyChatSerializer
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend]
    filterset_fields = ['message', 'sender', 'receiver', 'session', 'status']


class CompanyChatRetrieveUpdateDestroyView(generics.RetrieveUpdateAPIView):
    queryset = CompanyChat.objects.all()
    serializer_class = CompanyChatSerializer


class CompanyBotListCreateView(generics.ListCreateAPIView):
    queryset = CompanyBot.objects.all()
    serializer_class = CompanyBotSerializer
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend]
    filterset_fields = ['name', 'company__name', 'llm_model', 'company__slug', 'route']


class CompanyBotRetrieveUpdateDestroyView(generics.RetrieveUpdateAPIView):
    queryset = CompanyBot.objects.all()
    serializer_class = CompanyBotSerializer


class BotVernacularListCreateView(generics.ListCreateAPIView):
    queryset = BotVernacular.objects.all()
    serializer_class = BotVernacularSerializer
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend]
    filterset_fields = ['company_bot', 'language', 'company_bot__route']


class BotVernacularRetrieveUpdateDestroyView(generics.RetrieveUpdateAPIView):
    queryset = BotVernacular.objects.all()
    serializer_class = BotVernacularSerializer


class ProfileListCreateView(generics.ListCreateAPIView):
    queryset = Profile.objects.all()
    serializer_class = ProfileSerializer
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend]
    filterset_fields = ['first_name', 'email', 'company__name', 'phone', 'company__slug']


class ProfileRetrieveUpdateDestroyView(generics.RetrieveUpdateAPIView):
    queryset = Profile.objects.all()
    serializer_class = ProfileSerializer


class ChatSessionListCreateView(generics.ListCreateAPIView):
    queryset = ChatSession.objects.all()
    serializer_class = ChatSessionSerializer
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend, ChatSessionProfileFilter]
    filterset_fields = ['session', 'project_id', 'user_id', 'profile', 'session_type']


class ChatSessionRetrieveUpdateDestroyView(generics.RetrieveUpdateAPIView):
    queryset = ChatSession.objects.all()
    serializer_class = ChatSessionSerializer
    filter_backends = [django_filters.rest_framework.DjangoFilterBackend]
    filterset_fields = ['session']


class ChatSessionRetrieveUpdateDestroyViewSession(generics.RetrieveUpdateAPIView):
    queryset = ChatSession.objects.all()
    serializer_class = ChatSessionSerializer
    lookup_field = 'session'


class FlowImageConfigView(generics.GenericAPIView):
    """
    API endpoint to get image configuration for a specific flow route.
    Query param: flow_route (required)
    Returns: ImageConfiguration object or 404
    """
    serializer_class = ImageConfigurationSerializer

    def get(self, request, *args, **kwargs):
        flow_route = request.query_params.get('flow_route')
        
        if not flow_route:
            return Response(
                {'error': 'flow_route query parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            flow = Flow.objects.select_related('image_config_id').get(
                flow_route=flow_route,
                active=True
            )
            
            if not flow.image_config_id:
                return Response(
                    {'error': 'No image configuration found for this flow'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            serializer = self.get_serializer(flow.image_config_id)
            return Response(serializer.data)
            
        except Flow.DoesNotExist:
            return Response(
                {'error': 'Flow not found or inactive'},
                status=status.HTTP_404_NOT_FOUND
            )


class FlowLanguagesView(generics.GenericAPIView):
    """
    API endpoint to get supported languages for a specific flow route.
    Query param: flow_route (required)
    Returns: List of language codes
    """
    serializer_class = FlowLanguagesSerializer
    
    def get(self, request, *args, **kwargs):
        flow_route = request.query_params.get('flow_route')
        
        if not flow_route:
            return Response(
                {'error': 'flow_route query parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            flow = Flow.objects.get(
                flow_route=flow_route,
                active=True
            )
            
            serializer = self.get_serializer(flow)
            return Response(serializer.data)
            
        except Flow.DoesNotExist:
            return Response(
                {'error': 'Flow not found or inactive'},
                status=status.HTTP_404_NOT_FOUND
            )


class FlowConnectionInfoView(generics.GenericAPIView):
    """
    API endpoint to get websocket URL and bot route for a flow.
    Query param: flow_route (required)
    Returns: websocket_url, bot route, isParentFlow flag, children flows, and image configuration
    """
    serializer_class = FlowConnectionInfoSerializer
    
    def get(self, request, *args, **kwargs):
        flow_route = request.query_params.get('flow_route')
        
        if not flow_route:
            return Response(
                {'error': 'flow_route query parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            flow = Flow.objects.select_related('bot', 'image_config').prefetch_related('child_flows').get(
                flow_route=flow_route
            )
            
            # Check if flow is active
            if not flow.active:
                return Response(
                    {'error': 'Flow is inactive'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            serializer = self.get_serializer(flow)
            return Response(serializer.data)
            
        except Flow.DoesNotExist:
            return Response(
                {'error': 'Flow not found'},
                status=status.HTTP_404_NOT_FOUND
            )


class RepositoryListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = RepositorySerializer

    def get_queryset(self):
        user = self.request.user
        queryset = Repository.objects.all().order_by('-created_at', 'id')

        if getattr(user, "is_superuser", False):
            return queryset

        user_company = get_user_company(user)
        if not user_company:
            return Repository.objects.none()

        user_profile = get_user_profile(user)
        if not user_profile:
            return Repository.objects.none()

        return queryset.filter(org_id=user_company.id, created_by=user_profile)

    def list(self, request, *args, **kwargs):
        try:
            page = int(request.query_params.get('page', 1))
            limit = int(request.query_params.get('limit', CONSTANTS.REPOSITORY_LISTING_MAX_PAGE_SIZE))
        except (TypeError, ValueError):
            return Response(
                {'error': 'page and limit must be integers'},
                status=status.HTTP_400_BAD_REQUEST
            )

        max_limit = CONSTANTS.REPOSITORY_LISTING_MAX_PAGE_SIZE

        if page < 1 or limit < 1:
            return Response(
                {'error': 'page and limit must be greater than 0'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if limit > max_limit:
            return Response(
                {'error': f'limit must be less than or equal to {max_limit}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        queryset = self.filter_queryset(self.get_queryset())
        total_count = queryset.count()
        start_index = (page - 1) * limit
        end_index = start_index + limit

        if start_index >= total_count:
            page_results = []
        else:
            page_results = queryset[start_index:end_index]

        serializer = self.get_serializer(page_results, many=True)

        total_pages = ceil(total_count / limit) if total_count else 0
        base_url = request.build_absolute_uri(request.path)
        query_params = request.query_params.copy()

        next_url = None
        if page < total_pages:
            query_params['page'] = str(page + 1)
            query_params['limit'] = str(limit)
            next_url = f"{base_url}?{urlencode(query_params, doseq=True)}"

        previous_url = None
        if page > 1 and total_pages > 0:
            query_params['page'] = str(page - 1)
            query_params['limit'] = str(limit)
            previous_url = f"{base_url}?{urlencode(query_params, doseq=True)}"

        response_message = "No repositories available."
        if total_count != 0:
            response_message = "Repository data fetched successfully."

        return Response({
            "message" : response_message,
            "result" : {
                "data" : serializer.data,
                "count" : total_count
            }
        })


class RepositorySyncView(RepositoryListView):
    """Queue and inspect syncs using the same access scope as repository listing."""
    http_method_names = ['get', 'post', 'head', 'options']

    def get(self, request, *args, **kwargs):
        repository = self.get_object()
        run = repository.syncs.order_by('-created_at').first()
        return Response({'result': RepositorySyncSerializer(run).data if run else None})

    def post(self, request, *args, **kwargs):
        from django.db import transaction
        from django.shortcuts import get_object_or_404
        from django.utils import timezone
        from chatbot.celery_tasks.knowledge_service.repository_sync_tasks import sync_google_drive_repository
        from chatbot.utils.repository_tokens import (
            validate_repository_sync_access, RepositoryAuthenticationRequired, RepositoryAccessDenied,
        )
        from requests.exceptions import RequestException
        from google.auth.exceptions import RefreshError, TransportError

        with transaction.atomic():
            repository = get_object_or_404(self.get_queryset().select_for_update(), pk=kwargs['pk'])
            self.check_object_permissions(request, repository)
            if repository.provider_type != CONSTANTS.GOOGLE_DRIVE:
                return Response({'error': 'Only Google Drive sync is supported.'}, status=400)
            if repository.status.upper() in CONSTANTS.REPOSITORY_BUSY_STATUSES or repository.syncs.filter(status__in=CONSTANTS.REPOSITORY_SYNC_ACTIVE_STATUSES).exists():
                return Response({'error': 'This repository already has an import or sync in progress.'}, status=409)
            try:
                validate_repository_sync_access(repository.pk, user_id=request.user.pk)
            except RepositoryAccessDenied as exc:
                return Response({'error': str(exc), 'error_code': exc.error_code}, status=403)
            except RepositoryAuthenticationRequired as exc:
                return Response({'error': str(exc), 'error_code': exc.error_code}, status=400)
            except (RequestException, RefreshError, TransportError):
                return Response({'error': 'Unable to verify Google Drive access. Please try again.'}, status=503)
            run = RepositorySync.objects.create(repository=repository, sync_type=CONSTANTS.REPOSITORY_SYNC_MANUAL, status=CONSTANTS.REPOSITORY_SYNC_QUEUED)
        # Publish only after the run is committed and visible to workers.
        try:
            sync_google_drive_repository.delay(str(run.pk), user_id=request.user.pk)
        except Exception:
            now = timezone.now()
            RepositorySync.objects.filter(pk=run.pk, status=CONSTANTS.REPOSITORY_SYNC_QUEUED).update(
                status=CONSTANTS.FAILED, end_time=now, total_failures=1,
                error_message='Unable to queue sync. Please retry.',
            )
            Repository.objects.filter(pk=repository.pk).update(
                last_failed_sync=now,
                last_error_message='Unable to queue sync. Please retry.', updated_at=now,
            )
            return Response({'error': 'Unable to queue sync. Please retry.'}, status=503)
        return Response({'message': 'Repository sync queued.', 'result': RepositorySyncSerializer(run).data}, status=202)


class RepositoryDetailView(RepositoryListView):
    """Use the listing's access scope for both preview and deletion."""
    http_method_names = ['get', 'delete', 'head', 'options']

    def get(self, request, *args, **kwargs):
        from chatbot.utils.repository_deletion import repository_files
        repository = self.get_object()
        files = repository_files(repository)
        return Response({
            'message': 'Repository files fetched successfully.',
            'result': {
                'repository': self.get_serializer(repository).data,
                'data': list(files.values('id', 'name', 'url', 'media_type', 'parent_id')),
                'count': files.count(),
            },
        })

    def delete(self, request, *args, **kwargs):
        from django.db import transaction
        from django.shortcuts import get_object_or_404
        from chatbot.models.repository_models import RepositoryDeleteLog
        from chatbot.utils.repository_deletion import repository_files, delete_repository

        with transaction.atomic():
            repository = get_object_or_404(self.get_queryset().select_for_update(), pk=kwargs['pk'])
            self.check_object_permissions(request, repository)
            files = repository_files(repository)
            repository_id = str(repository.pk)
            root_link = repository.root_link
            deleted_count = delete_repository(repository, files)
            RepositoryDeleteLog.objects.create(
                root_link=root_link,
                user_id=request.user.pk,
                deleted_media_count=deleted_count,
            )
        return Response({
            'message': 'Repository and its imported files deleted successfully.',
            'result': {'id': repository_id, 'deleted_files': deleted_count},
        })


class RepositoryFailedFilesView(RepositoryListView):
    """
    The files a PARTIAL repository's last import failed on, with a message for users for each, and the
    listing's access scope. A repository with any other status gets 409.
    """
    http_method_names = ['get', 'head', 'options']

    def get(self, request, *args, **kwargs):
        import chatbot.constants.dialogue_messages as MESSAGES
        from chatbot.utils.repository_failures import repository_failed_files
        repository = self.get_object()
        if repository.status != CONSTANTS.PARTIAL:
            return Response(
                {'error': MESSAGES.REPOSITORY_FAILED_FILES_NOT_PARTIAL_MESSAGE},
                status=status.HTTP_409_CONFLICT,
            )
        files = repository_failed_files(repository)
        return Response({
            'message': 'Repository failed files fetched successfully.',
            'result': {'data': files, 'count': len(files)},
        })
