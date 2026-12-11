from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0058_user_is_teaching_active'),
    ]

    operations = [
        migrations.AlterField(
            model_name='formarchive',
            name='document_type',
            field=models.CharField(
                choices=[
                    ('disciplinary', 'تعهد انضباطی'),
                    ('refund', 'استرداد'),
                    ('certificate', 'گواهی اشتغال به تحصیل'),
                    ('employee_certificate', 'گواهی اشتغال به کار کارکنان'),
                    ('late', 'فرم تأخیر'),
                    ('early_leave', 'فرم تعجیل'),
                ],
                max_length=20,
            ),
        ),
    ]
