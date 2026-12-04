from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('leads', '0052_employeefollowupdeadline_range')]

    operations = [
        migrations.AlterField(
            model_name='employeefollowupdeadlinerule',
            name='followup_type',
            field=models.CharField(
                choices=[
                    ('unregistered', 'پیگیری افراد ثبت‌نام‌نشده'),
                    ('debtors', 'پیگیری بدهکاران'),
                    ('waiting-list', 'پیگیری لیست انتظار'),
                    ('consecutive-dropouts', 'پیگیری ریزشی‌های دو ترم متوالی'),
                    ('class-survey', 'پیگیری نظرسنجی کلاس‌ها'),
                    ('graduate-information', 'ارسال و دریافت اطلاعات فارغ‌التحصیلان'),
                    ('library', 'پیگیری کتابخانه'),
                ],
                default='unregistered',
                max_length=30,
            ),
        ),
    ]
