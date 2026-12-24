from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('class_management', '0071_enrollment_carryover_confirmed_at')]
    operations = [
        migrations.AddField('dropoutextractfollowup', 'last_change_at', models.DateTimeField(blank=True, null=True)),
        migrations.AddField('dropoutextractfollowup', 'last_change_text', models.CharField(blank=True, default='', max_length=255)),
    ]
