from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('chatbot', '0094_repository_files')]

    operations = [
        migrations.CreateModel(
            name='RepositoryDeleteLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('repository_id', models.UUIDField(db_index=True)),
                ('root_link', models.TextField()),
                ('user_id', models.BigIntegerField()),
                ('deleted_at', models.DateTimeField(auto_now_add=True)),
                ('deleted_media_count', models.PositiveIntegerField()),
            ],
            options={'db_table': 'repository_delete_log'},
        ),
    ]
