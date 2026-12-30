from uuid import UUID

from django.contrib import admin, messages
from django import forms
from django.shortcuts import render
from django.http import HttpResponseRedirect
from django.contrib.admin.decorators import action
from .generic_upload_admin import BatchUploadMixin
from chatbot.filter.custom_date_from_filter import CustomAdvanceDateFilter
from chatbot.form.media.media_form import MediaAdminForm
from chatbot.models import Tag, Profile, TagChoices, TagSourceChoices
from chatbot.models.media_models import Media, KeyValue, MediaImage
from chatbot.models.repository_models import Repository
from chatbot.models.theme_models import MediaSecondaryTheme
from chatbot.models.enums import FileDisplayMode, ProfileType
from simple_history.admin import SimpleHistoryAdmin
from chatbot.utils.knowledge_service.cache_manager import GetCachedItemView
from chatbot.views.Media.extract_views import BatchMediaExtractView, BatchMediaRetryExtractView
from chatbot.views.Media.save_views import BatchMediaSaveView, BatchMediaRetrySaveView
from chatbot.views.Media.status_views import BatchMediaTaskStatusView, VectorDBTaskStatusView, ThemeMappingStatusView
from chatbot.views.Media.upload_views import BatchMediaUploadView
from chatbot.views.Media.drive_upload import DriveUploadView
from chatbot.views.Media.google_drive_integration import (
    GoogleDriveIntegrationView,
    GoogleDriveAuthView,
    GoogleDriveCallbackView,
    GoogleDriveFileImportView
)
from chatbot.utils.company_utils import get_company_queryset_for_user, get_user_company, get_user_profile
from chatbot.constants.constants import ADMIN_THEME_WAIT_TIMEOUT_SECONDS
from chatbot.utils.themes.theme_classification_service import (
    ThemeMessageLevel, enqueue_theme_classification, theme_outcome_message, wait_for_theme_classification
)

THEME_CLASSIFICATION_INPUT_FIELDS = frozenset({'name', 'file', 'description', 'extracted_text', 'manual_tags'})
THEME_SUMMARY_FIELDS = frozenset({'description', 'extracted_text'})
THEME_MESSAGE_LEVELS = {
    ThemeMessageLevel.SUCCESS: messages.SUCCESS,
    ThemeMessageLevel.WARNING: messages.WARNING,
    ThemeMessageLevel.ERROR: messages.ERROR,
    ThemeMessageLevel.INFO: messages.INFO,
}


class MediaOrganizationFilter(admin.SimpleListFilter):
    title = 'Organization'
    parameter_name = 'organization'

    def lookups(self, request, model_admin):
        if request.user.is_superuser:
            companies = model_admin.get_queryset(request).exclude(
                organization__isnull=True
            ).values_list(
                'organization__id', 'organization__name'
            ).distinct().order_by('organization__name')
            return [(company_id, name) for company_id, name in companies if company_id and name]

        user_company = get_user_company(request.user)
        if user_company:
            return [(user_company.id, user_company.name)]

        return []

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(organization__id=self.value())
        return queryset


class MediaRepositoryFilter(admin.SimpleListFilter):
    title = 'Repository'
    parameter_name = 'repository'

    def has_output(self):
        # Keep the dropdown visible even when this user has no repositories.
        return True

    def repositories(self, request):
        repositories = Repository.objects.all()
        if request.user.is_superuser:
            return repositories
        company = get_user_company(request.user)
        return repositories.filter(org_id=company.pk) if company else repositories.none()

    def lookups(self, request, model_admin):
        return [
            (str(repository.pk), repository.repository_name or repository.root_link)
            for repository in self.repositories(request).order_by('repository_name', 'id')
        ]

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        try:
            repository_id = UUID(self.value())
        except (ValueError, TypeError, AttributeError):
            return queryset.none()
        return queryset.filter(
            repository_id=repository_id,
            repository_id__in=self.repositories(request).values('pk'),
        )


MEDIA_STATUS_NOT_TRACKED_LABEL = 'Not tracked'


def media_status_label(status):
    """A stored indexing status as a label: COMPLETED -> Completed; no status -> Not tracked."""
    return status.replace('_', ' ').capitalize() if status else MEDIA_STATUS_NOT_TRACKED_LABEL


class MediaIndexingStatusFilter(admin.SimpleListFilter):
    title = 'Indexing status'
    parameter_name = 'status'
    NOT_TRACKED = 'none'

    def lookups(self, request, model_admin):
        # The statuses stored, whatever the Vector service sent
        statuses = (model_admin.get_queryset(request).exclude(status__isnull=True)
                    .order_by('status').values_list('status', flat=True).distinct())
        return [*((status, media_status_label(status)) for status in statuses),
                (self.NOT_TRACKED, MEDIA_STATUS_NOT_TRACKED_LABEL)]

    def queryset(self, request, queryset):
        if self.value() == self.NOT_TRACKED:
            return queryset.filter(status__isnull=True)
        if self.value():
            return queryset.filter(status=self.value())
        return queryset


class KeyValueInline(admin.TabularInline):
    model = KeyValue
    extra = 1


class MediaSecondaryThemeInline(admin.TabularInline):
    model = MediaSecondaryTheme
    extra = 0
    fields = ('theme', 'theme_status', 'match_type', 'confidence', 'reasoning', 'created_at')
    readonly_fields = fields
    can_delete = False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('theme')

    @admin.display(description='Status')
    def theme_status(self, obj):
        return obj.theme.get_status_display()

    def has_add_permission(self, request, obj=None):
        return False


class MediaImagesInline(admin.TabularInline):
    model = MediaImage
    extra = 1
    fk_name = 'media'
    fields = ('name', 'media_type', 'page', 'width', 'height')
    readonly_fields = ('created_at',)


@admin.register(Media)
class MediaAdmin(SimpleHistoryAdmin, admin.ModelAdmin):
    form = MediaAdminForm
    list_display = (
        'file_name', 'get_title', 'primary_theme', 'get_organization',
        'media_type', 'source_provider', 'display_mode', 'indexing_status', 'parent__name', 'view_count',
        'download_count', 'updated_at', 'created_at'
    )
    list_filter = (
        CustomAdvanceDateFilter,
        'display_mode',
        MediaIndexingStatusFilter,
        'source_provider',
        MediaOrganizationFilter,
        MediaRepositoryFilter,
        'name',
        'media_type',
        'company_bot',
        'primary_theme',
        'needs_review'
    )
    search_fields = ('name', 'key_values__value')
    actions = ['export_selected', 'change_display_mode_action']
    list_export = ('csv', 'xlsx')
    inlines = [KeyValueInline, MediaImagesInline, MediaSecondaryThemeInline]
    raw_id_fields = ('company_bot', 'parent', 'organization')
    date_hierarchy = 'created_at'
    readonly_fields = ('view_count', 'download_count', 'thumbnail')
    ordering = ('-created_at',)

    def file_name(self, obj):
        return obj.name

    file_name.short_description = "File name"

    def get_title(self, obj):
        """Get TITLE from key-value pairs"""
        try:
            title_kv = obj.key_values.filter(key__iexact='title').first()
            if title_kv and title_kv.value:
                # Truncate long titles for display
                title = title_kv.value
                if len(title) > 50:
                    return f"{title[:47]}..."
                return title
            return "-"
        except Exception:
            return "-"

    get_title.short_description = 'Title'
    get_title.admin_order_field = 'key_values__value'

    @admin.display(description='Secondary themes')
    def get_secondary_themes(self, obj):
        return ', '.join(link.theme.name for link in obj.secondary_theme_links.all()) or '-'

    def get_organization(self, obj):
        return obj.organization.name if obj.organization else "-"

    get_organization.short_description = 'Organization'
    get_organization.admin_order_field = 'organization__name'

    @admin.display(description='Indexing status', ordering='status')
    def indexing_status(self, obj):
        return media_status_label(obj.status)

    def get_queryset(self, request):
        """Optimize queries by prefetching related objects"""
        qs = super().get_queryset(request).select_related(
            'organization', 'parent', 'primary_theme'
        ).prefetch_related('key_values', 'tags', 'secondary_theme_links__theme')

        if request.user.is_superuser:
            return qs

        user_company = get_user_company(request.user)
        if user_company:
            return qs.filter(organization=user_company)

        return qs.none()

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'organization':
            kwargs['queryset'] = get_company_queryset_for_user(request.user)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        if change and 'primary_theme' in form.changed_data:
            obj.primary_theme_name = obj.primary_theme.name if obj.primary_theme else None
            obj.primary_theme_reasoning = None
            obj.needs_review = obj.primary_theme_id is None
        super().save_model(request, obj, form, change)

        manual_tags = getattr(obj, '_manual_tags_to_set', [])
        auto_tags = getattr(obj, '_auto_tags_to_preserve', [])

        print("manual_tags to set:", manual_tags)
        print("auto_tags to preserve:", auto_tags)

        obj.tags.set(manual_tags + auto_tags)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if self.needs_theme_classification(form, formsets, change):
            changed = set(form.changed_data)
            use_file_text = change and 'file' in changed and not THEME_SUMMARY_FIELDS & changed
            request.theme_classification = (
                enqueue_theme_classification(form.instance.pk, use_file_text=use_file_text), form.instance.name
            )

    @staticmethod
    def needs_theme_classification(form, formsets, change):
        if 'primary_theme' in form.changed_data:
            return False
        if not change:
            # New subdocuments are not mapped on upload; the theme script maps existing ones.
            return not form.instance.parent_id
        if THEME_CLASSIFICATION_INPUT_FIELDS.intersection(form.changed_data):
            return True
        return any(formset.model is KeyValue and formset.has_changed() for formset in formsets)

    def add_view(self, request, form_url='', extra_context=None):
        response = super().add_view(request, form_url, extra_context)
        return self.wait_for_theme_mapping(request, response)

    def change_view(self, request, object_id, form_url='', extra_context=None):
        response = super().change_view(request, object_id, form_url, extra_context)
        return self.wait_for_theme_mapping(request, response)

    def wait_for_theme_mapping(self, request, response):
        pending = getattr(request, 'theme_classification', None)
        if not pending or response.status_code != 302:
            return response
        task_id, media_name = pending
        outcome = wait_for_theme_classification(task_id, ADMIN_THEME_WAIT_TIMEOUT_SECONDS)
        level, message = theme_outcome_message(media_name, outcome)
        self.message_user(request, message, THEME_MESSAGE_LEVELS[level])
        return response

    def get_fieldsets(self, request, obj=None):
        # Check if user is a MODERATOR
        is_moderator = False
        profile = get_user_profile(request.user)
        if profile:
            is_moderator = profile.profile_type == ProfileType.MODERATOR
            print("Is User Moderator: ", is_moderator)

        if is_moderator:
            base_fields = ('name', 'organization', 'file', 'markdown_file', 'thumbnail', 'url', 'display_mode', 'description', 'extracted_text',
                           'media_type', 'view_count', 'download_count')
        else:
            base_fields = (
                'name', 'organization', 'file', 'markdown_file', 'thumbnail', 'url', 'display_mode', 'description', 'extracted_text', 'priority',
                'media_type', 'company_bot', 'parent', 'view_count', 'download_count'
            )

        fieldsets = [
            (None, {
                'fields': base_fields
            }),
            ('Manual Tags', {
                'fields': ('manual_tags',),
            }),
        ]

        if obj and obj.pk:
            fieldsets.insert(1, ('Theme', {
                'fields': ('primary_theme',),
                'description': 'Mapped automatically on upload; pick another primary theme to override it.'
            }))

        if obj and obj.pk:
            has_auto_tags = obj.tags.filter(
                source_type__in=[
                    TagSourceChoices.AI_EXTRACTED,
                    TagSourceChoices.AI_GENERATED,
                ]
            ).exists()

            if has_auto_tags:
                fieldsets.append(
                    ('Auto Tags', {
                        'fields': ('auto_tags',),
                        'description': 'Automatically generated tags'
                    })
                )

        return fieldsets

    def get_actions(self, request):
        """Remove the delete selected action"""
        actions = super().get_actions(request)
        # if 'delete_selected' in actions:
        #     del actions['delete_selected']
        return actions

    @action(description="Change display mode")
    def change_display_mode_action(self, request, queryset):
        """
        Custom action to change display_mode for selected Media objects.
        Redirects to a change form where user can select the new display_mode.
        """
        # Store the selected objects in the session for processing
        selected_ids = queryset.values_list('id', flat=True)
        request.session['selected_media_ids'] = list(selected_ids)

        # Redirect to the display mode change view
        return HttpResponseRedirect(f"{request.path}change-display-mode/")

    def change_display_mode(self, request):
        """
        View to handle display mode changes for selected media objects.
        """
        selected_ids = request.session.get('selected_media_ids', [])

        if not selected_ids:
            self.message_user(request, "No files selected.", level="error")
            return HttpResponseRedirect(request.META.get('HTTP_REFERER', '../'))

        if request.method == 'POST':
            new_display_mode = request.POST.get('display_mode')
            apply_to = request.POST.get('apply_to', 'selected')

            if not new_display_mode:
                self.message_user(request, "Please select a display mode.", level="error")
                return HttpResponseRedirect(request.path)

            # Determine which objects to update
            if apply_to == 'all':
                media_objects = Media.objects.all()
            else:
                media_objects = Media.objects.filter(id__in=selected_ids)

            # Update display_mode for selected/all objects
            updated_count = media_objects.update(display_mode=new_display_mode)

            self.message_user(
                request,
                f"Successfully updated display mode for {updated_count} file(s) to '{new_display_mode}'."
            )

            # Clear the session
            if 'selected_media_ids' in request.session:
                del request.session['selected_media_ids']

            return HttpResponseRedirect('../')

        # GET request - show the form
        context = {
            'title': 'Change Display Mode',
            'selected_count': len(selected_ids),
            'display_mode_choices': FileDisplayMode.choices,
        }
        return render(request, 'admin/change_display_mode.html', context)

    def get_urls(self):
        """Add custom URLs for batch upload and display mode change"""
        from django.urls import path
        urls = super().get_urls()
        custom_urls = [
            path(
                'change-display-mode/',
                self.admin_site.admin_view(self.change_display_mode),
                name='chatbot_media_change_display_mode'
            ),
            path('batch-upload/',
                 self.admin_site.admin_view(BatchMediaUploadView.as_view()),
                 name='chatbot_media_batch_upload'),
            path('google-drive/',
                 self.admin_site.admin_view(GoogleDriveIntegrationView.as_view()),
                 name='chatbot_media_google_drive'),
            path('drive-upload/',
                 self.admin_site.admin_view(DriveUploadView.as_view()),
                 name='chatbot_media_drive_upload'),
            path('google-drive/auth/',
                 self.admin_site.admin_view(GoogleDriveAuthView.as_view()),
                 name='chatbot_media_google_drive_auth'),
            path('google-drive/callback/',
                 self.admin_site.admin_view(GoogleDriveCallbackView.as_view()),
                 name='chatbot_media_google_drive_callback'),
            path('google-drive/files/import/',
                 self.admin_site.admin_view(GoogleDriveFileImportView.as_view()),
                 name='chatbot_media_google_drive_file_import'),
            path('api/batch-extract/',
                 self.admin_site.admin_view(BatchMediaExtractView.as_view()),
                 name='chatbot_media_batch_extract'),
            path('api/batch-save/',
                 self.admin_site.admin_view(BatchMediaSaveView.as_view()),
                 name='chatbot_media_batch_save'),
            path('api/batch-task-status/',
                 self.admin_site.admin_view(BatchMediaTaskStatusView.as_view()),
                 name='chatbot_media_task_status'),
            path('api/retry-extract/',
                 self.admin_site.admin_view(BatchMediaRetryExtractView.as_view()),
                 name='chatbot_media_retry_extract'),
            path('api/retry-save/',
                 self.admin_site.admin_view(BatchMediaRetrySaveView.as_view()),
                 name='chatbot_media_retry_save'),
            path('api/vector-db-task-status/',
                 self.admin_site.admin_view(VectorDBTaskStatusView.as_view()),
                 name='chatbot_media_vector_db_task_status'),
            path('api/theme-mapping-status/',
                 self.admin_site.admin_view(ThemeMappingStatusView.as_view()),
                 name='chatbot_media_theme_mapping_status'),
            path('api/get-cached-item/',
                 self.admin_site.admin_view(GetCachedItemView.as_view()),
                 name='chatbot_media_get_cached_item'),
        ]
        return custom_urls + urls

    def delete_queryset(self, request, queryset):
        errors = []

        for obj in queryset:
            try:
                obj.delete()
            except Exception as e:
                errors.append(f"{obj.id}: {str(e)}")

        if errors:
            self.message_user(
                request,
                f"Some files failed to delete:\n" + "\n".join(errors),
                level="error"
            )


class MasterTagAdminForm(forms.ModelForm):
    is_theme = forms.TypedChoiceField(
        choices=((False, 'False'), (True, 'True')),
        coerce=lambda value: value in (True, 'True', 'true', '1', 1),
        initial=False,
        required=True,
        label='Is theme'
    )

    class Meta:
        model = Tag
        fields = '__all__'


@admin.register(Tag)
class MasterTagAdmin(BatchUploadMixin, admin.ModelAdmin):
    form = MasterTagAdminForm
    list_display = ('name', 'status', 'is_theme_value', 'source_type', 'created_by', 'created_at')
    list_filter = (
        CustomAdvanceDateFilter,
        'name',
        'is_theme',
        'created_by',
        'source_type'
    )
    fields = (
        'name',
        'status',
        'description',
        'is_theme',
        'icon',
        'source_type',
        'company',
        'created_by'
    )
    raw_id_fields = ('created_by',)
    readonly_fields = ('source_type', 'company', 'created_by')
    search_fields = ('name', 'description')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)

    enable_batch_upload = True
    batch_upload_fields = ['name', 'status', 'description', 'is_theme', 'icon', 'created_by']

    def is_theme_value(self, obj):
        return 'True' if obj.is_theme else 'False'

    is_theme_value.short_description = 'Is theme'
    is_theme_value.admin_order_field = 'is_theme'

    def save_model(self, request, obj, form, change):
        print("In save")
        if not obj.pk:
            print("obj.pk= ", obj.pk)
            try:
                print("request.user.email: ", request.user.email)
                profile = Profile.objects.get(email=request.user.email)
                print("profile found: ", profile)
            except Profile.DoesNotExist:
                print("Exception profile doesnot exist")
                profile = None
            obj.created_by = profile
            obj.status = TagChoices.APPROVED
            obj.source_type = TagSourceChoices.MANUAL
        super().save_model(request, obj, form, change)
