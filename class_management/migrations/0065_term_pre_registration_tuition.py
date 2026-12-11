from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('class_management', '0064_missedexamfollowup_non_attendance_reason'),
    ]

    operations = [
        migrations.AddField(
            model_name='term',
            name='pre_registration_tuition',
            field=models.PositiveIntegerField(
                default=0,
                help_text='شهریهٔ دستی هر نفر در بازهٔ پیش‌ثبت‌نام (تومان)؛ برای گزارش درآمد پیش‌ثبت‌نام استفاده می‌شود',
            ),
        ),
    ]
