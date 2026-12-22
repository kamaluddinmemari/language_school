from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('class_management', '0070_classslot_unique_active_room_numbers')]
    operations = [
        migrations.AddField(
            model_name='classslotenrollment', name='carryover_confirmed_at',
            field=models.DateTimeField(blank=True, null=True, help_text='زمان قطعی شدن ثبت‌نام دانش‌آموز منتقل‌شده؛ مبنای آمار جلسه‌ای'),
        ),
    ]
