"""ردیف‌هایی که قبلاً از ریزشی به لیست بالا آمده‌اند ولی «نمی‌آید» هستند، پایین برمی‌گردند."""
from django.db import migrations
from django.db.models import Q
from django.utils import timezone


def seed_log(apps):
    """هر ردیفی که همین حالا «پاسخگو نبود» است، یک نوبت (با همان زمان) در تاریخچه می‌گیرد."""
    Log = apps.get_model('leads', 'FollowupNoAnswerLog')
    words = ('جواب نداد', 'پاسخگو نبود', 'جوابگو نبود')

    def add(kind, pk, at):
        entry = Log.objects.create(kind=kind, row_id=pk)
        Log.objects.filter(pk=entry.pk).update(created_at=at or timezone.now())

    for r in apps.get_model('leads', 'UnregisteredStudent').objects.filter(no_answer=True).iterator():
        last = r.followups.order_by('-followed_up_at').first()
        add('unregistered', r.pk, last.followed_up_at if last else r.updated_at)
    for r in apps.get_model('leads', 'NewLead').objects.filter(no_response=True).iterator():
        last = r.followups.order_by('-followed_up_at').first()
        add('level-test-unregistered' if r.lt_listed_at else 'waiting-list', r.pk, last.followed_up_at if last else None)
    for r in apps.get_model('leads', 'Debtor').objects.exclude(status='settled').iterator():
        last = r.followups.order_by('-followed_up_at').first()
        if last and any(w in (last.note or '') for w in words):
            add('debtors', r.pk, last.followed_up_at)
    for r in apps.get_model('class_management', 'DropoutExtractFollowUp').objects.filter(no_answer=True).iterator():
        add('consecutive-dropouts', r.pk, r.contacted_at)
    for r in apps.get_model('class_management', 'MissedExamFollowup').objects.filter(no_answer=True, completed=False).iterator():
        add('missed-exam', r.pk, getattr(r, 'updated_at', None))
    for r in apps.get_model('class_management', 'ClassSurveyResponse').objects.filter(call_status='no_answer', completed=False).iterator():
        add('class-survey', r.pk, r.contacted_at)
    for r in apps.get_model('class_management', 'WeakStudent').objects.all().iterator():
        calls = list(r.calls.order_by('called_at'))
        if calls and all(c.no_answer for c in calls):
            add('weak-students', r.pk, calls[-1].called_at)


def forwards(apps, schema_editor):
    seed_log(apps)
    Student = apps.get_model('leads', 'UnregisteredStudent')
    rows = Student.objects.filter(
        Q(not_coming=True),
        Q(last_change_text__contains='از لیست ریزشی دو ترم متوالی') | Q(followups__note__contains='همگام‌سازی از لیست ریزشی'),
    ).exclude(status='registered').exclude(followup_category='waiting').distinct()
    for row in list(rows):
        Student.objects.filter(pk=row.pk).update(
            category_before_move=row.followup_category, followup_category='waiting',
            move_direction='down', moved_at=timezone.now())


class Migration(migrations.Migration):

    dependencies = [('leads', '0070_in_class_noanswerlog'), ('class_management', '0074_dropoutfollowup_in_class')]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
