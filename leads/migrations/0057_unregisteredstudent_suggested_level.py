from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('leads', '0056_employeefollowuppause'),
    ]

    operations = [
        migrations.AddField(
            model_name='unregisteredstudent',
            name='suggested_level',
            field=models.CharField(blank=True, default='', help_text='سطح پیشنهادیِ دستی برای ثبت‌نام این فرد؛ اگر پر باشد پیشنهاد کلاس بر اساس آن انجام می‌شود', max_length=50),
        ),
    ]
