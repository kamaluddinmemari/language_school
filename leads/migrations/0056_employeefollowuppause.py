import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

TYPES = [
    ('unregistered', 'پیگیری افراد ثبت‌نام‌نشده'), ('debtors', 'پیگیری بدهکاران'),
    ('waiting-list', 'پیگیری لیست انتظار'), ('consecutive-dropouts', 'پیگیری ریزشی‌های دو ترم متوالی'),
    ('class-survey', 'پیگیری نظرسنجی کلاس‌ها'), ('graduate-information', 'ارسال و دریافت اطلاعات فارغ‌التحصیلان'),
    ('library', 'پیگیری کتابخانه'), ('weak-students', 'اخذ لیست دانش‌آموزان ضعیف'),
    ('missed-exam', 'پیگیری دانش‌آموزانی که امتحان نداده‌اند'),
]


class Migration(migrations.Migration):
    dependencies = [
        ('leads', '0055_employeefollowup_missed_exam'),
        ('class_management', '0063_weakstudentparentcall_no_answer'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name='EmployeeFollowupPause',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('followup_type', models.CharField(choices=TYPES, max_length=30)),
                ('paused_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('paused_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('term', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='employee_followup_pauses', to='class_management.term')),
            ],
        ),
        migrations.AddConstraint(
            model_name='employeefollowuppause',
            constraint=models.UniqueConstraint(fields=('term', 'followup_type'), name='unique_employee_followup_pause'),
        ),
    ]
