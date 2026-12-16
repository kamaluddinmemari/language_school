from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('class_management', '0067_remove_tuitionsetting'),
    ]

    operations = [
        migrations.AddField(
            model_name='dropoutextractfollowup',
            name='no_answer',
            field=models.BooleanField(default=False),
        ),
    ]
