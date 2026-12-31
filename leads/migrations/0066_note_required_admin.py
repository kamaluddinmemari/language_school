from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('leads', '0065_note_required')]
    operations = [
        migrations.AddField(
            model_name='followupnoterequirement', name='required_admin',
            field=models.BooleanField(default=False),
        ),
    ]
