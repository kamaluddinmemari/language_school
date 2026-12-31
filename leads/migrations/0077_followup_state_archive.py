from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


def _fk(to, **kwargs):
    return models.ForeignKey(to=to, related_name='+', **kwargs)


def backup_old_tables(apps, schema_editor):
    """جدول‌های نسخهٔ قدیمی را (با حفظ داده در جدول backup) کنار می‌گذارد."""
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        tables = set(connection.introspection.table_names(cursor))
        for name in ('archive', 'cardstate', 'state', 'employeepause'):
            table = f'leads_employeefollowup{name}'
            if table not in tables:
                continue
            backup, number = f'{table}_backup', 1
            while backup in tables:
                number += 1
                backup = f'{table}_backup{number}'
            cursor.execute(f'CREATE TABLE {backup} AS SELECT * FROM {table}')
            cursor.execute(f'DROP TABLE {table}')
            tables.add(backup)


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('class_management', '__first__'),
        ('leads', '0076_unregisteredfollowupstatusfilter'),
    ]

    operations = [
        migrations.RunPython(backup_old_tables, migrations.RunPython.noop),
        migrations.CreateModel(name='EmployeeFollowupState', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('followup_type', models.CharField(max_length=30)),
            ('finished', models.BooleanField(default=False)),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('term', _fk('class_management.term', on_delete=django.db.models.deletion.CASCADE)),
            ('employee', _fk(settings.AUTH_USER_MODEL, blank=True, null=True, help_text='خالی = کارت کلی', on_delete=django.db.models.deletion.CASCADE)),
            ('updated_by', _fk(settings.AUTH_USER_MODEL, blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL)),
        ]),
        migrations.CreateModel(name='EmployeeFollowupEmployeePause', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('followup_type', models.CharField(max_length=30)),
            ('paused_at', models.DateTimeField(default=django.utils.timezone.now)),
            ('term', _fk('class_management.term', on_delete=django.db.models.deletion.CASCADE)),
            ('employee', _fk(settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.CASCADE)),
        ]),
        migrations.CreateModel(name='EmployeeFollowupArchive', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('followup_type', models.CharField(max_length=30)),
            ('total', models.PositiveIntegerField(default=0)),
            ('completed', models.PositiveIntegerField(default=0)),
            ('completed_at_text', models.CharField(blank=True, default='', max_length=40)),
            ('archived_at', models.DateTimeField(default=django.utils.timezone.now)),
            ('term', _fk('class_management.term', on_delete=django.db.models.deletion.CASCADE)),
            ('employee', _fk(settings.AUTH_USER_MODEL, blank=True, null=True, on_delete=django.db.models.deletion.CASCADE)),
            ('archived_by', _fk(settings.AUTH_USER_MODEL, blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL)),
        ], options={'ordering': ['-archived_at']}),
    ]
