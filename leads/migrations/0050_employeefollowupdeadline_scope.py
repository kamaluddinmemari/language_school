from django.db import migrations, models

def mark_existing_rules_recurring(apps, schema_editor):
    Rule = apps.get_model('leads', 'EmployeeFollowupDeadlineRule')
    Rule.objects.all().update(is_recurring=True)


class Migration(migrations.Migration):
    dependencies = [('leads', '0049_employeefollowupdeadline_session')]

    operations = [
        migrations.AddField(
            model_name='employeefollowupdeadlinerule', name='is_recurring',
            field=models.BooleanField(default=False, help_text='این ددلاین برای همهٔ ترم‌ها و سال‌های آینده تکرار شود'),
        ),
        migrations.RunPython(mark_existing_rules_recurring, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name='employeefollowupdeadlinerule', name='unique_employee_followup_deadline_per_term_type',
        ),
        migrations.AddConstraint(
            model_name='employeefollowupdeadlinerule',
            constraint=models.UniqueConstraint(fields=['term', 'followup_type', 'is_recurring'], name='unique_employee_followup_deadline_per_scope'),
        ),
    ]
