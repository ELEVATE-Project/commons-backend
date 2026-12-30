from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('chatbot', '0100_repository_syncs'),
    ]

    # Each file the last import of a repository processed, for the files a PARTIAL import failed on. Imports
    # before this one recorded none, so their repositories start empty.
    operations = [
        migrations.AddField(
            model_name='repository',
            name='import_files',
            field=models.JSONField(blank=True, default=list),
        ),
    ]
