from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('leads', '0053_employeefollowup_library_type')]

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
                    ('weak-students', 'اخذ لیست دانش‌آموزان ضعیف'),
                ],
                default='unregistered',
                max_length=30,
            ),
        ),
    ]
