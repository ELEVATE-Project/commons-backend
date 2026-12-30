from rest_framework import serializers
from chatbot.models.repository_models import Repository
from chatbot.models.repository_sync_models import RepositorySync


class RepositorySerializer(serializers.ModelSerializer):
    sync_status = serializers.SerializerMethodField()
    latest_sync = serializers.SerializerMethodField()

    def get_sync_status(self, obj):
        run = self._latest_sync(obj)
        return run.status if run else None

    def get_latest_sync(self, obj):
        run = self._latest_sync(obj)
        return RepositorySyncSerializer(run).data if run else None

    def _latest_sync(self, obj):
        if not hasattr(self, '_sync_cache'):
            self._sync_cache = {}
        if obj.pk not in self._sync_cache:
            self._sync_cache[obj.pk] = obj.syncs.order_by('-created_at').first()
        return self._sync_cache[obj.pk]

    class Meta:
        model = Repository
        # Kept for the failed files of one repository, which /api/repositories/<id>/failed-files/ lists:
        # they can be many, and their reasons are for developers
        exclude = ('failed_files', 'imported_files')


class RepositorySyncSerializer(serializers.ModelSerializer):
    class Meta:
        model = RepositorySync
        fields = '__all__'
