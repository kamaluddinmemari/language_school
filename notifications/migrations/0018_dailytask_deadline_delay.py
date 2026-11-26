from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('notifications', '0017_enable_task_body_preview_by_default')]
    operations = [
        migrations.AlterField(
            model_name='dailytask',
            name='show_body_with_title',
            field=models.BooleanField(default=False, help_text='متن پیام در کنار عنوان تسک نمایش داده شود'),
        ),
        migrations.AddField(
            model_name='dailytaskcompletion',
            name='delay_minutes',
            field=models.PositiveIntegerField(default=0, help_text='مدت تأخیر نسبت به ددلاین (دقیقه)؛ ۰ = به‌موقع یا بدون ددلاین'),
        ),
    ]
