from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0053_identitycontent'),
    ]

    operations = [
        migrations.AddField(model_name='user', name='education_level', field=models.CharField(blank=True, default='', help_text='مقطع تحصیلی (برای استاد)', max_length=60)),
        migrations.AddField(model_name='user', name='education_field', field=models.CharField(blank=True, default='', help_text='رشتهٔ تحصیلی (برای استاد)', max_length=120)),
        migrations.AddField(model_name='user', name='address', field=models.TextField(blank=True, default='', help_text='نشانی محل سکونت (برای استاد)')),
    ]
