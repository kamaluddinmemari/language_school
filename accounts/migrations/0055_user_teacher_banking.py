from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0054_user_teacher_education'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='sheba_number',
            field=models.CharField(blank=True, default='', help_text='شماره شبا؛ با یا بدون پیشوند IR', max_length=26),
        ),
        migrations.AddField(
            model_name='user',
            name='bank_name',
            field=models.CharField(blank=True, default='سرمایه', help_text='نام بانک استاد', max_length=80),
        ),
    ]
