from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [('leads', '0048_employeefollowupround_completed_by')]
    operations = [
        migrations.AddField(
            model_name='employeefollowupdeadlinerule', name='deadline_session_number',
            field=models.PositiveSmallIntegerField(blank=True, help_text='شماره جلسهٔ ترم که ددلاین در آن فعال می‌شود', null=True),
        ),
        migrations.AddField(
            model_name='employeefollowupdeadlinerule', name='reference_slot',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='employee_followup_deadline_rules', to='class_management.classslot'),
        ),
    ]
