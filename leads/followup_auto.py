"""
پیگیری موارد توسط کارمندان:
  • شمارندهٔ «پیگیری‌های فعال» (موعد رسیده، تمام‌نشده، بدون وقفه) برای دکمهٔ صفحهٔ اصلی.
  • تخصیص خودکار: وقتی موعد یک پیگیری رسید و هیچ کارمندی به آن ارجاع داده نشده، به‌طور مساوی بین مژده مرتضوی و
    زهرا موسوی تقسیم می‌شود، پیام «ارجاع جدید» برای هر کدام ساخته می‌شود و یک هشدار در «کارهای امروز» صفحهٔ اصلی می‌آید.
"""
import copy
import logging
from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .followup_titles import followup_titles

log = logging.getLogger(__name__)

AUTO_EMPLOYEES = (('مژده', 'مرتضوی'), ('زهرا', 'موسوی'))
AUTO_KEY_PREFIX = 'followup-autoassign:'
RULE_COPY_FIELDS = (
    'enabled', 'alert_enabled', 'alert_days_before', 'alert_title', 'alert_body', 'alert_is_starred', 'alert_is_information',
    'alert_show_body_with_title', 'mode', 'deadline_date', 'deadline_time', 'deadline_end_date', 'deadline_end_time',
    'deadline_week', 'deadline_end_week', 'deadline_session_number', 'deadline_end_session_number', 'reference_slot',
)


def _norm(text):
    return str(text or '').replace('ي', 'ی').replace('ك', 'ک').replace('‌', ' ').strip()


def find_auto_employees():
    from accounts.models import User
    staff = list(User.objects.filter(role__in=('admin', 'office', 'employee', 'evaluator'), is_active=True))
    found = []
    for first, last in AUTO_EMPLOYEES:
        match = next((u for u in staff if _norm(first) in _norm(u.first_name) and _norm(last) in _norm(u.last_name)), None) \
            or next((u for u in staff if _norm(first) in _norm(u.get_full_name()) and _norm(last) in _norm(u.get_full_name())), None)
        if match and match not in found:
            found.append(match)
    return found


def _candidates():
    """همهٔ قاعده‌های فعال‌شدنی (صریح + پیش‌نمایش ترم‌های بعدِ قاعدهٔ دوره‌ای)."""
    from class_management.models import Term
    from .models import EmployeeFollowupDeadlineRule as Rule
    rules = list(Rule.objects.filter(enabled=True).select_related('term', 'reference_slot').prefetch_related('assigned_employees'))
    now = timezone.now()
    # ددلاین تکیِ تمام‌شده یا هنوز شروع‌نشده، دوره‌ای را کنار نمی‌زند
    explicit = {(r.term_id, r.followup_type) for r in rules
                if not r.is_recurring and not ((r.resolved_deadline_end_at() or now) < now)
                and not ((r.resolved_deadline_at() or now) > now)}
    out = list(rules)
    # ددلاین تکیِ فعال، دوره‌ایِ همان ترم را کنار می‌زند
    out = [r for r in out if not (r.is_recurring and (r.term_id, r.followup_type) in explicit)]
    for rule in rules:
        if not rule.is_recurring:
            continue
        for future in Term.objects.filter(start_date__gt=rule.term.start_date).order_by('start_date', 'id')[:12]:
            if (future.pk, rule.followup_type) in explicit:
                continue
            preview = copy.copy(rule)
            preview.pk = None
            preview._team = list(rule.assigned_employees.all())
            preview.term = future
            preview.term_id = future.pk
            if preview.mode == preview.Mode.TERM_SESSION:
                preview.reference_slot = future.class_slots.order_by('id').first()
            out.append(preview)
    return out


def active_followups(now=None):
    """[(rule, due, end_due)] — موعد رسیده، وقفه‌نشده و «تمام‌نشده».

    پایان بازهٔ موعد، پیگیری را از شمارنده کنار نمی‌زند: تا وقتی مواردِ انجام‌نشده
    باقی است (و عنوان تمام نشده/بایگانی نشده)، عنوان «فعال» می‌ماند؛ وگرنه شمارندهٔ
    دکمهٔ صفحهٔ اصلی دقیقاً وقتی کارمندان بیشترین کارِ باقی‌مانده را دارند خاموش می‌شد.
    برای تخصیص خودکار، نسخهٔ محدود به بازهٔ موعد در ``due_followups`` است.
    """
    from .models import EmployeeFollowupPause, EmployeeFollowupRound
    now = now or timezone.now()
    paused = set(EmployeeFollowupPause.objects.values_list('term_id', 'followup_type'))
    done = set(EmployeeFollowupRound.objects.filter(closed_at__isnull=True, employee__isnull=True).values_list('term_id', 'followup_type'))
    result = []
    for rule in _candidates():
        key = (rule.term_id, rule.followup_type)
        if key in paused or key in done:
            continue
        due = rule.resolved_deadline_at()
        if not due:
            continue
        end_due = rule.resolved_deadline_end_at() or due
        if due <= now:
            result.append((rule, due, end_due))
    return result


def due_followups(now=None):
    """[(rule, due, end_due)] — فقط آن‌هایی که همین حالا داخل بازهٔ موعدشان هستند.

    این نسخه برای «تخصیص خودکارِ هنگام رسیدن موعد» است و نباید شمارندهٔ صفحهٔ اصلی
    از آن تغذیه شود، چون بعد از پایان بازه صفر می‌شود.
    """
    now = now or timezone.now()
    return [(rule, due, end_due) for rule, due, end_due in active_followups(now)
            if now <= end_due]


def _team(rule):
    """کارمندان انتخاب‌شدهٔ قاعده (برای پیش‌نمایش ترم بعد، همان‌های قاعدهٔ دوره‌ای)."""
    return list(rule.assigned_employees.all()) if rule.pk else getattr(rule, '_team', [])


def active_count_for(user):
    items = active_followups()
    if getattr(user, 'role', '') == 'admin':
        return items
    mine = []
    for rule, due, end_due in items:
        ids = [u.id for u in _team(rule)]
        if not ids or user.id in ids:
            mine.append((rule, due, end_due))
    return mine


def active_followup_count(user):
    """تعداد عنوان‌های واقعاً فعال و دارای موردِ قابل‌پیگیری برای شمارندهٔ داشبورد.

    فقط عنوانی شمرده می‌شود که موعد شروعش رسیده باشد، موقتاً متوقف نشده باشد،
    دور آن برای فرد/مدیر تکمیل نشده باشد و حداقل یک ردیفِ انجام‌نشده داشته باشد.
    ارجاع دستیِ عنوانی که هنوز موعدش نرسیده یا اصلاً قاعدهٔ فعال ندارد، عمداً
    در این شمارنده وارد نمی‌شود.
    """
    from .models import EmployeeFollowupPause, EmployeeFollowupRound
    from .views import _followup_querysets

    is_admin = getattr(user, 'role', '') == 'admin'
    paused = set(EmployeeFollowupPause.objects.values_list('term_id', 'followup_type'))
    done_filter = {'closed_at__isnull': True, 'employee__isnull': True} if is_admin else {
        'closed_at__isnull': True, 'employee_id': user.id,
    }
    done = set(EmployeeFollowupRound.objects.filter(**done_filter).values_list('term_id', 'followup_type'))
    employee_id = None if is_admin else user.id
    # تغییر دستی مدیر (فعال‌سازی مجدد / اتمام) و توقف شخصی روی شمارندهٔ کارها هم اثر دارد
    from .models import EmployeeFollowupEmployeePause, EmployeeFollowupState
    for state in EmployeeFollowupState.objects.filter(employee_id=employee_id):
        pair = (state.term_id, state.followup_type)
        if state.finished:
            done.add(pair)
        else:
            done.discard(pair)
    if employee_id:
        paused |= set(EmployeeFollowupEmployeePause.objects.filter(employee_id=employee_id).values_list('term_id', 'followup_type'))
    active_pairs = set()

    for rule, _due, _end_due in active_count_for(user):
        pair = (rule.term_id, rule.followup_type)
        if pair in paused or pair in done or pair in active_pairs:
            continue
        try:
            total_qs, done_qs = _followup_querysets(rule.term_id, employee_id)[rule.followup_type]
            if total_qs.exclude(pk__in=done_qs.values('pk')).exists():
                active_pairs.add(pair)
        except Exception:
            log.exception('active followup count: check failed for %s', pair)

    return len(active_pairs), active_pairs


def _materialize(rule):
    """قاعدهٔ پیش‌نمایشِ ترم آینده را به رکورد صریحِ همان ترم تبدیل می‌کند (تا ارجاع روی همان ترم بنشیند)."""
    if rule.pk and not rule.is_recurring:
        return rule
    from .models import EmployeeFollowupDeadlineRule as Rule
    existing = Rule.objects.filter(term_id=rule.term_id, followup_type=rule.followup_type, is_recurring=False).first()
    if existing:
        end = existing.resolved_deadline_end_at()
        begin, now = existing.resolved_deadline_at(), timezone.now()
        idle = (end and end < now) or (begin and begin > now)
        return rule if rule.pk and idle else existing
    data = {f: getattr(rule, f) for f in RULE_COPY_FIELDS}
    return Rule.objects.create(term_id=rule.term_id, followup_type=rule.followup_type, is_recurring=False, **data)


def _split_rows(qs, employees):
    """ردیف‌های بدون پیگیر را به‌صورت یک‌درمیان (مساوی) بین کارمندان تقسیم می‌کند؛ {employee_id: count}."""
    counts = {u.id: 0 for u in employees}
    for index, pk in enumerate(qs.values_list('pk', flat=True).order_by('pk')):
        target = employees[index % len(employees)]
        qs.model.objects.filter(pk=pk, assigned_to__isnull=True).update(assigned_to=target)
        counts[target.id] += 1
    return counts


def _unassigned_rows(followup_type, term_id):
    from .models import NewLead, UnregisteredStudent, Debtor
    if followup_type == 'waiting-list':
        return NewLead.objects.filter(assigned_to__isnull=True, status=NewLead.Status.PENDING)
    if followup_type == 'level-test-unregistered':
        return NewLead.objects.filter(term_id=term_id, lt_listed_at__isnull=False, assigned_to__isnull=True, status=NewLead.Status.PENDING)
    if followup_type == 'unregistered':
        return UnregisteredStudent.objects.filter(term_id=term_id, assigned_to__isnull=True).exclude(status=UnregisteredStudent.Status.REGISTERED)
    if followup_type == 'debtors':
        from .views import _debtors_up_to_q  # از ابتدا تا همین ترم
        return Debtor.objects.filter(_debtors_up_to_q(term_id), assigned_to__isnull=True, status=Debtor.Status.PENDING, awaiting_registration=False)
    return None  # بقیهٔ عنوان‌ها ارجاع ردیفی را از صفحهٔ خودشان انجام می‌دهند


def auto_assign_due_followups():
    """برای هر پیگیریِ فعالِ بدون ارجاع: انتساب خودکار + پیام + هشدار. برمی‌گرداند: فهرست ساخته‌شده‌ها."""
    from notifications.models import DailyTask
    from notifications.followup_tasks import NOTICE_KEY
    from .models import EmployeeFollowupDeadlineRule as Rule
    created = []
    fallback = find_auto_employees()
    keys = dict(Rule.FollowupType.choices)  # کلید ثابت پیام‌ها
    labels = followup_titles()
    today = timezone.localdate()
    for rule, _due, end_due in due_followups():
        ftype = rule.followup_type
        label = labels.get(ftype, ftype)
        auto_key = f'{AUTO_KEY_PREFIX}{rule.term_id}:{ftype}'[:80]
        if DailyTask.objects.filter(source_key=auto_key).exists():
            continue  # قبلاً برای همین ترم/عنوان تخصیص خودکار ساخته شده (حتی اگر بعداً ویرایش شده باشد)
        team = _team(rule)
        if team and ftype in ('graduate-information', 'library', 'weak-students'):
            continue  # مسئولان مشخص‌اند و پیام‌شان جداگانه ساخته می‌شود
        employees = team or fallback
        if not employees:
            log.warning('auto followup assignment: employees %s not found', AUTO_EMPLOYEES)
            continue
        if ftype == 'level-test-unregistered':
            from .level_test_followup import sync_level_test_leads
            sync_level_test_leads()
        rows = _unassigned_rows(ftype, rule.term_id)
        from .views import _followup_querysets
        already = _followup_querysets(rule.term_id).get(ftype)
        if ftype == 'waiting-list':  # فقط افراد هنوز در انتظار؛ ارجاع‌های قدیمیِ ثبت‌نام‌شده‌ها مانع نیست
            from .models import NewLead
            already = (NewLead.objects.filter(assigned_to__isnull=False, status=NewLead.Status.PENDING, lt_listed_at__isnull=True),)
        if ftype == 'unregistered':  # ارجاعِ به‌ارث‌رسیده از ریزشی، «تخصیص دستی» حساب نمی‌شود
            from .followup_sync import dropout_assignee_lookup
            lookup = dropout_assignee_lookup(rule.term_id)
            inherited = [r.pk for r in already[0]
                         if lookup((r.national_code, r.phone, f'{r.first_name} {r.last_name}')) == r.assigned_to_id]
            already = (already[0].exclude(pk__in=inherited),)
        if ftype == 'debtors':  # ارجاع‌های ماندهٔ ترم‌های قبل مانع تخصیص خودکار این ترم نیست
            already = (already[0].filter(term_id=rule.term_id),)
        if already is not None and already[0].exists():
            continue  # ردیفی از قبل به کسی ارجاع داده شده؛ تخصیص دستی انجام شده است
        with transaction.atomic():
            real = _materialize(rule)
            real.assigned_employees.set(employees)
            counts = _split_rows(rows, employees) if rows is not None else {}
            names = ' و '.join(u.get_full_name().strip() or u.username for u in employees)
            for user in employees:
                n = counts.get(user.id, 0)
                body = (f'{n} مورد جدید' if n else 'پیگیری جدید') + f' در بخش «{label}» به شما ارجاع شد. از بخش «پیگیری موارد توسط کارمندان» پیگیری کنید.'
                task = DailyTask.objects.create(
                    title=f'ارجاع جدید: {label}'[:180], body=body, link_label='اینجا', link_url='/employee-followups',
                    start_date=today, end_date=today + timedelta(days=2), show_body_with_title=True,
                    is_information=True, is_active=True, is_starred=True, source_key=f'{NOTICE_KEY}:{keys.get(ftype, ftype)}'[:80],
                )
                task.assigned_to.set([user])
            split = '، '.join(f"{(u.get_full_name().strip() or u.username)}: {counts.get(u.id, 0)}" for u in employees) if counts else 'بدون ردیف قابل‌تقسیم'
            warning = DailyTask.objects.create(
                title=f'تخصیص خودکار پیگیری «{label}» ساخته شد'[:180],
                body=(f'چون موعد پیگیری «{label}» رسید و ارجاعی ثبت نشده بود، به‌طور خودکار و مساوی بین {names} تقسیم شد ({split}) و پیام ارجاع برای آن‌ها ساخته شد.\n'
                      'اگر می‌خواهید تغییرش دهید، از بخش «پیگیری موارد توسط کارمندان» ویرایش کنید.'),
                link_label='ویرایش تخصیص', link_url='/employee-followups', start_date=today, end_date=max(today, timezone.localtime(end_due).date()),
                show_body_with_title=True, is_information=True, is_active=True, is_starred=True, source_key=auto_key,
            )
        created.append({'term_id': rule.term_id, 'followup_type': ftype, 'label': label, 'split': counts})
    return created


def throttled_auto_assign(seconds=300):
    try:
        if cache.add('followup-auto-assign', 1, seconds):
            return auto_assign_due_followups()
    except Exception:
        log.exception('auto assign due followups failed')
    return []
