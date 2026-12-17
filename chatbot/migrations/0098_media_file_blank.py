import chatbot.models.media_models
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('chatbot', '0097_backfill_media_status'),
    ]

    # A file imported from Google Drive is not saved to storage, so its file is empty. blank only affects forms
    # (admin no longer requires a file); the columns are unchanged.
    operations = [
        migrations.AlterField(
            model_name='media',
            name='file',
            field=models.FileField(
                blank=True, max_length=1000, upload_to=chatbot.models.media_models.Media.get_file_upload_path
            ),
        ),
        migrations.AlterField(
            model_name='historicalmedia',
            name='file',
            field=models.TextField(blank=True, max_length=1000),
        ),
    ]
