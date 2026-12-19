from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('class_management', '0069_classslot_merged_into'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='classslot',
            name='unique_class_number_per_day_time_term_mode',
        ),
        migrations.AddConstraint(
            model_name='classslot',
            constraint=models.UniqueConstraint(
                fields=('number', 'day_type', 'time_slot', 'term', 'is_online'),
                name='unique_class_number_per_day_time_term_mode',
                condition=models.Q(merged_into__isnull=True),
                violation_error_message='این شماره کلاس دقیقاً در همین روز، ساعت، ترم و حالت (آنلاین/حضوری) از قبل وجود دارد',
            ),
        ),
    ]
