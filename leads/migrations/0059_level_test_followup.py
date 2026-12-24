from django.db import migrations, models

TYPES = [
    ('unregistered', 'پیگیری افراد ثبت‌نام‌نشده'), ('debtors', 'پیگیری بدهکاران'), ('waiting-list', 'پیگیری لیست انتظار'),
    ('consecutive-dropouts', 'پیگیری ریزشی‌های دو ترم متوالی'), ('class-survey', 'پیگیری نظرسنجی کلاس‌ها'),
    ('graduate-information', 'ارسال و دریافت اطلاعات فارغ‌التحصیلان'), ('library', 'پیگیری کتابخانه'),
    ('weak-students', 'اخذ لیست دانش‌آموزان ضعیف'), ('missed-exam', 'پیگیری دانش‌آموزانی که امتحان نداده‌اند'),
    ('level-test-unregistered', 'پیگیری افراد تعیین سطح شده و ثبت‌نام نکرده'),
]


class Migration(migrations.Migration):
    dependencies = [('leads', '0058_unregistered_call_state')]
    operations = [
        migrations.AddField('newlead', 'lt_listed_at', models.DateTimeField(blank=True, null=True)),
        migrations.AlterField('employeefollowupdeadlinerule', 'followup_type', models.CharField(choices=TYPES, default='unregistered', max_length=30)),
        migrations.AlterField('employeefollowupround', 'followup_type', models.CharField(choices=TYPES, max_length=30)),
        migrations.AlterField('employeefollowuppause', 'followup_type', models.CharField(choices=TYPES, max_length=30)),
    ]
