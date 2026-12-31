from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('leads', '0072_raise_dropout_rows')]

    operations = [
        migrations.AddField(
            model_name='unregisteredstudent',
            name='refund_label',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
    ]
