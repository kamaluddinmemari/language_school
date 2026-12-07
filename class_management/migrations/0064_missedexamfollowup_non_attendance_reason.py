from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('class_management', '0063_weakstudentparentcall_no_answer')]

    operations = [
        migrations.AddField(
            model_name='missedexamfollowup',
            name='non_attendance_reason',
            field=models.TextField(blank=True, default=''),
        ),
    ]
