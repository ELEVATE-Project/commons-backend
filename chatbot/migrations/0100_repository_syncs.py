import uuid6

import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('chatbot', '0099_repository_tokens'),
    ]

    operations = [
        migrations.CreateModel(
            name='RepositorySync',
            fields=[
                ('id', models.UUIDField(default=uuid6.uuid7, editable=False, primary_key=True, serialize=False)),
                ('sync_type', models.CharField(max_length=20)),
                ('status', models.CharField(max_length=20)),
                ('total_files_scanned', models.IntegerField(db_default=0, default=0)),
                ('files_added', models.IntegerField(db_default=0, default=0)),
                ('files_updated', models.IntegerField(db_default=0, default=0)),
                ('files_deleted', models.IntegerField(db_default=0, default=0)),
                ('total_failures', models.IntegerField(db_default=0, default=0)),
                ('duration_ms', models.BigIntegerField(blank=True, null=True)),
                ('error_code', models.CharField(blank=True, max_length=50, null=True)),
                ('error_message', models.TextField(blank=True, null=True)),
                ('start_time', models.DateTimeField(blank=True, null=True)),
                ('end_time', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_default=django.db.models.functions.datetime.Now())),
                ('repository', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='syncs',
                    to='chatbot.repository',
                )),
            ],
            options={
                'db_table': 'repository_syncs',
            },
        ),
    ]
