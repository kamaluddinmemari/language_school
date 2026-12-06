import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('group_classes', '0004_groupsession_is_online_groupsession_meeting_link'),
        ('class_management', '0055_weak_students'),
    ]

    operations = [
        migrations.AddField(model_name='weakstudent', name='extra_kind', field=models.CharField(blank=True, default='', max_length=10)),
        migrations.AddField(model_name='weakstudent', name='extra_online', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='weakstudent', name='extra_sessions', field=models.PositiveSmallIntegerField(default=0)),
        migrations.AddField(model_name='weakstudent', name='extra_price', field=models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField(model_name='weakstudent', name='extra_group_session', field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='group_classes.groupsession')),
    ]
