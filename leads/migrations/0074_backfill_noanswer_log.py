"""برای «پاسخگو نبود»های قبلی که سابقهٔ تلاش ندارند یک تلاش ثبت می‌شود تا تماس مجددشان در نمودار پیشرفت شمرده شود."""
from django.db import migrations

WORDS = ('جواب نداد', 'پاسخگو نبود', 'جوابگو نبود')


def forwards(apps, schema_editor):
    Log = apps.get_model('leads', 'FollowupNoAnswerLog')

    def add(kind, ids):
        ids = set(ids)
        ids -= set(Log.objects.filter(kind=kind).values_list('row_id', flat=True))
        Log.objects.bulk_create([Log(kind=kind, row_id=pk) for pk in sorted(ids)], batch_size=500)

    def model(app, name):
        return apps.get_model(app, name).objects

    def silent_by_note(followups, owner):
        latest = {}
        for row_id, note in followups.order_by('followed_up_at', 'id').values_list(owner, 'note'):
            latest[row_id] = note or ''
        return [row_id for row_id, note in latest.items() if any(w in note for w in WORDS)]

    add('unregistered', model('leads', 'UnregisteredStudent').filter(no_answer=True, not_coming=False).values_list('pk', flat=True))
    add('debtors', silent_by_note(model('leads', 'DebtorFollowup').all(), 'debtor_id'))
    leads = model('leads', 'NewLead').filter(no_response=True, status='pending')
    add('waiting-list', leads.filter(lt_listed_at__isnull=True).values_list('pk', flat=True))
    add('level-test-unregistered', leads.filter(lt_listed_at__isnull=False).values_list('pk', flat=True))
    add('consecutive-dropouts', model('class_management', 'DropoutExtractFollowUp').filter(no_answer=True, not_coming=False).values_list('pk', flat=True))
    add('class-survey', model('class_management', 'ClassSurveyResponse').filter(call_status='no_answer', completed=False).values_list('pk', flat=True))
    add('missed-exam', model('class_management', 'MissedExamFollowup').filter(no_answer=True).values_list('pk', flat=True))
    calls = model('class_management', 'WeakStudentParentCall')
    answered = set(calls.filter(no_answer=False).values_list('weak_id', flat=True))
    add('weak-students', set(calls.filter(no_answer=True).values_list('weak_id', flat=True)) - answered)


class Migration(migrations.Migration):

    dependencies = [('leads', '0073_unregisteredstudent_refund_label'), ('class_management', '0075_termwithdrawal')]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
