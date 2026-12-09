from django.db import migrations


def mark_existing_media_completed(apps, schema_editor):
    # One UPDATE, never save(): Media.save() re-indexes every file it saves.
    Media = apps.get_model('chatbot', 'Media')
    Media.objects.using(schema_editor.connection.alias).filter(status__isnull=True).update(
        status='COMPLETED'
    )


class Migration(migrations.Migration):
    dependencies = [
        ('chatbot', '0094_media_status'),
    ]

    # Files saved before indexing status existed are treated as indexed, including any that
    # never reached the vector DB. Reversing keeps the values; reversing 0094 drops the column.
    operations = [
        migrations.RunPython(mark_existing_media_completed, migrations.RunPython.noop),
    ]
