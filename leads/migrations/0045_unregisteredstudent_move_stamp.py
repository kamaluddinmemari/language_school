from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("leads", "0044_followup_categories")]
    operations = [
        migrations.AddField(model_name="unregisteredstudent", name="move_direction", field=models.CharField(blank=True, choices=[("", "—"), ("up", "از منتظر ثبت‌نام به پیگیری"), ("down", "از پیگیری به منتظر ثبت‌نام")], default="", max_length=4)),
        migrations.AddField(model_name="unregisteredstudent", name="moved_at", field=models.DateTimeField(blank=True, help_text="تاریخ و ساعت آخرین جابه‌جایی بین دو لیست", null=True)),
    ]
