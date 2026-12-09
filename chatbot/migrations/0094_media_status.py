from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('chatbot', '0093_company_alias'),
    ]

    # Only Media changes: both fields are excluded from HistoricalMedia.
    operations = [
        migrations.AddField(
            model_name='media',
            name='status',
            field=models.CharField(blank=True, db_index=True, max_length=20, null=True),
        ),
        migrations.AddField(
            model_name='media',
            name='failed_reason',
            field=models.TextField(blank=True, null=True),
        ),
    ]
