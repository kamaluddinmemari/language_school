from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('class_management', '0068_dropoutextractfollowup_no_answer'),
    ]

    operations = [
        migrations.AddField(
            model_name='classslot',
            name='merged_into',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='merged_sources',
                to='class_management.classslot',
                help_text='کلاس ادغام‌شده در مقصد؛ برای حفظ سوابق از فهرست فعال کنار گذاشته می‌شود',
            ),
        ),
    ]
