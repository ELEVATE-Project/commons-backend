from django.db import migrations, models


MEDIA_STATUS_CHOICES = [
    ('QUEUED', 'Saved, waiting to index'),
    ('PROCESSING', 'Sending to search'),
    ('EMBEDDING', 'Indexing for search'),
    ('COMPLETED', 'Ready, searchable'),
    ('FAILED', 'Indexing failed'),
]


class Migration(migrations.Migration):
    dependencies = [
        ('chatbot', '0093_company_alias'),
    ]

    # Only Media changes: the three fields are excluded from HistoricalMedia.
    operations = [
        migrations.AddField(
            model_name='media',
            name='status',
            field=models.CharField(
                blank=True, choices=MEDIA_STATUS_CHOICES, db_index=True, max_length=20, null=True
            ),
        ),
        migrations.AddField(
            model_name='media',
            name='failed_stage',
            field=models.CharField(blank=True, choices=MEDIA_STATUS_CHOICES, max_length=20, null=True),
        ),
        migrations.AddField(
            model_name='media',
            name='failed_reason',
            field=models.TextField(blank=True, null=True),
        ),
    ]
