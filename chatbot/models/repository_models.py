import uuid6

from django.db import models
from django.db.models.functions import Now


class Repository(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid6.uuid7, editable=False)
    repository_name = models.CharField(max_length=255)
    provider_type = models.CharField(max_length=50)
    root_link = models.TextField()
    status = models.CharField(max_length=50, default='ACTIVE')
    sync_enabled = models.BooleanField(default=True)
    last_sync_cursor = models.TextField(null=True, blank=True)
    last_sync_time = models.DateTimeField(null=True, blank=True)
    last_successful_sync = models.DateTimeField(null=True, blank=True)
    last_failed_sync = models.DateTimeField(null=True, blank=True)
    last_error_message = models.TextField(null=True, blank=True)
    total_resources = models.BigIntegerField(default=0)
    org_id = models.BigIntegerField()
    org_name = models.CharField(max_length=255)
    created_by = models.ForeignKey('Profile', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_repositories')
    updated_by = models.ForeignKey('Profile', on_delete=models.SET_NULL, null=True, blank=True, related_name='updated_repositories')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'repositories'
        constraints = [
            models.UniqueConstraint(
                fields=['org_id', 'root_link'],
                name='repositories_org_id_root_link_uniq',
            ),
        ]


class RepositorySync(models.Model):
    """Execution details and file counts for a repository sync."""

    id = models.UUIDField(primary_key=True, default=uuid6.uuid7, editable=False)
    repository = models.ForeignKey(
        Repository, on_delete=models.CASCADE, related_name='syncs',
    )
    sync_type = models.CharField(max_length=20)
    status = models.CharField(max_length=20)
    total_files_scanned = models.IntegerField(default=0, db_default=0)
    files_added = models.IntegerField(default=0, db_default=0)
    files_updated = models.IntegerField(default=0, db_default=0)
    files_deleted = models.IntegerField(default=0, db_default=0)
    total_failures = models.IntegerField(default=0, db_default=0)
    duration_ms = models.BigIntegerField(null=True, blank=True)
    error_code = models.CharField(max_length=50, null=True, blank=True)
    error_message = models.TextField(null=True, blank=True)
    start_time = models.DateTimeField(null=True, blank=True)
    end_time = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_default=Now())

    class Meta:
        db_table = 'repository_syncs'


class RepositoryToken(models.Model):
    """Stored token ciphertext for a repository; callers must encrypt before saving."""

    repository = models.ForeignKey(
        Repository,
        on_delete=models.CASCADE,
        related_name='tokens',
    )
    encrypted_access_token = models.TextField()
    encrypted_refresh_token = models.TextField(null=True, blank=True)
    token_expiry = models.DateTimeField(null=True, blank=True)
    user_id = models.BigIntegerField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'repository_tokens'
        constraints = [
            models.UniqueConstraint(
                fields=['repository', 'user_id'],
                name='repository_tokens_repo_user_uniq',
                nulls_distinct=False,
            ),
        ]


class RepositoryDeleteLog(models.Model):
    # Preserve audit identifiers even after the repository or user is deleted.
    root_link = models.TextField()
    user_id = models.BigIntegerField()
    deleted_at = models.DateTimeField(auto_now_add=True)
    deleted_media_count = models.PositiveIntegerField()

    class Meta:
        db_table = 'repository_delete_log'
