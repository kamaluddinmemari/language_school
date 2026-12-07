from django.db import migrations, models

TYPES = [
    ('unregistered','پیگیری افراد ثبت‌نام‌نشده'),('debtors','پیگیری بدهکاران'),
    ('waiting-list','پیگیری لیست انتظار'),('consecutive-dropouts','پیگیری ریزشی‌های دو ترم متوالی'),
    ('class-survey','پیگیری نظرسنجی کلاس‌ها'),('graduate-information','ارسال و دریافت اطلاعات فارغ‌التحصیلان'),
    ('library','پیگیری کتابخانه'),('weak-students','اخذ لیست دانش‌آموزان ضعیف'),
    ('missed-exam','پیگیری دانش‌آموزانی که امتحان نداده‌اند'),
]
class Migration(migrations.Migration):
    dependencies = [('leads','0054_employeefollowup_weak_students_type')]
    operations = [
        migrations.AlterField(model_name='employeefollowupdeadlinerule',name='followup_type',field=models.CharField(default='unregistered',max_length=30,choices=TYPES)),
        migrations.AlterField(model_name='employeefollowupround',name='followup_type',field=models.CharField(max_length=30,choices=TYPES)),
    ]
