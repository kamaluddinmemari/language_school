from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("leads", "0045_unregisteredstudent_move_stamp")]
    operations = [
        migrations.AddField(model_name="unregisteredstudent", name="category_before_move", field=models.CharField(blank=True, default="", max_length=12)),
        migrations.AlterField(model_name="unregisteredstudent", name="followup_category", field=models.CharField(choices=[("unpaid", "فرد هنوز شهریه پرداخت نکرده است"), ("dropout", "فرد کلاً این ترم سر کلاس نبوده"), ("waiting", "بازگشت به لیست منتظر ثبت‌نام"), ("none", "بدون برچسب")], default="unpaid", max_length=12)),
        migrations.AlterField(model_name="debtor", name="followup_category", field=models.CharField(choices=[("unpaid", "فرد هنوز شهریه پرداخت نکرده است"), ("dropout", "فرد کلاً این ترم سر کلاس نبوده"), ("none", "بدون برچسب")], default="unpaid", max_length=12)),
    ]
