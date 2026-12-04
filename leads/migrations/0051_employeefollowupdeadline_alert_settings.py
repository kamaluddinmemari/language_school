from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('leads', '0050_employeefollowupdeadline_scope')]

    operations = [
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='alert_enabled', field=models.BooleanField(default=True, help_text='پیش از ددلاین برای آماده‌سازی پیگیری پیام تولید شود')),
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='alert_days_before', field=models.PositiveSmallIntegerField(default=2, help_text='چند روز پیش از ددلاین پیام هشدار ساخته شود')),
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='alert_title', field=models.CharField(blank=True, default='', help_text='عنوان سفارشی پیام هشدار؛ خالی = عنوان پیش‌فرض', max_length=180)),
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='alert_body', field=models.TextField(blank=True, default='', help_text='متن سفارشی پیام هشدار؛ خالی = متن پیش‌فرض')),
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='alert_is_starred', field=models.BooleanField(default=True, help_text='پیام راهنما ستاره‌دار باشد')),
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='alert_is_information', field=models.BooleanField(default=True, help_text='پیام اطلاع‌رسانی و بدون تیک انجام باشد')),
        migrations.AddField(model_name='employeefollowupdeadlinerule', name='alert_show_body_with_title', field=models.BooleanField(default=True, help_text='متن پیام کنار عنوان نمایش داده شود')),
    ]
