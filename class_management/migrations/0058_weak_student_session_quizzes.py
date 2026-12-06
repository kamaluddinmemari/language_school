from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('class_management', '0057_weak_delivery'),
    ]

    operations = [
        migrations.AddField(
            model_name='weakstudentsession',
            name='quiz1_done',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='weakstudentsession',
            name='quiz1_score',
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='weakstudentsession',
            name='quiz2_done',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='weakstudentsession',
            name='quiz2_score',
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
