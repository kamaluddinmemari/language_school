from django.db import migrations, models
from datetime import time


class Migration(migrations.Migration):
    dependencies = [('leads', '0051_employeefollowupdeadline_alert_settings')]

    operations = [
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='deadline_end_date', field=models.DateField(blank=True, help_text='تاریخ پایان بازهٔ ددلاین', null=True)),
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='deadline_end_time', field=models.TimeField(default=time(23, 59), help_text='ساعت پایان ددلاین')),
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='deadline_end_week', field=models.PositiveSmallIntegerField(blank=True, help_text='هفتهٔ پایان ددلاین', null=True)),
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='deadline_end_session_number', field=models.PositiveSmallIntegerField(blank=True, help_text='جلسهٔ پایان ددلاین', null=True)),
    ]
