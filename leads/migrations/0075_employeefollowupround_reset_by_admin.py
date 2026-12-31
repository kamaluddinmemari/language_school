from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('leads', '0074_backfill_noanswer_log')]

    operations = [
        migrations.AddField(
            model_name='employeefollowupround',
            name='reset_by_admin',
            field=models.BooleanField(default=False, help_text='مدیر ارجاع‌ها را برداشته؛ تابلوی اتمام کار این دور دیگر نمایش داده نمی‌شود'),
        ),
    ]
