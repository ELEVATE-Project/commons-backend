from rest_framework import serializers
from chatbot.models.repository_models import Repository


class RepositorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Repository
        # Kept for the failed files of one repository, which /api/repositories/<id>/failed-files/ lists:
        # they can be many, and their reasons are for developers
        exclude = ('failed_files', 'imported_files')
