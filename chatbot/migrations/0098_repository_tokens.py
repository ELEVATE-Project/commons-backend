from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('chatbot', '0097_backfill_media_status'),
    ]

    operations = [
        migrations.CreateModel(
            name='RepositoryToken',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('repository', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='tokens',
                    to='chatbot.repository',
                )),
                ('encrypted_access_token', models.TextField()),
                ('encrypted_refresh_token', models.TextField(blank=True, null=True)),
                ('token_expiry', models.DateTimeField(blank=True, null=True)),
                ('user_id', models.BigIntegerField(blank=True, null=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'db_table': 'repository_tokens',
                'constraints': [
                    models.UniqueConstraint(
                        fields=('repository', 'user_id'),
                        name='repository_tokens_repo_user_uniq',
                        nulls_distinct=False,
                    ),
                ],
            },
        ),
    ]
