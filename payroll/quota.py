"""
سهمیهٔ روزانهٔ پیگیری‌های ارجاع‌شده.

سهم هر روز = (تعداد ارجاعِ هنوز تماس‌گرفته‌نشده در ابتدای روز) × (ساعت کار آن روز ÷ مجموع ساعت کارِ روزهای باقی‌مانده تا ددلاین)
امتیاز دوره = مجموع (انجام‌شده، حداکثر به اندازهٔ سهم همان روز) ÷ مجموع سهم‌ها × ۱۰۰
"""
import datetime as dt
import math
from collections import Counter

import jdatetime
from django.db.models import Q
from django.utils import timezone

from .models import AttendanceLog, FollowupQuotaItem, LeaveRequest, OfficialHoliday

MORNING_HOURS, EVENING_HOURS = 3.0, 5.0
KINDS = {
    'waiting-list': 'لیست انتظار', 'unregistered': 'ثبت‌نام‌نشده‌ها', 'debtors': 'بدهکاران',
    'consecutive-dropouts': 'ریزشی‌ها', 'class-survey': 'نظرسنجی کلاس‌ها',
    'missed-exam': 'امتحان‌نداده‌ها', 'weak-students': 'دانش‌آموزان ضعیف',
    'level-test-unregistered': 'تعیین‌سطحی‌های ثبت‌نام‌نکرده',
}
GROUPS = {
    'progress': ('waiting-list', 'class-survey', 'missed-exam', 'weak-students'),
    'dropout': ('consecutive-dropouts',),
    'unreg': ('unregistered', 'debtors', 'level-test-unregistered'),
}
FORMULA = ('سهم هر روز = ارجاع‌های باقی‌مانده × ساعت کار آن روز ÷ ساعت کار روزهای باقی‌مانده تا ددلاین '
           '(شیفت صبح ۳ و عصر ۵ ساعت). امتیاز = تماس‌های انجام‌شده (هر روز حداکثر به اندازهٔ سهم) ÷ مجموع سهم‌ها × ۱۰۰. '
           'در دورهٔ جاریِ روزانه، هفتگی و ماهانه، پیشرفت امروز تا لحظهٔ گزارش هم محاسبه می‌شود. تماسِ مازاد با کم‌کردن موارد باقی‌مانده، سهم روزهای کاری بعد را پوشش می‌دهد؛ '
           'هر مورد ارجاعی فقط یک‌بار شمرده می‌شود و تماسِ بی‌پاسخ هم انجام‌شده حساب می‌شود.')


def fa(value):
    return f'{value:g}'.translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹'))


def jalali(day):
    return jdatetime.date.fromgregorian(date=day).strftime('%Y/%m/%d')


def _local(value):
    return timezone.localtime(value).date() if value else None


def _raw_items(user, term):
    """{(kind, id): (تاریخ ایجاد, تاریخ اولین تماسِ خود کارمند, حل‌شده بدون تماس)}"""
    from class_management.models import ClassSurveyResponse, DropoutExtractFollowUp, MissedExamFollowup, WeakStudent
    from leads.models import Debtor, EmployeeFollowupDeadlineRule, NewLead, UnregisteredStudent
    out = {}

    def first(values):
        days = [_local(v) for v in values if v]
        return min(days) if days else None

    def mine(row, *names):
        owners = [getattr(row, n + '_id', None) for n in names]
        return all(o is None for o in owners) or user.id in owners

    for r in NewLead.objects.filter(assigned_to=user, term=term, lt_listed_at__isnull=False).prefetch_related('followups'):
        call = first([f.followed_up_at for f in r.followups.all() if f.followed_up_by_id == user.id])
        out['level-test-unregistered', r.id] = (_local(r.lt_listed_at), call, call is None and r.status != 'pending')
    for r in NewLead.objects.filter(assigned_to=user, lt_listed_at__isnull=True).exclude(status=NewLead.Status.CANCELLED).prefetch_related('followups'):
        calls = [f.followed_up_at for f in r.followups.all() if f.followed_up_by_id == user.id]
        calls = calls or [r.followup1_at, r.followup2_at]
        out['waiting-list', r.id] = (_local(getattr(r, 'created_at', None)), first(calls), False)
    for kind, model, done_status in (('unregistered', UnregisteredStudent, 'registered'), ('debtors', Debtor, 'settled')):
        for r in model.objects.filter(term=term, assigned_to=user).prefetch_related('followups'):
            call = first([f.followed_up_at for f in r.followups.all() if f.followed_up_by_id in (user.id, None)])
            out[kind, r.id] = (_local(r.created_at), call, call is None and (r.not_coming or r.status == done_status))
    for r in DropoutExtractFollowUp.objects.filter(term=term, assigned_to=user):
        call = _local(r.contacted_at) if mine(r, 'updated_by') and (r.contacted or r.no_answer) else None
        out['consecutive-dropouts', r.id] = (None, call, call is None and r.not_coming)
    for r in ClassSurveyResponse.objects.filter(Q(survey_list__term=term) | Q(class_slot__term=term), assigned_to=user).select_related('survey_list').distinct():
        called = r.completed or r.call_status == 'no_answer'
        call = _local(r.contacted_at or r.completed_at) if called and mine(r, 'updated_by') else None
        out['class-survey', r.id] = (_local(getattr(r.survey_list, 'created_at', None)), call, False)
    for r in MissedExamFollowup.objects.filter(term=term, assigned_to=user):
        call = _local(r.contacted_at) if (r.completed or r.no_answer) and mine(r, 'completed_by') else None
        out['missed-exam', r.id] = (_local(r.created_at), call, False)
    if EmployeeFollowupDeadlineRule.objects.filter(term=term, followup_type='weak-students', assigned_employees=user).exists():
        for r in WeakStudent.objects.filter(term=term).prefetch_related('calls'):
            call = first([c.called_at for c in r.calls.all() if c.called_by_id == user.id])
            out['weak-students', r.id] = (_local(r.created_at), call, call is None and r.removed_at is not None)
    return out


def sync_items(user, term, today):
    """تاریخ ارجاع و اولین تماس را ثبت می‌کند تا تغییرات بعدی، حساب روزهای گذشته را عوض نکند."""
    raw = _raw_items(user, term)
    saved = {(s.kind, s.item_id): s for s in FollowupQuotaItem.objects.filter(user=user, term=term)}
    known_kinds = {k for k, _ in saved}
    items, new_rows = [], []
    for key, (created, called, skipped) in raw.items():
        row = saved.get(key)
        if row is None:
            # اولین همگام‌سازیِ هر عنوان: تاریخ ایجاد؛ ارجاع‌های بعدی: از روزی که دیده شده‌اند
            assigned = (created if key[0] not in known_kinds else today) or term.start_date
            row = FollowupQuotaItem(user=user, term=term, kind=key[0], item_id=key[1],
                                    assigned_on=min(assigned, called or assigned), contacted_on=called)
            new_rows.append(row)
        elif called and not row.contacted_on:
            row.contacted_on = called
            row.save(update_fields=['contacted_on'])
        if not skipped:
            items.append(row)
    if new_rows:  # یک‌جا نوشته می‌شود تا قفل دیتابیس کوتاه بماند
        FollowupQuotaItem.objects.bulk_create(new_rows, batch_size=200, ignore_conflicts=True)
    items += [row for key, row in saved.items() if key not in raw and row.contacted_on]
    return items


def _windows(term, user):
    from leads.models import EmployeeFollowupDeadlineRule
    out = {}
    for rule in EmployeeFollowupDeadlineRule.objects.filter(term=term, enabled=True).order_by('is_recurring'):
        kind = rule.followup_type
        if kind in out:
            continue
        begin, end = rule.resolved_deadline_at(), rule.resolved_deadline_end_at()
        if end:
            begin_day = _local(begin)
            end_day = _local(end)
            out[kind] = (begin_day if begin_day and begin_day < end_day else None, end_day)
    return out


class Shifts:
    """ساعت کار هر روز: از ساعت ورود؛ اگر ثبتی نباشد، شیفت معمولِ کارمند."""

    def __init__(self, user, settings_obj, start, end):
        self.off = settings_obj.off_weekdays
        self.holidays = set(OfficialHoliday.objects.filter(is_active=True, date__range=(start, end)).values_list('date', flat=True))
        self.seen = {}
        for log in AttendanceLog.objects.filter(user=user, date__range=(start - dt.timedelta(days=45), end), check_in__isnull=False):
            came = timezone.localtime(log.check_in).hour
            left = timezone.localtime(log.check_out).hour if log.check_out else came
            parts = self.seen.setdefault(log.date, set())
            if came < 12:
                parts.add('m')
                if left >= 16:
                    parts.add('e')
            else:
                parts.add('e')
        weekday_counts = {}
        for logged_day, parts in self.seen.items():
            weekday_counts.setdefault(logged_day.weekday(), Counter())[frozenset(parts)] += 1
        self.usual_by_weekday = {weekday: counts.most_common(1)[0][0] for weekday, counts in weekday_counts.items()}
        common = Counter(frozenset(v) for v in self.seen.values()).most_common(1)
        self.usual = common[0][0] if common else None
        self.leave = {}
        for req in LeaveRequest.objects.filter(user=user, status='approved', start_date__lte=end).filter(
                Q(end_date__gte=start) | Q(end_date__isnull=True, start_date__gte=start)):
            day = max(start, req.start_date)
            while day <= min(end, req.end_date or req.start_date):
                self.leave[day] = None if req.leave_type == 'daily' else float(req.credited_hours_for_date(day))
                day += dt.timedelta(days=1)

    def info(self, day):
        if day in self.leave and self.leave[day] is None:
            return 0.0, 'مرخصی'
        if (day.weekday() in self.off or day in self.holidays) and day not in self.seen:
            return 0.0, 'تعطیل'
        parts = self.seen.get(day)
        shift_basis = ''
        if parts is None:
            parts = self.usual_by_weekday.get(day.weekday())
            if parts:
                shift_basis = ' (بر اساس شیفت معمولِ همین روز هفته)'
            else:
                parts = self.usual
                if parts:
                    shift_basis = ' (بر اساس شیفت معمول)'
        if not parts:
            hours, label = (MORNING_HOURS + EVENING_HOURS) / 2, 'شیفت نامشخص'
        else:
            hours = (MORNING_HOURS if 'm' in parts else 0) + (EVENING_HOURS if 'e' in parts else 0)
            label = 'تمام‌وقت' if len(parts) == 2 else ('صبح' if 'm' in parts else 'عصر')
            label += shift_basis
        return max(0.0, hours - self.leave.get(day, 0.0)), label


def plan(items, kind, window, shifts, until, today):
    """برنامهٔ روزبه‌روز یک عنوان؛ خروجی: فهرست روزها تا `until`."""
    begin, deadline = window
    rows = [i for i in items if i.kind == kind]
    if not rows:
        return []
    day = max(begin or min(i.assigned_on for i in rows), min(i.assigned_on for i in rows))
    out = []
    while day <= min(until, deadline, today):
        hours, shift = shifts.info(day)
        pool = [i for i in rows if i.assigned_on <= day and (not i.contacted_on or i.contacted_on >= day)]
        if hours > 0 and pool:
            ahead, d = 0.0, day
            while d <= deadline:
                ahead += shifts.info(d)[0]
                d += dt.timedelta(days=1)
            quota = min(len(pool), math.ceil(len(pool) * hours / ahead - 1e-9))
            done = sum(1 for i in pool if i.contacted_on == day)
            out.append({'date': day, 'kind': kind, 'shift': shift, 'hours': hours, 'total': sum(1 for i in rows if i.assigned_on <= day),
                        'remaining': len(pool), 'quota': quota, 'done': done, 'deadline': deadline})
        day += dt.timedelta(days=1)
    return out


def _paused(term):
    from leads.models import EmployeeFollowupPause
    return {p.followup_type: _local(p.paused_at) for p in EmployeeFollowupPause.objects.filter(term=term)}


def covered_ahead(left_start, today_quota_count, done, deadline, shifts, today):
    """مازادِ انجام‌شدهٔ امروز، سهمیهٔ کدام روزهای بعد را پوشش داده است."""
    surplus = done - today_quota_count
    remaining = left_start - today_quota_count
    day, full, partial = today + dt.timedelta(days=1), [], None
    while surplus > 0 and remaining > 0 and day <= deadline:
        hours = shifts.info(day)[0]
        if hours > 0:
            ahead, d = 0.0, day
            while d <= deadline:
                ahead += shifts.info(d)[0]
                d += dt.timedelta(days=1)
            share = min(remaining, math.ceil(remaining * hours / ahead - 1e-9))
            if surplus >= share:
                full.append(jalali(day))
            else:
                partial = {'date': jalali(day), 'done': surplus, 'quota': share}
            surplus -= share
            remaining -= share
        day += dt.timedelta(days=1)
    return full, partial


def today_quota(users, term, settings_obj, today):
    """سهمیهٔ امروز هر عنوان: {kind: {quota, done, employees: [...]}}"""
    out = {}
    windows, paused = _windows(term, None), _paused(term)
    for user in users:
        items = sync_items(user, term, today)
        if not items:
            continue
        ends = [w[1] for w in windows.values()] + [today]
        shifts = Shifts(user, settings_obj, min([i.assigned_on for i in items] + [today]), max(ends))
        hours, shift = shifts.info(today)
        for kind in KINDS:
            rows = [i for i in items if i.kind == kind]
            if not rows:
                continue
            left = sum(1 for i in rows if not i.contacted_on)
            done = sum(1 for i in rows if i.contacted_on == today)
            quota, note = 0, ''
            ahead_full, ahead_partial = [], None
            window = windows.get(kind)
            if kind in paused:
                note = 'موقتاً غیرفعال است'
            elif not window:
                note = 'ددلاین تعریف نشده'
            elif window[0] and today < window[0]:
                note = f'شروع از {jalali(window[0])}'
            elif today > window[1]:
                note = f'ددلاین {jalali(window[1])} گذشته؛ {fa(left)} نفر باقی مانده' if left else ''
            elif hours <= 0:
                note = f'امروز {shift}'
            else:
                line = [r for r in plan(items, kind, window, shifts, today, today) if r['date'] == today]
                quota = line[0]['quota'] if line else 0
                if line and line[0]['done'] > quota:
                    ahead_full, ahead_partial = covered_ahead(line[0]['remaining'], quota, line[0]['done'], window[1], shifts, today)
            entry = out.setdefault(kind, {'quota': 0, 'done': 0, 'employees': []})
            entry['quota'] += quota
            entry['done'] += done
            entry['employees'].append({'id': user.id, 'name': user.get_full_name() or user.username, 'quota': quota,
                                       'done': done, 'left': left, 'shift': shift, 'note': note,
                                       'met': quota > 0 and done >= quota,
                                       'ahead_days': ahead_full, 'ahead_partial': ahead_partial})
    return out


def collect(user, term, start, end, settings_obj, today):
    """سه معیار پیگیری برای یک دوره: {'progress': result, 'dropout': result, 'unreg': result}"""
    def na(reason):
        return {'applicable': False, 'score': None, 'formula': FORMULA, 'metrics': {}, 'advice': [], 'reason': reason}

    if not term:
        return {g: na('ترم جاری تعریف نشده است') for g in GROUPS}
    items = sync_items(user, term, today)
    windows, paused = _windows(term, user), _paused(term)
    last = max([w[1] for w in windows.values()], default=end)
    shifts = Shifts(user, settings_obj, min([i.assigned_on for i in items] + [start]), max(last, end))
    results = {}
    for group, kinds in GROUPS.items():
        lines, missing = [], []
        for kind in kinds:
            if any(i.kind == kind for i in items):
                if kind not in windows:
                    missing.append(KINDS[kind])
                    continue
                lines += [r for r in plan(items, kind, windows[kind], shifts, end, today)
                          if r['date'] >= start and (kind not in paused or r['date'] < paused[kind])]
        note = f'برای «{"، ".join(missing)}» ددلاین تعریف نشده و در امتیاز نیامده است.' if missing else ''
        # پیشرفت امروز در هر سه دورهٔ باز (روزانه، هفتگی و ماهانه) تا همین لحظه محاسبه می‌شود.
        scored = lines
        quota = sum(r['quota'] for r in scored)
        done = sum(min(r['done'], r['quota']) for r in scored)
        if not quota:
            results[group] = na(note or 'در این دوره سهمیهٔ تماسی برای این کارمند نبوده است')
            continue
        report, advice = [], [note] if note else []
        for r in sorted(lines, key=lambda x: (x['date'], x['kind'])):
            text = (f'{KINDS[r["kind"]]}: کل ارجاع {fa(r["total"])} نفر، باقی‌ماندهٔ اول روز {fa(r["remaining"])} نفر، '
                    f'ددلاین {jalali(r["deadline"])}. سهم این روز ({r["shift"]}، {fa(r["hours"])} ساعت) {fa(r["quota"])} تماس بود و '
                    f'{fa(r["done"])} تماس انجام شد ({fa(min(100, round(r["done"] * 100 / r["quota"])))}٪).')
            report.append({'date': r['date'].isoformat(), 'date_jalali': jalali(r['date']), 'quota': r['quota'], 'done': r['done'], 'text': text})
            if r['done'] < r['quota'] and r in scored:
                advice.append(f'{jalali(r["date"])} — {KINDS[r["kind"]]}: باید با {fa(r["quota"])} نفر تماس می‌گرفتید، '
                              f'{fa(r["done"])} تماس ثبت شد ({fa(r["quota"] - r["done"])} کمتر).')
        results[group] = {'applicable': True, 'score': round(done * 100 / quota, 2), 'formula': FORMULA, 'reason': '',
                          'metrics': {'quota_total': quota, 'quota_done': done, 'report': report}, 'advice': advice[:8]}
    return results
