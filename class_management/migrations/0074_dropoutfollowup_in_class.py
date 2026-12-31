from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('class_management', '0073_dropoutfollowup_answered')]

    operations = [
        migrations.AddField(model_name='dropoutextractfollowup', name='in_class', field=models.BooleanField(default=False)),
    ]
