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
    from class_management.models import ClassSurveyResponse, DropoutExtractFollowUp, MissedExamFollowup
    from leads.dropout_progress import dropout_followup_ids
    from leads.models import Debtor, EmployeeFollowupDeadlineRule, NewLead, UnregisteredStudent
    kinds = EmployeeFollowupDeadlineRule.FollowupType
    from leads.followup_titles import followup_titles
    labels = followup_titles()
    terms = _terms()
    rules = {}
    for rule in EmployeeFollowupDeadlineRule.objects.filter(term__in=[t.pk for t in terms]).prefetch_related('assigned_employees'):
        key = (rule.term_id, rule.followup_type)
        # ددلاین تکیِ همان ترم اولویت دارد؛ اگر وجود نداشت، الگوی دوره‌ای خوانده می‌شود.
        if key not in rules or not rule.is_recurring:
            rules[key] = rule
    groups = []  # (نوع، ترم یا None، {کارمند: تعداد})
    groups.append((kinds.WAITING_LIST, None, _counts(NewLead.objects.exclude(status__in=[NewLead.Status.CANCELLED, NewLead.Status.REGISTERED]))))
    for term in terms:
        groups += [
            (kinds.UNREGISTERED, term, _counts(UnregisteredStudent.objects.filter(term_id=term.pk).exclude(status=UnregisteredStudent.Status.REGISTERED))),
            (kinds.DEBTORS, term, _counts(Debtor.objects.filter(term_id=term.pk).exclude(status=Debtor.Status.SETTLED))),
            (kinds.CONSECUTIVE_DROPOUTS, term, _counts(DropoutExtractFollowUp.objects.filter(
                pk__in=dropout_followup_ids(term.pk, {'assigned_to__isnull': False})).exclude(not_coming=True))),
            (kinds.CLASS_SURVEY, term, _counts(ClassSurveyResponse.objects.filter(survey_list__term_id=term.pk))),
            (kinds.MISSED_EXAM, term, _counts(MissedExamFollowup.objects.filter(term_id=term.pk))),
            (kinds.LEVEL_TEST, term, _counts(NewLead.objects.filter(lt_listed_at__isnull=False, term_id=term.pk, status=NewLead.Status.PENDING))),
        ]
        rule = rules.get((term.pk, kinds.GRADUATE_INFORMATION))
        groups.append((kinds.GRADUATE_INFORMATION, term, {user.pk: 0 for user in rule.assigned_employees.all()} if rule else {}))
        rule = rules.get((term.pk, kinds.WEAK_STUDENTS))
        groups.append((kinds.WEAK_STUDENTS, term, {user.pk: 0 for user in rule.assigned_employees.all()} if rule else {}))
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
        body = ('ارجاع‌شده به: ' if kind not in (kinds.GRADUATE_INFORMATION.value, kinds.WEAK_STUDENTS.value) else 'مسئولان: ') + '، '.join(parts) + '.'
        if due:
            body += ' ددلاین مطابق تنظیم بخش «پیگیری موارد توسط کارمندان» است.'
        local_due = timezone.localtime(due) if due else None
        desired[f'{PREFIX}{kind}:{term.pk if term else 0}'] = {
            'title': title[:180], 'body': body,
            'link_url': f'/missed-exam-followups?term_id={term.pk}' if kind == kinds.MISSED_EXAM.value and term else '/employee-followups',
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
    from django.db.models import Q
    # پیام‌های قدیمی با عنوان ثابت و پیام‌های جدید (عنوان قابل‌ویرایش) با کلید حاوی نام بخش پیدا می‌شوند.
    qs = DailyTask.objects.filter(
        Q(source_key=NOTICE_KEY, title=f'ارجاع جدید: {label}'[:180]) | Q(source_key=f'{NOTICE_KEY}:{label}'[:80])
    )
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
                        title=spec['title'], body=spec['body'], link_label='اینجا', link_url=spec['link_url'],
                        start_date=timezone.localdate(), end_date=spec['end_date'], end_time=spec['end_time'],
                        show_body_with_title=True, is_active=True, is_starred=True, source_key=key,
                    )
                    continue
                changed = [field for field in ('title', 'body', 'link_url', 'end_date', 'end_time') if getattr(task, field) != spec[field]]
                if changed:
                    for field in changed:
                        setattr(task, field, spec[field])
                    task.save(update_fields=changed + ['updated_at'])
            for task in existing.values():
                delete_generated_task(task)


def upcoming_followup_deadline_alerts():
    """Return upcoming deadlines and create one starred guide task per term/type."""
    from leads.models import EmployeeFollowupDeadlineRule
    from accounts.models import User
    from .models import DailyTask
    now = timezone.now()
    until = now + timedelta(days=2)
    alerts = []
    staff = list(User.objects.filter(role__in=('admin', 'office', 'employee'), is_active=True))
    rules = list(EmployeeFollowupDeadlineRule.objects.filter(enabled=True).select_related('term', 'reference_slot').prefetch_related('assigned_employees'))
    # برای ترم‌های آینده که هنوز رکورد جداگانه ندارند، از الگوی دوره‌ای یک نمونهٔ محاسباتی می‌سازیم.
    from class_management.models import Term
    import copy
    explicit_terms = {(rule.term_id, rule.followup_type) for rule in rules if not rule.is_recurring}
    candidates = [r for r in rules if not (r.is_recurring and (r.term_id, r.followup_type) in explicit_terms)]
    for rule in rules:
        if not rule.is_recurring:
            continue
        for future in Term.objects.filter(start_date__gt=rule.term.start_date).order_by('start_date', 'id')[:12]:
            if (future.pk, rule.followup_type) in explicit_terms:
                continue
            preview = copy.copy(rule)
            preview.term = future
            if preview.mode == preview.Mode.TERM_SESSION:
                preview.reference_slot = future.class_slots.order_by('id').first()
            candidates.append(preview)
    from leads.models import EmployeeFollowupPause
    paused = set(EmployeeFollowupPause.objects.values_list('term_id', 'followup_type'))
    from leads.followup_titles import followup_titles
    labels = followup_titles()
    # بازهٔ همهٔ ددلاین‌ها برای هشدار تداخل (ددلاین تکی بر دوره‌ایِ همان عنوان مقدم است)
    spans = {}
    for rule in sorted(candidates, key=lambda r: not r.is_recurring):
        start = rule.resolved_deadline_at()
        if start and (rule.term_id, rule.followup_type) not in paused:
            end = rule.resolved_deadline_end_at() or start
            spans[(rule.term_id, rule.followup_type)] = (timezone.localtime(start).date(), timezone.localtime(end).date())
    for rule in candidates:
        if (rule.term_id, rule.followup_type) in paused:
            continue  # پیگیریِ موقتاً غیرفعال هشدار تولید نمی‌کند
        due = rule.resolved_deadline_at()
        if not due or not rule.alert_enabled:
            continue
        end_due = rule.resolved_deadline_end_at() or due
        alert_at = due - timedelta(days=max(0, int(rule.alert_days_before or 0)))
        if alert_at > now or due < now:
            continue
        key = f'followup-deadline:{rule.term_id}:{rule.followup_type}:{"recurring" if rule.is_recurring else "one-off"}'
        due_local = timezone.localtime(due)
        end_due_local = timezone.localtime(end_due)
        alert_local = timezone.localtime(alert_at)
        employee_list = list(rule.assigned_employees.all())
        if rule.followup_type in (EmployeeFollowupDeadlineRule.FollowupType.LIBRARY, EmployeeFollowupDeadlineRule.FollowupType.WEAK_STUDENTS) and not employee_list:
            # پیگیری کتابخانه باید حتماً به کارمند ارجاع شود؛ هرگز به همهٔ کارکنان نشت نکند.
            continue
        if not employee_list:
            employee_list = staff
        names = '، '.join((u.get_full_name().strip() or u.username) for u in employee_list) or 'کارمندان مربوط'
        followup_title = labels.get(rule.followup_type, rule.followup_type)
        values = {'followup_title': followup_title, 'term_title': rule.term.title, 'days_before': int(rule.alert_days_before or 0), 'employees': names}
        default_title = f'راهنمای آماده‌سازی پیگیری: {followup_title}'
        default_body = (f'این پیگیری در ترم «{rule.term.title}» {int(rule.alert_days_before or 0)} روز دیگر در جلسه {rule.deadline_session_number or rule.deadline_week or "مشخص‌شده"} فعال می‌شود.\n'
                        f'لطفاً موارد پیگیری و کارمندان مسئول را بررسی و تنظیم کنید. مسئولان فعلی: {names}.\n'
                        'برای ورود مستقیم به بخش پیگیری، روی لینک زیر بزنید. این پیام راهنما به‌صورت خودکار تولید شده است.')
        def render(template, fallback):
            try:
                return (template or fallback).format(**values)
            except (KeyError, ValueError):
                return template or fallback
        title = render(rule.alert_title, default_title)[:180]
        body = render(rule.alert_body, default_body)
        own = (due_local.date(), end_due_local.date())
        overlapping = sorted({labels.get(kind, kind) for (_term, kind), (start, end) in spans.items()
                              if kind != rule.followup_type and start <= own[1] and end >= own[0]})
        if overlapping:
            body += '\n⚠ تداخل ددلاین با: ' + '، '.join(overlapping)
        task, created = DailyTask.objects.get_or_create(source_key=key, defaults={
            'title': title, 'body': body, 'link_label': 'تنظیم پیگیری این ترم',
            'link_url': f'/employee-followups?term_id={rule.term_id}&followup_type={rule.followup_type}',
            'start_date': alert_local.date(), 'end_date': end_due_local.date(),
            'end_time': end_due_local.time().replace(microsecond=0), 'is_information': rule.alert_is_information,
            'show_body_with_title': rule.alert_show_body_with_title, 'is_active': True, 'is_starred': rule.alert_is_starred,
        })
        if not created:
            updates = {'title': title, 'body': body, 'start_date': alert_local.date(), 'end_date': end_due_local.date(), 'end_time': end_due_local.time().replace(microsecond=0), 'is_information': rule.alert_is_information, 'show_body_with_title': rule.alert_show_body_with_title, 'is_starred': rule.alert_is_starred, 'is_active': True}
            changed = [k for k,v in updates.items() if getattr(task,k) != v]
            if changed:
                for field in changed: setattr(task, field, updates[field])
                task.save(update_fields=changed + ['updated_at'])
        task.assigned_to.set(employee_list)
        alerts.append({'key': key, 'term_id': rule.term_id, 'term_title': rule.term.title, 'followup_type': rule.followup_type, 'followup_title': labels.get(rule.followup_type, rule.followup_type), 'due_at': due.isoformat(), 'due_at_jalali': due_local.strftime('%Y/%m/%d - %H:%M'), 'assigned_names': [u.get_full_name().strip() or u.username for u in employee_list]})
    return alerts
