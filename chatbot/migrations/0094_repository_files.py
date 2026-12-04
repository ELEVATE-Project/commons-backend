from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('chatbot', '0093_company_alias')]
    operations = [
        migrations.AddField(
            model_name='repository', name='files_tracked',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='media', name='repository',
            field=models.ForeignKey(
                to='chatbot.repository', null=True, blank=True,
                related_name='files', on_delete=django.db.models.deletion.CASCADE,
            ),
        ),
    ]
