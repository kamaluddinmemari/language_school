from django.db import migrations, models


def classify_existing_rows(apps, schema_editor):
    UnregisteredStudent = apps.get_model("leads", "UnregisteredStudent")
    for row in UnregisteredStudent.objects.all().iterator():
        dropout = bool(row.is_dropout or row.attendance_transfer == "never_came" or "منتقل‌شده از فهرست منتظر ثبت‌نام" in (row.row_description or ""))
        UnregisteredStudent.objects.filter(pk=row.pk).update(followup_category="dropout" if dropout else "unpaid")


class Migration(migrations.Migration):
    dependencies = [("leads", "0043_followup_respondent")]
    operations = [
        migrations.AddField(model_name="unregisteredstudent", name="followup_category", field=models.CharField(choices=[("unpaid", "فرد هنوز شهریه پرداخت نکرده است"), ("dropout", "فرد کلاً این ترم سر کلاس نبوده"), ("waiting", "بازگشت به لیست منتظر ثبت‌نام")], default="unpaid", max_length=12)),
        migrations.AddField(model_name="debtor", name="followup_category", field=models.CharField(choices=[("unpaid", "فرد هنوز شهریه پرداخت نکرده است"), ("dropout", "فرد کلاً این ترم سر کلاس نبوده")], default="unpaid", max_length=12)),
        migrations.RunPython(classify_existing_rows, migrations.RunPython.noop),
    ]
