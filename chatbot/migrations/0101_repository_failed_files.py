from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('chatbot', '0100_repository_syncs'),
    ]

    # The files the last import of a repository failed on, listed from the repository listing, and the
    # original names and sizes of the files it saved. Imports before this one recorded neither, so their
    # repositories start empty.
    operations = [
        migrations.AddField(
            model_name='repository',
            name='failed_files',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='repository',
            name='imported_files',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
