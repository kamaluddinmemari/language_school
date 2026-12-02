import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('leads', '0046_followup_labels_travel'),
        ('class_management', '0039_classsurvey_followups'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name='EmployeeFollowupRound',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('followup_type', models.CharField(choices=[('unregistered', 'پیگیری افراد ثبت‌نام‌نشده'), ('debtors', 'پیگیری بدهکاران'), ('waiting-list', 'پیگیری لیست انتظار'), ('consecutive-dropouts', 'پیگیری ریزشی‌های دو ترم متوالی'), ('class-survey', 'پیگیری نظرسنجی کلاس‌ها'), ('graduate-information', 'ارسال و دریافت اطلاعات فارغ‌التحصیلان')], max_length=30)),
                ('employee', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('completed_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('closed_at', models.DateTimeField(blank=True, null=True)),
                ('closed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('term', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='employee_followup_rounds', to='class_management.term')),
            ],
            options={'ordering': ['-completed_at']},
        ),
    ]
