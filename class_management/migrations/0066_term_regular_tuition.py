from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('class_management', '0065_term_pre_registration_tuition')]
    operations = [migrations.AddField(model_name='term', name='regular_tuition', field=models.PositiveIntegerField(default=0, help_text='شهریهٔ هر نفر خارج از بازهٔ پیش‌ثبت‌نام (تومان)'))]
