from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0057_userhotkeysetting_daily_task_settings'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='is_teaching_active',
            field=models.BooleanField(default=True, help_text='غیرفعال‌سازی موقت استاد برای جلوگیری از پیشنهاد در کلاسبندی ترم‌ها؛ وضعیت ورود حساب را تغییر نمی‌دهد'),
        ),
    ]
