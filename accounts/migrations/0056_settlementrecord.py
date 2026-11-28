from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0055_user_teacher_banking'),
    ]

    operations = [
        migrations.CreateModel(
            name='SettlementRecord',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('employee', 'کارمند (اداری)'), ('teacher', 'استاد (مدرس)')], max_length=10)),
                ('number', models.CharField(max_length=40, unique=True)),
                ('settle_date_jalali', models.CharField(max_length=10)),
                ('person_name', models.CharField(max_length=200)),
                ('father_name', models.CharField(blank=True, default='', max_length=150)),
                ('national_code', models.CharField(blank=True, default='', max_length=20)),
                ('contract_id_ref', models.PositiveIntegerField(blank=True, db_index=True, null=True)),
                ('contract_number', models.CharField(blank=True, default='', max_length=40)),
                ('data', models.JSONField(blank=True, default=dict)),
                ('signed_file', models.FileField(blank=True, null=True, upload_to='settlements/%Y/%m/')),
                ('signed_uploaded_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={'ordering': ['-created_at', '-id']},
        ),
    ]
