import uuid6

from django.db import models
from django.db.models.functions import Now

from .repository_models import Repository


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
