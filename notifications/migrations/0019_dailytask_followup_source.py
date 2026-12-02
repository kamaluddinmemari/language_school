from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('notifications', '0018_dailytask_deadline_delay')]
    operations = [
        migrations.AddField(
            model_name='dailytask',
            name='source_key',
            field=models.CharField(blank=True, db_index=True, default='', max_length=80, help_text='کلید دستورهای خودکارِ پیگیری کارمندان؛ برای دستور دستی خالی است'),
        ),
        migrations.AddField(
            model_name='dailytask',
            name='is_starred',
            field=models.BooleanField(default=False, help_text='ستارهٔ همیشگیِ دستور خودکار برای همه'),
        ),
    ]
