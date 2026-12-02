"""پیام ستاره‌دار خودکار «کارهایی که باید انجام دهم» برای ارجاع‌های «پیگیری موارد توسط کارمندان».

برای هر عنوان پیگیری در یک ترم، تا وقتی دست‌کم یک ارجاع به کارمند وجود دارد، یک دستور کاریِ مشترک
(بدون ارجاع به فرد خاص) ساخته می‌شود؛ ددلاین آن از تنظیم موعد همان عنوان خوانده می‌شود و اگر ددلاین
تعریف نشده باشد بدون ددلاین است. با حذف همهٔ ارجاع‌ها، همان دستور خودکار پاک می‌شود.
دستورهای دستیِ مدیر هیچ‌وقت لمس نمی‌شوند (فقط کلیدهایی که با «followup:» شروع می‌شوند).
"""
import threading
import time
from datetime import timedelta

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from accounts.models import User
from .models import DailyTask, DailyTaskReply

PREFIX = 'followup:'
NOTICE_KEY = 'notice:followup'
THROTTLE_SECONDS = 15
_lock = threading.Lock()
_last_run = 0.0


def is_generated(task):
    return str(getattr(task, 'source_key', '') or '').startswith(PREFIX)


def _counts(queryset):
    rows = queryset.filter(assigned_to__isnull=False).order_by().values('assigned_to_id').annotate(n=Count('id'))
    return {row['assigned_to_id']: row['n'] for row in rows}


def _terms():
    """ترم جاری (جدیدترین) و ترم‌هایی که برایشان ددلاین فعال و هنوز مهم است."""
    from class_management.models import Term
    from leads.models import EmployeeFollowupDeadlineRule
    terms = {}
    latest = Term.objects.order_by('-start_date', '-id').first()
    if latest:
        terms[latest.pk] = latest
    horizon = timezone.now() - timedelta(days=30)
    for rule in EmployeeFollowupDeadlineRule.objects.filter(enabled=True).select_related('term'):
        due = rule.resolved_deadline_at()
        if due is None or due >= horizon:
            terms[rule.term_id] = rule.term
    return list(terms.values())


def _desired():
    from class_management.models import ClassSurveyResponse, DropoutExtractFollowUp
    from leads.models import Debtor, EmployeeFollowupDeadlineRule, NewLead, UnregisteredStudent
    kinds = EmployeeFollowupDeadlineRule.FollowupType
    labels = dict(kinds.choices)
    terms = _terms()
    rules = {(rule.term_id, rule.followup_type): rule for rule in
             EmployeeFollowupDeadlineRule.objects.filter(term__in=[t.pk for t in terms]).prefetch_related('assigned_employees')}
    groups = []  # (نوع، ترم یا None، {کارمند: تعداد})
    groups.append((kinds.WAITING_LIST, None, _counts(NewLead.objects.exclude(status=NewLead.Status.CANCELLED))))
    for term in terms:
        groups += [
            (kinds.UNREGISTERED, term, _counts(UnregisteredStudent.objects.filter(term_id=term.pk).exclude(status=UnregisteredStudent.Status.REGISTERED))),
            (kinds.DEBTORS, term, _counts(Debtor.objects.filter(term_id=term.pk).exclude(status=Debtor.Status.SETTLED))),
            (kinds.CONSECUTIVE_DROPOUTS, term, _counts(DropoutExtractFollowUp.objects.filter(term_id=term.pk).exclude(not_coming=True))),
            (kinds.CLASS_SURVEY, term, _counts(ClassSurveyResponse.objects.filter(survey_list__term_id=term.pk))),
        ]
        rule = rules.get((term.pk, kinds.GRADUATE_INFORMATION))
        groups.append((kinds.GRADUATE_INFORMATION, term, {user.pk: 0 for user in rule.assigned_employees.all()} if rule else {}))
    names = {user.pk: (user.get_full_name().strip() or user.username)
             for user in User.objects.filter(pk__in={uid for _k, _t, c in groups for uid in c})}
    desired = {}
    for kind, term, counts in groups:
        kind = getattr(kind, 'value', kind)
        counts = {uid: n for uid, n in counts.items() if uid in names}
        if not counts:
            continue
        rule = rules.get((term.pk, kind)) if term else None
        due = rule.resolved_deadline_at() if rule else None
        parts = [f'{names[uid]} ({n} مورد)' if n else names[uid] for uid, n in sorted(counts.items(), key=lambda item: names[item[0]])]
        title = f'پیگیری: {labels[kind]}' + (f' — {term.title}' if term else '')
        body = ('ارجاع‌شده به: ' if kind != kinds.GRADUATE_INFORMATION.value else 'مسئولان: ') + '، '.join(parts) + '.'
        if due:
            body += ' ددلاین مطابق تنظیم بخش «پیگیری موارد توسط کارمندان» است.'
        local_due = timezone.localtime(due) if due else None
        desired[f'{PREFIX}{kind}:{term.pk if term else 0}'] = {
            'title': title[:180], 'body': body,
            'end_date': local_due.date() if local_due else None, 'end_time': local_due.time().replace(microsecond=0) if local_due else None,
        }
    return desired


def delete_generated_task(task):
    for reply in DailyTaskReply.objects.filter(task=task).exclude(attachment=''):
        try:
            reply.attachment.delete(save=False)
        except Exception:  # نبودن فایل روی دیسک مانع حذف نیست
            pass
    task.delete()


def delete_followup_notices(label, employee_ids=None):
    """حذف پیام‌های اطلاع‌رسانیِ ارجاع‌شده برای نوع پیگیری مشخص، بدون لمس کارهای دستی."""
    from .models import DailyTask
    qs = DailyTask.objects.filter(source_key=NOTICE_KEY, title=f'ارجاع جدید: {label}'[:180])
    if employee_ids is not None:
        ids = {int(value) for value in employee_ids if value}
        if not ids:
            return 0
        qs = qs.filter(assigned_to__id__in=ids).distinct()
    tasks = list(qs)
    for task in tasks:
        delete_generated_task(task)
    return len(tasks)


def sync_followup_tasks(force=False):
    """دستورهای خودکار را با ارجاع‌های فعلی هماهنگ می‌کند. خطا در محاسبه هیچ دستوری را پاک نمی‌کند."""
    global _last_run
    if not force and time.monotonic() - _last_run < THROTTLE_SECONDS:
        return
    with _lock:
        if not force and time.monotonic() - _last_run < THROTTLE_SECONDS:
            return
        desired = _desired()  # اگر اینجا خطا بدهد، چیزی تغییر نمی‌کند
        _last_run = time.monotonic()
        with transaction.atomic():
            existing = {}
            for task in DailyTask.objects.filter(source_key__startswith=PREFIX).order_by('id'):
                if task.source_key in existing:
                    delete_generated_task(task)  # نسخهٔ تکراری
                else:
                    existing[task.source_key] = task
            for key, spec in desired.items():
                task = existing.pop(key, None)
                if task is None:
                    DailyTask.objects.create(
                        title=spec['title'], body=spec['body'], link_label='اینجا', link_url='/employee-followups',
                        start_date=timezone.localdate(), end_date=spec['end_date'], end_time=spec['end_time'],
                        show_body_with_title=True, is_active=True, is_starred=True, source_key=key,
                    )
                    continue
                changed = [field for field in ('title', 'body', 'end_date', 'end_time') if getattr(task, field) != spec[field]]
                if changed:
                    for field in changed:
                        setattr(task, field, spec[field])
                    task.save(update_fields=changed + ['updated_at'])
            for task in existing.values():
                delete_generated_task(task)
