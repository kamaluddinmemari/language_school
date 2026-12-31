"""موارد قبلیِ ریزشی («پاسخگو نبود»، «سر کلاس»، «احتمالاً می‌آید») از لیست پایین به لیست بالا می‌آیند."""
from django.db import migrations


def forwards(apps, schema_editor):
    from leads.followup_sync import raise_previous
    raise_previous()


class Migration(migrations.Migration):

    dependencies = [('leads', '0071_return_dropout_rows_below')]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
