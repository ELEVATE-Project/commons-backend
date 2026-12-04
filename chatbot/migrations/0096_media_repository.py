import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('chatbot', '0095_backfill_media_status'),
    ]

    # Only Media changes: the field is excluded from HistoricalMedia. Existing files stay unlinked.
    operations = [
        migrations.AddField(
            model_name='media',
            name='repository',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='media_files',
                to='chatbot.repository',
            ),
        ),
    ]
