from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='StaffContract',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('employee', 'کارمند (اداری)'), ('teacher', 'استاد (مدرس)')], max_length=10)),
                ('number', models.CharField(max_length=40)),
                ('contract_date_jalali', models.CharField(blank=True, default='', max_length=10)),
                ('start_date_jalali', models.CharField(blank=True, default='', max_length=10)),
                ('end_date_jalali', models.CharField(blank=True, default='', max_length=10)),
                ('start_date', models.DateField(blank=True, null=True)),
                ('end_date', models.DateField(blank=True, db_index=True, null=True)),
                ('alert_days', models.PositiveSmallIntegerField(default=30, help_text='چند روز مانده به پایان قرارداد هشدار داده شود')),
                ('person_name', models.CharField(blank=True, default='', max_length=200)),
                ('national_code', models.CharField(blank=True, default='', max_length=20)),
                ('data', models.JSONField(blank=True, default=dict, help_text='همهٔ مشخصات فرم و بندهای همین قرارداد')),
                ('signed', models.BooleanField(default=False, help_text='نسخهٔ امضاشده دریافت شده است')),
                ('signed_at', models.DateTimeField(blank=True, null=True)),
                ('image', models.ImageField(blank=True, null=True, upload_to='staff_contracts/images/%Y/%m/')),
                ('pdf', models.FileField(blank=True, null=True, upload_to='staff_contracts/pdf/%Y/%m/')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={'ordering': ['-created_at', '-id']},
        ),
        migrations.CreateModel(
            name='ContractTemplate',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('employee', 'کارمند (اداری)'), ('teacher', 'استاد (مدرس)')], max_length=10, unique=True)),
                ('clauses', models.JSONField(blank=True, null=True)),
                ('settings', models.JSONField(blank=True, default=dict)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.AddConstraint(
            model_name='staffcontract',
            constraint=models.UniqueConstraint(fields=('kind', 'number'), name='uniq_staff_contract_kind_number'),
        ),
    ]
