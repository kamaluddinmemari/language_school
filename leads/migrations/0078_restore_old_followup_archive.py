from datetime import timezone as dt_timezone

from django.db import migrations
from django.utils import timezone
from django.utils.dateparse import parse_datetime


def _when(value):
    value = parse_datetime(value) if isinstance(value, str) else value
    if value and timezone.is_naive(value):
        value = value.replace(tzinfo=dt_timezone.utc)
    return value


def restore(apps, schema_editor):
    """بایگانی‌های قدیمی را به برگه‌های بایگانی فعلی می‌آورد (بدون حذف یا تغییر داده‌های قبلی)."""
    db = schema_editor.connection.alias
    Archive = apps.get_model('leads', 'EmployeeFollowupArchive')
    Round = apps.get_model('leads', 'EmployeeFollowupRound')
    term_ids = set(apps.get_model('class_management', 'Term').objects.using(db).values_list('pk', flat=True))
    user_ids = set(apps.get_model('accounts', 'User').objects.using(db).values_list('pk', flat=True))

    def add(term_id, key, employee_id, archived_at, archived_by_id, completed_at=None):
        if term_id not in term_ids or (employee_id and employee_id not in user_ids):
            return
        rows = Archive.objects.using(db).filter(term_id=term_id, followup_type=key, employee_id=employee_id)
        if rows.exists():
            return
        text = ''
        if completed_at:
            import jdatetime
            text = jdatetime.datetime.fromgregorian(datetime=timezone.localtime(completed_at)).strftime('%Y/%m/%d %H:%M')
        Archive.objects.using(db).create(
            term_id=term_id, followup_type=key, employee_id=employee_id,
            archived_at=archived_at or timezone.now(), completed_at_text=text,
            archived_by_id=archived_by_id if archived_by_id in user_ids else None,
        )

    # ۱) بایگانی قدیمی: دورهای تمام‌شده‌ای که مدیر ارجاع‌هایشان را برداشته است
    for r in Round.objects.using(db).filter(reset_by_admin=True).order_by('-completed_at'):
        add(r.term_id, r.followup_type, r.employee_id, r.closed_at or r.completed_at, r.closed_by_id, r.completed_at)

    # ۲) جدول‌های بکاپِ نسخهٔ قدیمی کارت‌ها
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        for table in connection.introspection.table_names(cursor):
            if not table.startswith('leads_employeefollowup') or '_backup' not in table:
                continue
            columns = {c.name for c in connection.introspection.get_table_description(cursor, table)}
            if 'restored_at' in columns:
                cursor.execute(f'SELECT term_id, followup_type, employee_id, archived_at, archived_by_id FROM {table}')
            elif 'state' in columns:
                cursor.execute(f"SELECT term_id, followup_type, employee_id, updated_at, updated_by_id FROM {table} WHERE state = 'archived'")
            else:
                continue
            for term_id, key, employee_id, at, by in cursor.fetchall():
                add(term_id, key, employee_id, _when(at), by)


class Migration(migrations.Migration):
    dependencies = [('leads', '0077_followup_state_archive')]
    operations = [migrations.RunPython(restore, migrations.RunPython.noop)]
