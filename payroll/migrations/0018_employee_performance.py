from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('payroll', '0017_annual_leave_quota_13_days'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name='EmployeePerformanceSettings',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('key', models.CharField(default='default', max_length=30, unique=True)),
                ('attendance_weight', models.PositiveSmallIntegerField(default=25)),
                ('leave_weight', models.PositiveSmallIntegerField(default=10)),
                ('progress_weight', models.PositiveSmallIntegerField(default=20)),
                ('dropout_weight', models.PositiveSmallIntegerField(default=15)),
                ('unregistered_debtor_weight', models.PositiveSmallIntegerField(default=15)),
                ('speed_weight', models.PositiveSmallIntegerField(default=10)),
                ('satisfaction_weight', models.PositiveSmallIntegerField(default=5)),
                ('eligibility_threshold', models.DecimalField(decimal_places=2, default=90, max_digits=5)),
                ('max_bonus_percent', models.DecimalField(decimal_places=2, default=10, max_digits=5)),
                ('include_in_payslip', models.BooleanField(default=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.CreateModel(
            name='EmployeePerformanceRecord',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('period_type', models.CharField(choices=[('daily', 'روزانه'), ('weekly', 'هفتگی'), ('monthly', 'ماهانه')], default='weekly', max_length=10)),
                ('period_start', models.DateField()), ('period_end', models.DateField()),
                ('attendance_score', models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ('leave_score', models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ('progress_score', models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ('dropout_score', models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ('unregistered_debtor_score', models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ('speed_score', models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ('satisfaction_score', models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ('notes', models.TextField(blank=True, default='')),
                ('approved_for_payslip', models.BooleanField(default=False)),
                ('bonus_percent', models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ('bonus_amount', models.PositiveIntegerField(default=0)),
                ('created_at', models.DateTimeField(auto_now_add=True)), ('updated_at', models.DateTimeField(auto_now=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='performance_records', to=settings.AUTH_USER_MODEL)),
            ],
            options={'ordering': ['-period_start', 'user_id']},
        ),
        migrations.AddConstraint(
            model_name='employeeperformancerecord',
            constraint=models.UniqueConstraint(fields=('user', 'period_type', 'period_start', 'period_end'), name='unique_employee_performance_period'),
        ),
    ]
