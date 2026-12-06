from django.db import migrations, models


DEFAULT_ANNUAL_DAILY_LEAVE_DAYS = 13
CURRENT_POLICY_YEAR = 1405


def set_current_annual_leave_quota(apps, schema_editor):
    LeaveBalance = apps.get_model('payroll', 'LeaveBalance')
    # Correct the active policy year only; preserve finalized historical balances.
    LeaveBalance.objects.filter(jalali_year=CURRENT_POLICY_YEAR).update(
        annual_days=DEFAULT_ANNUAL_DAILY_LEAVE_DAYS
    )


class Migration(migrations.Migration):
    dependencies = [
        ('payroll', '0016_multi_checkin_support'),
    ]

    operations = [
        migrations.RunPython(set_current_annual_leave_quota, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='leavebalance',
            name='annual_days',
            field=models.PositiveIntegerField(
                default=DEFAULT_ANNUAL_DAILY_LEAVE_DAYS,
                help_text='سقف مرخصی روزانه‌ی کل سال (پیش‌فرض ۱۳ روز؛ مستقل از سهمیه‌ی ماهانه‌ی مرخصی ساعتی)',
            ),
        ),
    ]
