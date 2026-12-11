from django.db import migrations

class Migration(migrations.Migration):
    dependencies = [('class_management', '0066_term_regular_tuition')]
    operations = [migrations.DeleteModel(name='TuitionSetting')]
