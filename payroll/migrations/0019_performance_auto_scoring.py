from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('payroll', '0018_employee_performance')]
    operations = [
        migrations.AddField(model_name='employeeperformancesettings', name='weekly_off_days', field=models.CharField(default='4', help_text='روزهای تعطیل هفتگی به‌صورت شمارهٔ پایتون (دوشنبه=۰ ... جمعه=۴ ... یکشنبه=۶)، جداشده با ویرگول؛ پیش‌فرض فقط جمعه', max_length=20)),
        migrations.AddField(model_name='employeeperformancesettings', name='late_after_time', field=models.TimeField(blank=True, null=True, help_text='ساعت مجاز ورود؛ خالی = سنجش تأخیر غیرفعال')),
        migrations.AddField(model_name='employeeperformancesettings', name='late_grace_minutes', field=models.PositiveSmallIntegerField(default=10, help_text='مهلت ارفاقی تأخیر (دقیقه)')),
        migrations.AddField(model_name='employeeperformancerecord', name='source', field=models.CharField(choices=[('auto', 'خودکار'), ('manual', 'دستی (قدیمی)')], default='manual', max_length=10)),
        migrations.AddField(model_name='employeeperformancerecord', name='breakdown', field=models.JSONField(blank=True, default=dict, help_text='جزئیات مستند هر معیار: فرمول، اعداد مبنا، توصیه‌ها')),
        migrations.AddField(model_name='employeeperformancerecord', name='weights_snapshot', field=models.JSONField(blank=True, default=dict, help_text='وزن‌ها و آستانهٔ لحظهٔ محاسبه؛ تغییر بعدی تنظیمات، سابقه را عوض نمی‌کند')),
        migrations.AddField(model_name='employeeperformancerecord', name='coaching', field=models.JSONField(blank=True, default=dict, help_text='راهنمای بهبود: نقاط قوت/ضعف و اقدام‌های پیشنهادی')),
        migrations.AddField(model_name='employeeperformancerecord', name='final_score', field=models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True)),
        migrations.AddField(model_name='employeeperformancerecord', name='satisfaction_entered', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='employeeperformancerecord', name='is_final', field=models.BooleanField(default=False, help_text='دورهٔ تمام‌شده و قفل‌شده؛ فقط با «محاسبهٔ مجدد» مدیر تغییر می‌کند')),
        migrations.AddField(model_name='employeeperformancerecord', name='computed_at', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='employeeperformancerecord', name='bonus_alert_sent', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='monthlypayroll', name='performance_record', field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payslips', to='payroll.employeeperformancerecord')),
    ]
