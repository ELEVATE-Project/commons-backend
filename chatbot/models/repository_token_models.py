from django.db import models

from .repository_models import Repository


class RepositoryToken(models.Model):
    """Stored refresh-token ciphertext; access tokens are never persisted."""

    id = models.BigAutoField(primary_key=True)
    repository = models.ForeignKey(
        Repository,
        on_delete=models.CASCADE,
        related_name='tokens',
    )
    encrypted_refresh_token = models.TextField(null=True, blank=True)
    user_id = models.BigIntegerField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'repository_tokens'
