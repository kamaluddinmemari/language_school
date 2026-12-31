"""
موتور محاسبهٔ خودکار امتیاز عملکرد کارکنان.

داده‌ها مستقیماً از منابع اصلی خوانده می‌شود (ورود/خروج، مرخصی، پیگیری‌ها، دستورهای روزانه) و برای هر دوره
(روزانه / هفتگی شنبه تا جمعه / ماهانهٔ شمسی) یک «رکورد مستند» با فرمول، اعداد مبنا و توصیهٔ بهبود ذخیره می‌شود.

  * دورهٔ در جریان: با هر بار فراخوانی دوباره محاسبه می‌شود (زنده).
  * دورهٔ تمام‌شده: پس از محاسبهٔ نهایی قفل می‌شود (is_final) تا تغییر بعدی تنظیمات یا داده، سابقه را عوض نکند.
  * امتیاز کلِ هر کارمند = میانگین امتیاز ماه‌های ماهانه (شامل ماه جاری).
"""
import datetime as dt
import logging

import jdatetime
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from . import performance_scoring as ps
from . import quota
from .models import (
    AttendanceLog, EmployeePerformanceRecord, EmployeePerformanceSettings, HolidayWorkAssignment,
    LeaveBalance, LeaveRequest, MonthlyPayroll, OfficialHoliday, SalaryProfile, PERSIAN_MONTHS,
)

logger = logging.getLogger(__name__)
User = get_user_model()
STAFF_ROLES = ('office', 'employee')
PROGRESS_TYPES = {
    'waiting-list': 'پیگیری لیست انتظار',
    'class-survey': 'پیگیری نظرسنجی کلاس‌ها',
    'missed-exam': 'پیگیری امتحان‌نداده‌ها',
    'level-test-unregistered': 'پیگیری تعیین‌سطحی‌های ثبت‌نام‌نکرده',
    'weak-students': 'لیست دانش‌آموزان ضعیف',
}


# ------------------------------------------------------------------ دوره‌ها
def week_range(day):
    """هفتهٔ کاری ایران: شنبه تا جمعه."""
    since_saturday = (day.weekday() + 2) % 7  # Saturday(5) -> 0
    start = day - dt.timedelta(days=since_saturday)
    return start, start + dt.timedelta(days=6)


def jalali_month_range(day):
    jd = jdatetime.date.fromgregorian(date=day)
    start = jdatetime.date(jd.year, jd.month, 1).togregorian()
    ny, nm = (jd.year + 1, 1) if jd.month == 12 else (jd.year, jd.month + 1)
    end = jdatetime.date(ny, nm, 1).togregorian() - dt.timedelta(days=1)
    return start, end


def period_for(period_type, day):
    if period_type == 'daily':
        return day, day
    if period_type == 'weekly':
        return week_range(day)
    return jalali_month_range(day)


def _days(start, end):
    day = start
    while day <= end:
        yield day
        day += dt.timedelta(days=1)


def _end_of_day(day):
    return timezone.make_aware(dt.datetime.combine(day, dt.time(23, 59, 59)))


# ------------------------------------------------------------------ ۱) ورود و خروج
def _workdays(start, end, settings_obj):
    off = settings_obj.off_weekdays
    holidays = set(OfficialHoliday.objects.filter(is_active=True, date__range=(start, end)).values_list('date', flat=True))
    return [d for d in _days(start, end) if d.weekday() not in off and d not in holidays], holidays


def collect_attendance(user, start, end, settings_obj, today):
    effective_end = min(end, today)
    if effective_end < start:
        return ps.score_attendance(0, 0, 0)
    workdays_all, holidays = _workdays(start, effective_end, settings_obj)
    logs = list(AttendanceLog.objects.filter(user=user, date__range=(start, effective_end)))
    by_day = {}
    for log in logs:
        row = by_day.setdefault(log.date, {'worked': 0.0, 'open': False, 'first_in': None})
        row['worked'] += float(log.worked_hours or 0)
        if log.check_in and not log.check_out:
            row['open'] = True
        if log.check_in and (row['first_in'] is None or log.check_in < row['first_in']):
            row['first_in'] = log.check_in
    # روز جاری تا وقتی تمام نشده (ورود بدون خروج یا هنوز ورودی نیست) سنجیده نمی‌شود.
    elapsed = []
    for d in workdays_all:
        if d == today and (d not in by_day or by_day[d]['open']):
            continue
        elapsed.append(d)

    # اعتبار مرخصی تأییدشده
    leave_by_day, morning_leave_days = {}, set()
    for req in LeaveRequest.objects.filter(user=user, status='approved', start_date__lte=effective_end).filter(
            Q(end_date__gte=start) | Q(end_date__isnull=True, start_date__gte=start)):
        for d in _days(max(start, req.start_date), min(effective_end, req.end_date or req.start_date)):
            hours = float(req.credited_hours_for_date(d))
            leave_by_day[d] = leave_by_day.get(d, 0.0) + hours
            if req.leave_type == 'daily':
                if req.leave_shift == 'morning' or (req.leave_shift == 'mixed' and (d - req.start_date).days < int(req.morning_days or 0)):
                    morning_leave_days.add(d)

    month_start, month_end = jalali_month_range(end)
    month_workdays = max(1, len(_workdays(month_start, month_end, settings_obj)[0]))
    jd = jdatetime.date.fromgregorian(date=end)
    try:
        monthly_min = float(MonthlyPayroll(user=user, jalali_year=jd.year, jalali_month=jd.month).minimum_monthly_hours)
    except Exception:  # pragma: no cover - فقط محافظ
        monthly_min = 220.0
    daily_target = monthly_min / month_workdays

    expected = covered = 0.0
    absent = incomplete = late_days = present = 0
    late_enabled = bool(settings_obj.late_after_time)
    elapsed_set = set(elapsed)
    for d in elapsed:
        row = by_day.get(d)
        credit = leave_by_day.get(d, 0.0)
        worked = row['worked'] if row else 0.0
        expected += daily_target
        covered += min(daily_target, worked + credit)
        if not row and credit <= 0:
            absent += 1
    for d, row in by_day.items():
        if row['open'] and d < today:
            incomplete += 1
        if row['first_in'] is not None:
            present += 1
            if late_enabled and d in elapsed_set and d not in morning_leave_days:
                first = timezone.localtime(row['first_in'])
                limit = (dt.datetime.combine(d, settings_obj.late_after_time) + dt.timedelta(minutes=int(settings_obj.late_grace_minutes or 0))).time()
                if first.time() > limit:
                    late_days += 1
    # ساعت کار تعطیلی رسمیِ تخصیص‌یافته به کارمند، اضافه‌کاری است و نبودنش جریمه ندارد.
    result = ps.score_attendance(expected, covered, len(elapsed), incomplete, late_days, present, late_enabled, absent)
    result['metrics']['daily_target_hours'] = round(daily_target, 2)
    return result


# ------------------------------------------------------------------ ۲) مرخصی
def _leave_ledger(user, year):
    """هر روز مرخصی روزانهٔ تأییدشده + اینکه مازاد بر سهمیهٔ سالانه است یا نه."""
    balance = LeaveBalance.objects.filter(user=user, jalali_year=year).first()
    limit = int(balance.annual_days) if balance else 13
    ledger, used = [], 0
    for req in user.leave_requests.filter(status='approved', leave_type='daily').order_by('start_date', 'id'):
        for d in _days(req.start_date, req.end_date or req.start_date):
            if jdatetime.date.fromgregorian(date=d).year != year:
                continue
            ledger.append({'date': d, 'excess': used >= limit})
            used += 1
    return ledger, limit, balance


def collect_leave(user, start, end, settings_obj, today):
    jd = jdatetime.date.fromgregorian(date=end)
    year, month = jd.year, jd.month
    month_start, month_end = jalali_month_range(end)
    upto = min(end, today)
    ledger, limit, balance = _leave_ledger(user, year)
    in_month = [row for row in ledger if month_start <= row['date'] <= upto]
    used_days = len(in_month)
    excess_days = sum(1 for row in in_month if row['excess'])
    hourly_used = 0.0
    for req in LeaveRequest.objects.filter(user=user, status='approved', leave_type='hourly', start_date__range=(month_start, upto)):
        hourly_used += float(req.hours or 0)
    allowance = float(balance.monthly_hourly_allowance) if balance else 0.0
    return ps.score_leave(used_days, limit / 12.0, excess_days, hourly_used, allowance)


# ------------------------------------------------------------------ منابع پیگیری
def _current_term(end):
    from class_management.models import get_current_term
    return get_current_term(min(end, timezone.localdate()))


def collect_progress(user, term, end, now):
    formula_only = ps.score_progress([], [])
    if not term:
        return formula_only
    from leads.models import EmployeeFollowupDeadlineRule, EmployeeFollowupRound
    from leads.views import _six_type_stats
    stats = _six_type_stats(term.id, {'assigned_to_id': user.id})
    completion = []
    for key, label in PROGRESS_TYPES.items():
        if key == 'weak-students':
            continue
        total, done, _ = stats.get(key, (0, 0, 0))
        completion.append({'label': label, 'total': int(total), 'done': min(int(done), int(total))})
    try:
        from class_management.models import WeakStudent, WeakStudentParentCall  # noqa: F401
        assigned = EmployeeFollowupDeadlineRule.objects.filter(term=term, followup_type='weak-students', assigned_employees__id=user.id).exists()
        if assigned:
            weak = WeakStudent.objects.filter(term_id=term.id)
            completion.append({'label': PROGRESS_TYPES['weak-students'], 'total': weak.count(),
                               'done': weak.filter(calls__called_by_id=user.id).distinct().count()})
    except Exception:
        logger.exception('weak-students progress failed')

    cutoff = min(_end_of_day(end), now)
    deadlines = []
    from leads.followup_titles import followup_titles
    labels = followup_titles()
    for rule in EmployeeFollowupDeadlineRule.objects.filter(term=term, enabled=True).prefetch_related('assigned_employees'):
        explicit = rule.assigned_employees.filter(pk=user.id).exists()
        shared = not rule.assigned_employees.exists() and stats.get(rule.followup_type, (0, 0, 0))[0] > 0
        if not (explicit or shared):
            continue
        due = rule.resolved_deadline_end_at()
        if not due or due > cutoff:
            continue
        rounds = EmployeeFollowupRound.objects.filter(term=term, followup_type=rule.followup_type, completed_at__lte=cutoff).filter(
            Q(employee__isnull=True) | Q(employee=user)).order_by('completed_at')
        first = rounds.first()
        total, done, _ = stats.get(rule.followup_type, (0, 0, 0))
        pct = round(min(done, total) * 100 / total) if total else 0
        if first:
            late_days = max(0, (first.completed_at.date() - due.date()).days) if first.completed_at > due else 0
            status = 'on_time' if first.completed_at <= due else 'late'
            deadlines.append({'label': labels.get(rule.followup_type, rule.followup_type), 'status': status, 'days_late': late_days, 'percent_done': 100})
        elif total and pct >= 100:
            deadlines.append({'label': labels.get(rule.followup_type, rule.followup_type), 'status': 'completed_unrecorded', 'percent_done': 100})
        else:
            deadlines.append({'label': labels.get(rule.followup_type, rule.followup_type), 'status': 'missed', 'percent_done': pct})
    return ps.score_progress(completion, deadlines)


def collect_dropout(user, term, start, end, now):
    if not term:
        return ps.score_dropout(0, 0, 0, 0)
    from class_management.models import DropoutExtractFollowUp
    from leads.dropout_progress import dropout_followup_ids
    from class_management.carryover import registered_national_codes
    from leads.models import DropoutFollowup
    cutoff = min(_end_of_day(end), now)
    rows = list(DropoutExtractFollowUp.objects.filter(
        pk__in=dropout_followup_ids(term.pk, {'assigned_to_id': user.id}), not_coming=False))
    registered = set(registered_national_codes(term.id))
    contacted = no_answer = recovered = 0
    for row in rows:
        seen = row.contacted_at is None or row.contacted_at <= cutoff
        if row.contacted and seen:
            contacted += 1
        elif row.no_answer and seen:
            no_answer += 1
        if row.national_code in registered:
            recovered += 1
    activity = DropoutFollowup.objects.filter(followed_up_by=user, followed_up_at__gte=_start_dt(start), followed_up_at__lte=cutoff).count()
    return ps.score_dropout(len(rows), contacted, no_answer, recovered, activity)


def _start_dt(day):
    return timezone.make_aware(dt.datetime.combine(day, dt.time.min))


def level_test_recruitment(user, term, cutoff):
    """تعیین‌سطحی‌های ارجاعی؛ «جذب» = تماس خود کارمند و بعد ثبت‌نام."""
    from leads.models import NewLead
    if not term:
        return {'total': 0, 'followed': 0, 'registered': 0, 'registered_people': []}
    rows = list(NewLead.objects.filter(term=term, assigned_to=user, lt_listed_at__isnull=False, lt_listed_at__lte=cutoff)
                .exclude(status=NewLead.Status.CANCELLED).prefetch_related('followups'))
    followed, people = 0, []
    for row in rows:
        calls = [f.followed_up_at for f in row.followups.all() if f.followed_up_by_id == user.id and f.followed_up_at <= cutoff]
        if not calls:
            continue
        followed += 1
        done = row.registered_at
        if row.status == NewLead.Status.REGISTERED and done and min(calls) <= done <= cutoff:
            people.append({'name': f'{row.first_name} {row.last_name}', 'phone': row.phone,
                           'date_jalali': quota.jalali(timezone.localtime(done).date())})
    return {'total': len(rows), 'followed': followed, 'registered': len(people), 'registered_people': people}


def collect_unregistered_debtor(user, term, end, now):
    if not term:
        return ps.score_unregistered_debtor(0, 0, 0, 0, 0, 0)
    from leads.models import Debtor, UnregisteredStudent
    cutoff = min(_end_of_day(end), now)
    unreg = list(UnregisteredStudent.objects.filter(term=term, assigned_to=user, not_coming=False, created_at__lte=cutoff).prefetch_related('followups'))
    debt = list(Debtor.objects.filter(term=term, assigned_to=user, not_coming=False, created_at__lte=cutoff).prefetch_related('followups'))
    u_followed = sum(1 for s in unreg if any(f.followed_up_at <= cutoff for f in s.followups.all()))
    u_registered = sum(1 for s in unreg if s.status == 'registered' and (s.registered_at is None or s.registered_at <= cutoff))
    d_followed = sum(1 for s in debt if any(f.followed_up_at <= cutoff for f in s.followups.all()))
    d_settled = sum(1 for s in debt if s.status == 'settled' and (s.settled_at is None or s.settled_at <= cutoff))
    return ps.score_unregistered_debtor(len(unreg), u_followed, u_registered, len(debt), d_followed, d_settled)


# ------------------------------------------------------------------ ۶) سرعت کارهای روزانه
def collect_speed(user, start, end, now):
    from notifications.models import REPEAT_FOREVER_DATE, DailyTask, DailyTaskCompletion
    scores, on_time, late, missed, hours = [], 0, 0, 0, []
    report = []

    def note(task, day, result, score):
        due = task.deadline_at
        due_text = f'مهلت {quota.jalali(timezone.localtime(due).date())} ساعت {timezone.localtime(due):%H:%M}' if due else 'بدون مهلت'
        report.append({'date': day.isoformat(), 'date_jalali': quota.jalali(day),
                       'text': f'«{task.title}» ({due_text}): {result} — نمره {quota.fa(round(score))}'})
    completions = DailyTaskCompletion.objects.filter(employee=user, completed_on__range=(start, end), task__is_information=False).select_related('task')
    done_task_ids = set(DailyTaskCompletion.objects.filter(employee=user).values_list('task_id', flat=True))
    for c in completions.prefetch_related('task__assigned_to'):
        task = c.task
        deadline = task.deadline_at
        # دستور بدون ارجاع: اولین کارمندی که «انجام شد» را به اسم خودش ثبت کند امتیاز کامل می‌گیرد
        # (حتی با تأخیر) تا برداشتن کار مشترک هیچ‌وقت میانگینش را پایین نیاورد.
        shared = not task.assigned_to.all()
        if shared:
            first_id = DailyTaskCompletion.objects.filter(
                task=task, completed_on=c.completed_on, employee__role__in=STAFF_ROLES,
            ).order_by('completed_at', 'id').values_list('employee_id', flat=True).first()
            if first_id != user.pk:
                continue  # نفرهای بعدیِ همان کار: بدون امتیاز مثبت یا منفی
        counted = len(scores)
        base = _start_dt(task.start_date)
        if task.start_time:
            base = timezone.make_aware(dt.datetime.combine(task.start_date, task.start_time))
        base = max(base, task.created_at)
        if task.end_date == REPEAT_FOREVER_DATE:  # دستور «هر روز»: مبنا شروع کار همان روز است
            base = max(base, timezone.make_aware(dt.datetime.combine(c.completed_on, dt.time(8, 0))))
        elapsed_h = max(0.0, (c.completed_at - base).total_seconds() / 3600)
        hours.append(elapsed_h)
        if shared:
            late += c.delay_minutes > 0
            on_time += c.delay_minutes <= 0
            scores.append(100.0)
        elif c.delay_minutes > 0:
            late += 1
            scores.append(ps.speed_item_score('done', delay_minutes=c.delay_minutes))
        else:
            on_time += 1
            fraction = None
            if deadline and deadline > base:
                fraction = (c.completed_at - base).total_seconds() / (deadline - base).total_seconds()
            scores.append(ps.speed_item_score('done', elapsed_fraction=fraction, elapsed_hours=elapsed_h))
        if len(scores) > counted:
            done_at = f'انجام شد در {timezone.localtime(c.completed_at):%H:%M}' + (' با تأخیر' if c.delay_minutes else '')
            note(task, c.completed_on, done_at, scores[-1])
    # کارهای دارای مهلتِ گذشته که اصلاً انجام نشده‌اند
    cutoff = min(_end_of_day(end), now)
    candidates = DailyTask.objects.filter(is_active=True, is_information=False, end_date__isnull=False, end_date__range=(start, end)).exclude(end_date=REPEAT_FOREVER_DATE)
    for task in candidates.prefetch_related('assigned_to'):
        deadline = task.deadline_at
        if not deadline or deadline > cutoff or task.pk in done_task_ids:
            continue
        assigned = list(task.assigned_to.all())
        if assigned and user not in assigned:
            continue
        # کار مشترکی که همکار دیگری انجام داده، برای بقیه «انجام‌نشده» حساب نمی‌شود
        if not assigned and task.completions.exists():
            continue
        if task.created_at > deadline:
            continue
        missed += 1
        scores.append(ps.speed_item_score('missed'))
        note(task, timezone.localtime(deadline).date(), 'انجام نشد', 0)
    avg_hours = sum(hours) / len(hours) if hours else None
    result = ps.score_speed(scores, on_time, late, missed, avg_hours)
    result['metrics']['report'] = sorted(report, key=lambda r: r['date'])
    return result


# ------------------------------------------------------------------ محاسبهٔ یک دوره
def compute_period(user, period_type, start, end, settings_obj=None, satisfaction=None, now=None):
    settings_obj = settings_obj or EmployeePerformanceSettings.current()
    now = now or timezone.now()
    today = timezone.localdate(now)
    term = _current_term(end)

    def safe(name, fn):
        try:
            return fn()
        except Exception:  # یک منبع خراب نباید کل امتیاز را از کار بیندازد؛ آن معیار «نامشخص» می‌شود
            logger.exception('performance factor %s failed for user %s', name, user.pk)
            result = ps._na('', 'خطا در خواندن داده‌های این معیار؛ به مدیر سیستم اطلاع دهید')
            result['error'] = True
            return result

    follow = None
    try:
        follow = quota.collect(user, term, start, end, settings_obj, today)
    except Exception:
        logger.exception('followup quota failed for user %s', user.pk)

    try:
        tested = level_test_recruitment(user, term, min(_end_of_day(end), now))
        if tested['total'] and follow and follow['unreg']['applicable']:
            # ۷۰٪ سهمیهٔ تماس + ۳۰٪ جذب تعیین‌سطحی‌ها
            unreg = follow['unreg']
            rate = tested['registered'] * 100 / tested['total']
            unreg['score'] = round(0.7 * unreg['score'] + 0.3 * rate, 2)
            unreg['metrics']['level_test'] = tested
            unreg['formula'] += ' وقتی تعیین‌سطحی ارجاع شده باشد: ۷۰٪ همین امتیاز سهمیه + ۳۰٪ جذب (ثبت‌نام بعد از تماس ÷ ارجاع‌شده‌ها).'
    except Exception:
        logger.exception('level test recruitment failed for user %s', user.pk)

    def quota_result(group):
        if follow:
            return follow[group]
        result = ps._na(quota.FORMULA, 'خطا در محاسبهٔ سهمیه؛ به مدیر سیستم اطلاع دهید')
        result['error'] = True
        return result

    results = {
        'attendance_score': safe('attendance', lambda: collect_attendance(user, start, end, settings_obj, today)),
        'leave_score': safe('leave', lambda: collect_leave(user, start, end, settings_obj, today)),
        'progress_score': quota_result('progress'),
        'dropout_score': quota_result('dropout'),
        'unregistered_debtor_score': quota_result('unreg'),
        'speed_score': safe('speed', lambda: collect_speed(user, start, end, now)),
    }
    results['satisfaction_score'] = ps.score_satisfaction(satisfaction if satisfaction is not None else 0, satisfaction is not None)
    weights = settings_obj.weights
    total, effective = ps.weighted_total(results, weights)
    core = ('attendance_score', 'progress_score', 'dropout_score', 'unregistered_debtor_score', 'speed_score')
    if not any(results[k]['applicable'] for k in core):
        total, effective = None, {}  # فقط مرخصی/رضایت داریم (مثلاً روز تعطیل): امتیازی ثبت نمی‌شود
    coaching = ps.build_coaching(results, effective, total, settings_obj.eligibility_threshold)
    return {'results': results, 'total': total, 'effective_weights': effective, 'coaching': coaching, 'weights': weights,
            'term_id': term.id if term else None}


def _base_salary_for(day):
    year = jdatetime.date.fromgregorian(date=day).year
    profile = SalaryProfile.objects.filter(work_year=year).first() or SalaryProfile.objects.order_by('-work_year').first()
    return float(profile.base_salary) if profile else 0.0


def refresh_record(user, period_type, start, end, *, force=False, by=None, satisfaction=None, notes=None, now=None):
    """رکورد یک دوره را می‌سازد/به‌روز می‌کند. رکورد قفل‌شده فقط با force دوباره محاسبه می‌شود."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    settings_obj = EmployeePerformanceSettings.current()
    record = EmployeePerformanceRecord.objects.filter(user=user, period_type=period_type, period_start=start, period_end=end).first()
    if record and record.source == 'manual' and not force:
        return record  # رکوردهای دستیِ قدیمی دست‌نخورده می‌مانند
    if record and record.is_final and not force and satisfaction is None:
        return record
    sat_value = satisfaction
    if sat_value is None and record and record.satisfaction_entered:
        sat_value = float(record.satisfaction_score)
    data = compute_period(user, period_type, start, end, settings_obj, sat_value, now)
    if data['total'] is None:
        return record  # هیچ معیار قابل‌سنجشی نبود (مثلاً روز تعطیل)؛ رکورد ساخته نمی‌شود
    results = data['results']
    fields = {key: (results[key]['score'] if results[key]['applicable'] else 0) for key in ps.SCORE_KEYS}
    if record is None:
        record = EmployeePerformanceRecord(user=user, period_type=period_type, period_start=start, period_end=end, created_by=by)
    for key, value in fields.items():
        setattr(record, key, value)
    was_final = record.is_final
    old_amount = record.bonus_amount
    record.source = 'auto'
    record.satisfaction_entered = sat_value is not None
    record.final_score = data['total']
    record.breakdown = {
        key: {**{k: v for k, v in results[key].items()}, 'title': ps.TITLES[key], 'weight': data['weights'].get(key.replace('_score', '_weight')),
              'effective_weight': data['effective_weights'].get(key), 'status': ps.status_for(results[key]['score'])}
        for key in ps.SCORE_KEYS
    }
    record.weights_snapshot = {**data['weights'], 'eligibility_threshold': float(settings_obj.eligibility_threshold),
                               'max_bonus_percent': float(settings_obj.max_bonus_percent), 'term_id': data['term_id']}
    record.coaching = data['coaching']
    if notes is not None:
        record.notes = notes
    record.computed_at = now
    record.is_final = end < today
    percent = ps.bonus_for(data['total'], settings_obj.eligibility_threshold, settings_obj.max_bonus_percent) if period_type == 'monthly' else 0
    record.bonus_percent = percent
    record.bonus_amount = round(_base_salary_for(end) * percent / 100) if percent else 0
    record.save()
    if period_type == 'monthly':
        _after_monthly_save(record, just_finished=record.is_final and not was_final, old_amount=old_amount)
    return record


def notify(recipients, title, body):
    try:
        from notifications.models import Notification
        note = Notification.objects.create(title=title, notif_type=Notification.NotifType.GENERAL, body=body)
        note.recipients.set(recipients)
    except Exception:
        logger.exception('performance notification failed')


def _after_monthly_save(record, *, just_finished=False, old_amount=0):
    """هشدار مشمولیت به مدیر و خودِ کارمند؛ تأیید فقط برای همان مبلغی معتبر است که مدیر دیده است."""
    year, month = record.jalali_year_month
    label = f'{PERSIAN_MONTHS[month - 1]} {year}'
    admins = User.objects.filter(role='admin', is_active=True)
    if (record.approved_for_payslip or record.bonus_rejected) and record.bonus_amount != old_amount:
        for payroll in MonthlyPayroll.objects.filter(performance_record=record):
            payroll.bonus_amount = 0
            payroll.performance_record = None
            payroll.save(update_fields=['bonus_amount', 'performance_record', 'updated_at'])
        record.approved_for_payslip = record.bonus_rejected = False
        record.save(update_fields=['approved_for_payslip', 'bonus_rejected', 'updated_at'])
        text = f'امتیاز {label} دوباره محاسبه شد و مبلغ پاداش تغییر کرد؛ تصمیم قبلی باطل شد و تأیید دوباره لازم است.'
        notify(admins, 'تأیید دوبارهٔ پاداش', f'{record.user.get_full_name()}: {text}')
        notify([record.user], 'تغییر پاداش', text)
    if not (record.eligible_for_bonus and record.bonus_amount):
        return
    if record.bonus_alert_sent and not just_finished:
        return
    state = 'ماه تمام شده و منتظر تأیید مدیر است' if record.is_final else 'ماه هنوز تمام نشده و این عدد موقت است'
    amount = f'امتیاز {record.total_score:g}، پاداش {record.bonus_amount:,} تومان؛ {state}.'
    notify(admins, 'کارمند مشمول پاداش عملکرد', f'{record.user.get_full_name()} — {label}: {amount}')
    notify([record.user], 'شما مشمول پاداش عملکرد شده‌اید', f'{label}: {amount}')
    record.bonus_alert_sent = True
    record.save(update_fields=['bonus_alert_sent', 'updated_at'])


def staff_users():
    return User.objects.filter(role__in=STAFF_ROLES, is_active=True).order_by('first_name', 'last_name')


def refresh_user(user, *, today=None, finalize_months=3, now=None):
    """دورهٔ جاری (روز/هفته/ماه) و چند ماهِ تمام‌شدهٔ اخیر را به‌روز می‌کند."""
    now = now or timezone.now()
    today = today or timezone.localdate(now)
    for ptype in ('daily', 'weekly', 'monthly'):
        start, end = period_for(ptype, today)
        refresh_record(user, ptype, start, end, now=now)
    # ماه‌های گذشته: اگر هنوز رکوردی ندارند ساخته و قفل می‌شوند
    anchor = jalali_month_range(today)[0]
    for _ in range(finalize_months):
        prev_day = anchor - dt.timedelta(days=1)
        start, end = jalali_month_range(prev_day)
        anchor = start
        hire = getattr(getattr(user, 'employee_profile', None), 'hire_date', None)
        if hire and end < hire:
            continue
        if not EmployeePerformanceRecord.objects.filter(user=user, period_type='monthly', period_start=start, period_end=end).exists():
            refresh_record(user, 'monthly', start, end, now=now)
    # دوره‌های روزانه/هفتگیِ تمام‌شده که هنوز قفل نشده‌اند (مثلاً دیروز) یک‌بار نهایی می‌شوند
    for record in EmployeePerformanceRecord.objects.filter(user=user, source='auto', is_final=False, period_end__lt=today):
        refresh_record(user, record.period_type, record.period_start, record.period_end, now=now)


def overall_score(records):
    """امتیاز کل = میانگین امتیاز ماه‌های ماهانه."""
    monthly = [r.total_score for r in records if r.period_type == 'monthly']
    return round(sum(monthly) / len(monthly), 2) if monthly else None
