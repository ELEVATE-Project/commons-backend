import os
import base64
from django.db import models
from django.db.models import Case, F, Value, When
from chatbot.models import Profile, CompanyBot, MediaTemplateChoices, PDFStrategyChoices, Tag, \
    FileTypeChoices, Company, MediaTypeChoices, FileDisplayMode, SourceProviderChoices, MediaStatus
from chatbot.constants.constants import MEDIA_FAILED_REASON_MAX_LENGTH
from shikshalokam.models.enums import PriorityChoices
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, TrigramSimilarity
from simple_history.models import HistoricalRecords
from chatbot.celery_tasks.knowledge_service.media_tasks import save_in_vector_db
from chatbot.utils.database_util import VECTOR_CALLBACK_ENABLED
import time
from django.utils.text import slugify
from django.db.models.signals import pre_delete
from django.dispatch import receiver

S3_BASE_URL = os.getenv('S3_MEDIA_URL')


class ProfileMedia(models.Model):
    """
    Stores media files uploaded by a user profile.
    Encodes files to base64 and provides public S3 access.
    """

    def get_file_upload_path(self, filename):
        folder_name = 'chatbot/profilemedia/{}'.format(self.profile.id)
        upload_path = f"{folder_name}/{filename}"
        return upload_path

    profile = models.ForeignKey(Profile, on_delete=models.CASCADE)
    file = models.FileField(upload_to=get_file_upload_path, max_length=1000)
    base64_str = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def get_public_url(self):
        # Assuming your S3 bucket is public, you can directly construct the URL
        return f"{S3_BASE_URL}{self.file.name}"

    def save(self, *args, **kwargs):
        self.base64_str = base64.b64encode(self.file.read()).decode('utf-8')
        super().save(*args, **kwargs)


class Media(models.Model):
    """
    Represents knowledge/media files linked to a company bot.
    Handles storage, preview generation, vector indexing, and similarity search.
    """

    def _get_org_slug(self):
        return self.organization.slug if self.organization else self.company_bot.company.slug

    def _generate_clean_filename(self, filename):
        timestamp = int(time.time())
        base_name, ext = os.path.splitext(filename)
        safe_name = slugify(base_name)[:40]
        return f"{timestamp}_{safe_name}{ext.lower()}"

    def get_file_upload_path(self, filename):
        clean_filename = self._generate_clean_filename(filename)
        org_slug = self._get_org_slug()

        return f'shikshalokam/media/{org_slug}/{clean_filename}'

    def get_thumbnail_upload_path(self, filename):
        clean_filename = self._generate_clean_filename(filename)
        org_slug = self._get_org_slug()

        return f'shikshalokam/media/{org_slug}/thumbnails/{clean_filename}'

    def save(self, *args, company_slug=None, **kwargs):
        is_new = self.pk is None
        file_changed = False

        # Check if file has changed (for updates)
        if not is_new and self.pk:
            try:
                old_instance = Media.objects.get(pk=self.pk)
                file_changed = old_instance.file != self.file
            except Media.DoesNotExist:
                pass

        if VECTOR_CALLBACK_ENABLED:
            # Every save indexes the file again, so its indexing status starts again at QUEUED
            self.status = MediaStatus.QUEUED
            self.failed_stage = None
            self.failed_reason = None

        super().save(*args, **kwargs)

        if is_new or file_changed:
            from chatbot.celery_tasks.knowledge_service.media_tasks import generate_media_preview
            # Schedule preview generation with a small delay
            generate_media_preview.apply_async(args=(self.id,), countdown=2)

        if is_new:
            task = save_in_vector_db.apply_async(args=(self.id, company_slug), countdown=1)
            return task.id
        else:
            from chatbot.celery_tasks.knowledge_service.media_tasks import delete_from_vector_db
            try:
                result = delete_from_vector_db(self.id)
                status_code = result if isinstance(result, int) else 200
                if status_code != 200:
                    raise Exception(f"Vector DB deletion failed with status {status_code}")

                print(f"Vector DB deletion status for media_id {self.id}: {status_code}")
                task = save_in_vector_db.apply_async(args=(self.id, company_slug), countdown=1)
                from celery.result import AsyncResult
                return task.id
            except Exception as e:
                print(f"Error deleting from vector DB for media_id {self.id}: {str(e)}")
                status_code = 500
                if VECTOR_CALLBACK_ENABLED:
                    # The file is not indexed again, so it must not stay QUEUED
                    Media.update_status(self.id, MediaStatus.FAILED, self.updated_at,
                                        reason=f"Indexing was not started: {e}")
            # task = update_in_vector_db.apply_async(args=(self.id, company_slug), countdown=1)
            return

    def delete(self, *args, **kwargs):
        super().delete(*args, **kwargs)

    @classmethod
    def update_status(cls, media_id, new_status, run_ref, reason=None):
        """
        Write the indexing status of one save of the file, from Commons or a Vector service callback.
        run_ref is the updated_at the file was sent with, so a report from an older save matches no row.
        Written with update(), because save() would index the file again. Returns False when nothing
        was written.
        """
        changes = {'status': new_status, 'failed_stage': None, 'failed_reason': None}
        if new_status == MediaStatus.FAILED:
            # The stage is the one the file was in: EMBEDDING once that was reported, else PROCESSING.
            # A repeated FAILED report keeps the stage of the first.
            changes['failed_stage'] = Case(
                When(status=MediaStatus.FAILED, then=F('failed_stage')),
                When(status=MediaStatus.EMBEDDING, then=Value(MediaStatus.EMBEDDING)),
                default=Value(MediaStatus.PROCESSING),
            )
            changes['failed_reason'] = (reason or '')[:MEDIA_FAILED_REASON_MAX_LENGTH]
        return cls.objects.filter(id=media_id, updated_at=run_ref).update(**changes) > 0

    @classmethod
    def find_trigram_similar(
            cls, extracted_text, company_slug, similarity_threshold=0.85, exclude_id=None
    ):
        """
        Find media with similar text using trigram similarity (local check)
        """
        if not extracted_text or len(extracted_text.strip()) < 50:
            return []

        text_sample = extracted_text[:1500].strip()

        company = Company.objects.get(slug=company_slug)
        queryset = cls.objects.filter(company_bot__company=company)

        if exclude_id:
            queryset = queryset.exclude(id=exclude_id)

        similar_media = (
            queryset
            .annotate(
                similarity=TrigramSimilarity('extracted_text', text_sample)
            )
            .filter(similarity__gte=similarity_threshold)
            .order_by('-similarity')
            .values('id', 'name', 'similarity', 'created_at', 'file')[:5]
        )

        return list(similar_media)

    def get_s3_url(self):
        return f"{S3_BASE_URL}{self.file.name}"

    def get_thumbnail_s3_url(self):
        if not self.thumbnail:
            return None
        return f"{S3_BASE_URL}{self.thumbnail.name}"

    name = models.CharField(max_length=1000)
    organization = models.ForeignKey(Company, on_delete=models.CASCADE, null=True, blank=True)
    url = models.URLField(max_length=1000, null=True, blank=True)
    source_provider = models.CharField(
        max_length=100,
        choices=SourceProviderChoices.choices,
        null=True,
        blank=True,
        help_text="Source provider of the media (e.g. Google Drive, OneDrive, Local)"
    )
    priority = models.CharField(max_length=50, default=PriorityChoices.P1, choices=PriorityChoices.choices)
    media_type = models.CharField(max_length=100, choices=FileTypeChoices.choices, default=FileTypeChoices.TXT)
    company_bot = models.ForeignKey(CompanyBot, on_delete=models.DO_NOTHING)
    file = models.FileField(upload_to=get_file_upload_path, max_length=1000)
    markdown_file = models.FileField(upload_to=get_file_upload_path, max_length=1000, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    extracted_text = models.TextField(null=True, blank=True)
    tags = models.ManyToManyField(Tag, related_name="medias")
    primary_theme = models.ForeignKey(
        'ResourceTheme', to_field='code', db_column='primary_theme_code', limit_choices_to={'is_primary': True},
        on_delete=models.SET_NULL, null=True, blank=True, related_name='primary_media'
    )
    primary_theme_name = models.CharField(max_length=255, null=True, blank=True, editable=False)
    primary_theme_confidence = models.FloatField(null=True, blank=True)
    primary_theme_reasoning = models.TextField(null=True, blank=True)

    needs_review = models.BooleanField(default=False, db_index=True)
    external_file_id = models.CharField(
        max_length=300, null=True, blank=True,
        help_text=(
            "External provider file identifier used for vector indexing "
            "(e.g. OpenAI Files API file_id)"
        )
    )
    parent = models.ForeignKey(
        'self', on_delete=models.CASCADE, null=True, blank=True, related_name='subdocuments'
    )
    display_mode = models.CharField(
        max_length=20, choices=FileDisplayMode.choices, default=FileDisplayMode.VISIBLE
    )
    view_count = models.PositiveBigIntegerField(default=0)
    download_count = models.PositiveBigIntegerField(default=0)
    thumbnail = models.ImageField(
        upload_to=get_thumbnail_upload_path, max_length=1000, null=True, blank=True,
        help_text="Auto-generated preview thumbnail"
    )
    # Media indexing status. failed_stage and failed_reason are set only while status is FAILED;
    # failed_reason is for developers and is never shown to users.
    status = models.CharField(
        max_length=20, choices=MediaStatus.choices, null=True, blank=True, db_index=True
    )
    failed_stage = models.CharField(max_length=20, choices=MediaStatus.choices, null=True, blank=True)
    failed_reason = models.TextField(null=True, blank=True)
    # Repository import that saved this file, so its indexing failures can mark the repository PARTIAL
    repository = models.ForeignKey(
        'Repository', on_delete=models.SET_NULL, null=True, blank=True, related_name='media_files'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    history = HistoricalRecords(
        excluded_fields=['source_provider', 'status', 'failed_stage', 'failed_reason', 'repository']
    )

    def __str__(self):
        return self.name

    class Meta:
        indexes = [
            GinIndex(
                SearchVector('extracted_text', config='english'),
                name='media_extracted_text_gin'
            ),
            GinIndex(
                fields=['extracted_text'], name='media_extracted_text_trgm',
                opclasses=['gin_trgm_ops'],
            )
        ]


class MediaImage(models.Model):
    """
    Stores images extracted or associated with a Media document.
    Maintains ordering and metadata like page number and dimensions.
    """

    def get_file_upload_path(self, filename):
        folder_name = f'shikshalokam/media/{self.media.company_bot.id}/images'
        upload_path = f"{folder_name}/{filename}"
        return upload_path

    name = models.CharField(max_length=1000)
    file = models.FileField(upload_to=get_file_upload_path, max_length=1000, null=True, blank=True)
    media = models.ForeignKey(Media, on_delete=models.CASCADE, related_name='images')
    page = models.IntegerField(null=True, blank=True)
    index = models.IntegerField(default=0)
    width = models.IntegerField(null=True, blank=True)
    height = models.IntegerField(null=True, blank=True)
    media_type = models.CharField(max_length=100, choices=MediaTypeChoices.choices, null=True, blank=True)
    base64_str = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['page', 'index']

    def __str__(self):
        return f"Image {self.index} for {self.media.name}"


class MediaVector(models.Model):
    """
    Stores vector database reference IDs for a Media document.
    Used for semantic search and embedding-based retrieval.
    """

    media = models.ForeignKey(Media, on_delete=models.CASCADE, related_name='media_vector')
    vector_id = models.CharField(max_length=1000, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class KeyValue(models.Model):
    """
    Stores structured key-value metadata associated with a Media document.
    Used for tagging or storing extracted attributes.
    """

    media = models.ForeignKey(Media, on_delete=models.CASCADE, related_name='key_values')
    key = models.CharField(max_length=1000)
    value = models.TextField(null=True, blank=True)

    def __str__(self):
        return f"{self.key}: {self.value}"


class MediaTemplate(models.Model):
    """
    Defines reusable templates for processing or rendering Media content.
    Supports different template types and PDF handling strategies.
    """

    name = models.CharField(max_length=100, null=True, unique=True)
    template_content = models.TextField(null=True)
    template_type = models.CharField(choices=MediaTemplateChoices.choices, max_length=100, null=True)
    pdf_strategy = models.CharField(choices=PDFStrategyChoices.choices, max_length=100, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


@receiver(pre_delete, sender=Media)
def delete_media_from_vector_db_signal(sender, instance, **kwargs):
    from chatbot.celery_tasks.knowledge_service.media_tasks import delete_from_vector_db

    try:
        result = delete_from_vector_db(instance.id)
        status_code = result if isinstance(result, int) else 200
        print(f"Vector DB deletion status for media_id {instance.id}: {status_code}")
    except Exception as e:
        print(f"Error deleting from vector DB for media_id {instance.id}: {str(e)}")
