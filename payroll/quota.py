"""
سهمیهٔ روزانهٔ پیگیری‌های ارجاع‌شده.

سهم هر روز = (تعداد ارجاعِ هنوز تماس‌گرفته‌نشده در ابتدای روز) × (ساعت کار آن روز ÷ مجموع ساعت کارِ روزهای باقی‌مانده تا ددلاین)
امتیاز دوره = مجموع (انجام‌شده، حداکثر به اندازهٔ سهم همان روز) ÷ مجموع سهم‌ها × ۱۰۰
"""
import datetime as dt
import math
from collections import Counter

import jdatetime
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from .models import AttendanceLog, FollowupQuotaItem, FollowupRetryItem, LeaveRequest, OfficialHoliday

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
           'جلو یا عقب بودن از برنامه، هر روز کاری ۲ امتیاز مثبت یا منفی (حداکثر ۱۰؛ امتیاز نهایی بین ۰ و ۱۰۰). '
           'هر مورد ارجاعی فقط یک‌بار شمرده می‌شود و تماسِ بی‌پاسخ هم انجام‌شده حساب می‌شود.')


def fa(value):
    return f'{value:g}'.translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹'))


def jalali(day):
    return jdatetime.date.fromgregorian(date=day).strftime('%Y/%m/%d')


def _local(value):
    return timezone.localtime(value).date() if value else None


def _raw_items(user, term):
    """{(kind, id): (تاریخ ایجاد, اولین تماسِ خود کارمند, حل‌شده بدون تماس, اولین تماسِ مدیر)}"""
    from class_management.models import ClassSurveyResponse, DropoutExtractFollowUp, MissedExamFollowup, WeakStudent
    from leads.models import Debtor, EmployeeFollowupDeadlineRule, NewLead, UnregisteredStudent
    out = {}
    managers = set(get_user_model().objects.filter(role='admin').values_list('pk', flat=True))

    def first(values):
        days = [_local(v) for v in values if v]
        return min(days) if days else None

    def mine(row, *names):
        owners = [getattr(row, n + '_id', None) for n in names]
        return all(o is None for o in owners) or user.id in owners

    for r in NewLead.objects.filter(assigned_to=user, term=term, lt_listed_at__isnull=False).prefetch_related('followups'):
        call = first([f.followed_up_at for f in r.followups.all() if f.followed_up_by_id == user.id])
        # تماسِ ثبت‌شده توسط فرد دیگر: نه به حساب این کارمند می‌آید و نه «در انتظار تماس» می‌ماند
        out['level-test-unregistered', r.id] = (_local(r.lt_listed_at), call, call is None and (r.status != 'pending' or bool(r.followups.all())),
                                             first([f.followed_up_at for f in r.followups.all() if f.followed_up_by_id in managers]))
    from leads.class_match import matches_for_pending_leads, only_matching_enabled
    matching = set(matches_for_pending_leads()) if only_matching_enabled() else None
    for r in NewLead.objects.filter(assigned_to=user, lt_listed_at__isnull=True).exclude(status=NewLead.Status.CANCELLED).prefetch_related('followups').order_by('created_at', 'id'):
        calls = [f.followed_up_at for f in r.followups.all() if f.followed_up_by_id == user.id]
        calls = calls or [r.followup1_at, r.followup2_at]
        call = first(calls)
        skipped = call is None and (r.status != 'pending' or bool(r.followups.all()))
        if not skipped and call is None and matching is not None and r.id not in matching:
            skipped = 'hidden'  # فعلاً کلاس مناسب ندارد و به کارمند نشان داده نمی‌شود
        out['waiting-list', r.id] = (_local(getattr(r, 'created_at', None)), call, skipped,
                                  first([f.followed_up_at for f in r.followups.all() if f.followed_up_by_id in managers]))
    from leads.views import _all_terms_debtors_q
    # بدهکاران مثل خودِ صفحهٔ پیگیری: از ابتدا تا ترم انتخابی
    for kind, rows, done_status in (
            ('unregistered', UnregisteredStudent.objects.filter(term=term, assigned_to=user).order_by('created_at', 'id'), 'registered'),
            ('debtors', Debtor.objects.filter(_all_terms_debtors_q(term.pk), assigned_to=user).order_by('created_at', 'id'), 'settled')):
        from class_management.withdrawals import hidden_codes, refunded_codes
        hidden = hidden_codes(term.pk) if kind == 'unregistered' else set()
        refunded = refunded_codes(term.pk) if kind == 'unregistered' else set()
        for r in rows.prefetch_related('followups'):
            if kind == 'unregistered' and r.national_code in refunded:
                continue
            call = first([f.followed_up_at for f in r.followups.all() if f.followed_up_by_id in (user.id, None)])
            moved_down = kind == 'unregistered' and r.followup_category == 'waiting'
            if call is None and getattr(r, 'in_class', False) and r.last_change_at:  # «سر کلاس است» هم رسیدگی است
                call = _local(r.last_change_at)
            if call is None and kind == 'unregistered' and r.national_code in hidden:
                continue  # استردادیِ تماس‌نگرفته در سهمیه نمی‌آید
            out[kind, r.id] = (_local(r.created_at), call,
                              call is None and (r.not_coming or moved_down or r.status == done_status or bool(r.followups.all())),
                              first([f.followed_up_at for f in r.followups.all() if f.followed_up_by_id in managers]))
    from leads.dropout_progress import dropout_followup_ids
    for r in DropoutExtractFollowUp.objects.filter(pk__in=dropout_followup_ids(
            term.pk, {'assigned_to_id': user.id}, exclude_refunded=True)).order_by('updated_at', 'id'):
        call = _local(r.contacted_at) if mine(r, 'updated_by') and (r.contacted or r.no_answer or r.in_class) else None
        boss = _local(r.contacted_at) if r.updated_by_id in managers and (r.contacted or r.no_answer) else None
        out['consecutive-dropouts', r.id] = (None, call, call is None and (r.not_coming or r.contacted or r.no_answer or r.in_class), boss)
    for r in ClassSurveyResponse.objects.filter(Q(survey_list__term=term) | Q(class_slot__term=term), assigned_to=user).select_related('survey_list').distinct().order_by('updated_at', 'id'):
        called = r.completed or r.call_status in ('answered', 'no_answer')
        call = _local(r.contacted_at or r.completed_at) if called and mine(r, 'updated_by') else None
        boss = _local(r.contacted_at or r.completed_at) if called and r.updated_by_id in managers else None
        out['class-survey', r.id] = (_local(getattr(r.survey_list, 'created_at', None)), call, call is None and called, boss)
    for r in MissedExamFollowup.objects.filter(term=term, assigned_to=user).order_by('created_at', 'id'):
        call = _local(r.contacted_at) if (r.completed or r.no_answer) and mine(r, 'completed_by') else None
        boss = _local(r.contacted_at) if (r.completed or r.no_answer) and r.completed_by_id in managers else None
        out['missed-exam', r.id] = (_local(r.created_at), call, call is None and (r.completed or r.no_answer), boss)
    if EmployeeFollowupDeadlineRule.objects.filter(term=term, followup_type='weak-students', assigned_employees=user).exists():
        for r in WeakStudent.objects.filter(term=term).prefetch_related('calls', 'sessions', 'deliveries').order_by('created_at', 'id'):
            call = first([c.called_at for c in r.calls.all() if c.called_by_id == user.id])
            skipped = False
            if call is None:
                if r.removed_at is not None or r.status != 'active' or r.calls.all():
                    skipped = True  # از لیست خارج شده یا همکار/مدیر تماس گرفته
                elif not (any(not s.exercises_done for s in r.sessions.all())
                          or any(d.status == 'not_delivered' for d in r.deliveries.all())):
                    skipped = 'hidden'  # تکلیفِ تحویل‌نشده ندارد؛ تماسی لازم نیست
            out['weak-students', r.id] = (_local(r.created_at), call, skipped,
                                          first([c.called_at for c in r.calls.all() if c.called_by_id in managers]))
    return out


def sync_items(user, term, today, include_manager=False):
    """تاریخ ارجاع و اولین تماس را ثبت می‌کند تا تغییرات بعدی، حساب روزهای گذشته را عوض نکند."""
    raw = _raw_items(user, term)
    saved = {(s.kind, s.item_id): s for s in FollowupQuotaItem.objects.filter(user=user, term=term)}
    from class_management.models import DropoutExtractFollowUp
    from class_management.withdrawals import refunded_codes
    from leads.models import UnregisteredStudent
    refunded = refunded_codes(term.pk)
    excluded = set()
    if refunded:
        excluded.update(('unregistered', pk) for pk in UnregisteredStudent.objects.filter(
            term=term, assigned_to=user, national_code__in=refunded).values_list('pk', flat=True))
        excluded.update(('consecutive-dropouts', pk) for pk in DropoutExtractFollowUp.objects.filter(
            term=term, assigned_to=user, national_code__in=refunded).values_list('pk', flat=True))
    known_kinds = {k for k, _ in saved}
    items, new_rows, by_manager = [], [], []
    for key, (created, called, skipped, boss) in raw.items():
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
        if skipped == 'hidden' and not row.contacted_on and row.assigned_on != today:
            # وقتی دوباره کلاس پیدا شد، از همان روز حساب شود نه عقب‌افتاده
            row.assigned_on = today
            if row.pk:
                row.save(update_fields=['assigned_on'])
        if include_manager and boss and not row.contacted_on:
            by_manager.append((row, boss))
        elif not skipped:
            items.append(row)
    if new_rows:  # یک‌جا نوشته می‌شود تا قفل دیتابیس کوتاه بماند
        FollowupQuotaItem.objects.bulk_create(new_rows, batch_size=200, ignore_conflicts=True)
    # فقط در حافظه (بعد از ذخیره)؛ امتیاز عملکردِ کارمند از تماس مدیر تغییر نمی‌کند
    for row, day in by_manager:
        row.contacted_on = day
        items.append(row)
    items += [row for key, row in saved.items() if key not in raw and key not in excluded and row.contacted_on]
    return items


def _windows(term, user):
    from leads.effective_rules import effective_rules
    out = {}
    for kind, rule in effective_rules(term).items():
        begin, end = rule.resolved_deadline_at(), rule.resolved_deadline_end_at()
        if end:
            begin_day = _local(begin)
            end_day = _local(end)
            single = rule.mode == 'term_session' and begin_day == end_day  # کارِ یک‌جلسه‌ای فقط همان روز
            out[kind] = (begin_day if begin_day and (begin_day < end_day or single) else None, end_day)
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
        # هر روز در یک درخواست هزاران بار پرسیده می‌شود
        memo = self.__dict__.setdefault('_memo', {})
        if day not in memo:
            memo[day] = self._info(day)
        return memo[day]

    def _info(self, day):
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


def schedule_balance(items, kinds, windows, paused, shifts, asof):
    """فاصله از برنامهٔ یکنواخت تا ددلاین: (نفر، روز کاری، امتیاز مثبت/منفی).

    انتظار تا پایان روز قبل حساب می‌شود؛ هر روز جلو/عقب ۲ امتیاز و حداکثر ۱۰.
    """
    people_total, weighted_days, weight = 0, 0.0, 0
    for kind in kinds:
        window = windows.get(kind)
        rows = [i for i in items if i.kind == kind]
        if not rows or not window or kind in paused or not hasattr(shifts, 'info'):
            continue
        begin, deadline = window
        expected, working = 0.0, set()
        for item in rows:
            start = max(begin or item.assigned_on, item.assigned_on)
            total = elapsed = 0.0
            day = start
            while day <= deadline:
                hours = shifts.info(day)[0]
                total += hours
                if hours > 0:
                    working.add(day)
                if day < asof:
                    elapsed += hours
                day += dt.timedelta(days=1)
            if total:
                expected += elapsed / total
            elif asof > deadline:
                expected += 1
        actual = sum(1 for i in rows if i.contacted_on and i.contacted_on <= asof)
        # زودتر از برنامه: مازاد بر انتظار؛ عقب‌تر: کمتر از انتظارِ تا دیروز
        diff = math.floor(actual - expected + 1e-9) if actual >= expected else -math.floor(expected - actual + 1e-9)
        per_day = len(rows) / max(1, len(working))
        people_total += diff
        weighted_days += diff / per_day * len(rows)
        weight += len(rows)
    days = round(weighted_days / weight, 1) if weight else 0.0
    return people_total, days, max(-10, min(10, round(days * 2)))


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


def _survey_row_keys(ids):
    """شناسهٔ ردیف نظرسنجی به همان شکلی که در صفحه دیده می‌شود: «لیست:دانش‌آموز:کلاس»."""
    from class_management.models import ClassSurveyResponse
    return {pk: f'{lst}:{student}:{slot}' for pk, lst, student, slot in ClassSurveyResponse.objects.filter(pk__in=ids)
            .values_list('pk', 'survey_list_id', 'student_id', 'class_slot_id')}


RETRY_DAYS = 2  # «پاسخگو نبود»ها حداکثر در این تعداد روز کاری دوباره پیگیری می‌شوند


def _last_calls(kind, ids):
    """{id: زمان آخرین تماس/نتیجهٔ ثبت‌شده} — برای تشخیص تماس مجدد."""
    from django.db.models import Max
    from class_management.models import (ClassSurveyResponse, DropoutExtractFollowUp, MissedExamFollowup, WeakStudent)
    from leads.models import Debtor, NewLead, UnregisteredStudent
    model, field = {
        'waiting-list': (NewLead, 'followups__followed_up_at'), 'level-test-unregistered': (NewLead, 'followups__followed_up_at'),
        'unregistered': (UnregisteredStudent, 'followups__followed_up_at'), 'debtors': (Debtor, 'followups__followed_up_at'),
        'consecutive-dropouts': (DropoutExtractFollowUp, 'contacted_at'), 'class-survey': (ClassSurveyResponse, 'contacted_at'),
        'missed-exam': (MissedExamFollowup, 'contacted_at'), 'weak-students': (WeakStudent, 'calls__called_at'),
    }[kind]
    return dict(model.objects.filter(pk__in=ids).annotate(last=Max(field)).values_list('pk', 'last'))


def _retry_plan(user, term, kind, rows, no_answer, shifts, today):
    """برنامهٔ دور دوم؛ خروجی None یا {pending, done_today, quota, due}.

    no_answer: شناسهٔ همهٔ «پاسخگو نبود»های فعلی این عنوان. هر مورد فقط یک دور مجدد دارد.
    """
    saved = {r.item_id: r for r in FollowupRetryItem.objects.filter(user=user, term=term, kind=kind)}
    fresh = [i.item_id for i in rows if i.item_id in no_answer and i.item_id not in saved]
    if fresh:
        day, working = today, []
        for _ in range(60):
            if shifts.info(day)[0] > 0:
                working.append(day)
                if len(working) == RETRY_DAYS:
                    break
            day += dt.timedelta(days=1)
        due = working[-1] if working else today
        FollowupRetryItem.objects.bulk_create(
            [FollowupRetryItem(user=user, term=term, kind=kind, item_id=pk, due_on=due) for pk in fresh], ignore_conflicts=True)
        saved = {r.item_id: r for r in FollowupRetryItem.objects.filter(user=user, term=term, kind=kind)}
    if not saved:
        return None
    ordered_ids = [i.item_id for i in rows]
    mine = set(ordered_ids)
    open_rows = [saved[pk] for pk in ordered_ids if pk in saved and not saved[pk].done_on]
    calls = _last_calls(kind, [r.item_id for r in open_rows]) if open_rows else {}
    for r in open_rows:
        called = calls.get(r.item_id)
        # تماسِ تازه ثبت شده، یا دیگر «پاسخگو نبود» نیست
        if r.item_id not in no_answer or (called and r.created_at and called > r.created_at):
            r.done_on = today
            r.save(update_fields=['done_on'])
    pending = [saved[pk] for pk in ordered_ids if pk in saved and not saved[pk].done_on]
    done_today = [saved[pk] for pk in ordered_ids if pk in saved and saved[pk].done_on == today]
    if not pending and not done_today:
        return None
    pool = pending + done_today
    hours = shifts.info(today)[0]
    quota, due = 0, max(r.due_on for r in pool)
    for end in sorted({r.due_on for r in pool}):
        count = sum(1 for r in pool if r.due_on == end)
        if today >= end:
            quota += count
        elif hours > 0:
            ahead, d = 0.0, today
            while d <= end:
                ahead += shifts.info(d)[0]
                d += dt.timedelta(days=1)
            quota += min(count, math.ceil(count * hours / ahead - 1e-9))
    return {'pending': [r.item_id for r in pending], 'done_today': [r.item_id for r in done_today], 'quota': quota, 'due': due}


def today_quota(users, term, settings_obj, today):
    """سهمیهٔ امروز هر عنوان: {kind: {quota, done, employees: [...]}}"""
    out = {}
    windows, paused = _windows(term, None), _paused(term)
    from leads.followup_outcomes import BUILDERS, NO_ANSWER
    silent = {}

    def no_answer_ids(kind):
        if kind not in silent:
            silent[kind] = {r['id'] for r in BUILDERS[kind](kind, term) if r['state'] == NO_ANSWER}
        return silent[kind]

    for user in users:
        items = sync_items(user, term, today, include_manager=True)
        if not items:
            continue
        ends = [w[1] for w in windows.values()] + [today]
        shifts = Shifts(user, settings_obj, min([i.assigned_on for i in items] + [today]), max(ends) + dt.timedelta(days=30))
        hours, shift = shifts.info(today)
        for kind in KINDS:
            rows = [i for i in items if i.kind == kind]
            if not rows:
                continue
            left = sum(1 for i in rows if not i.contacted_on)
            done = sum(1 for i in rows if i.contacted_on == today)
            quota, note = 0, ''
            detail = {}
            ahead_full, ahead_partial = [], None
            window = windows.get(kind)
            if kind in paused:
                note = 'موقتاً غیرفعال است'
            elif not window:
                note = 'ددلاین تعریف نشده'
            elif window[0] and today < window[0]:
                note = f'شروع از {jalali(window[0])}'
            elif today > window[1] and term.term_number == 8 and term.end_date and today > term.end_date + dt.timedelta(days=5):
                note = 'تعطیلات نوروز؛ تا شروع ترم بعد ددلاینی نیست'
            elif today > window[1]:
                # مهلت تمام شده: همهٔ مانده‌ها سهم همین امروز است
                quota = left + done
                note = f'ددلاین {jalali(window[1])} گذشته؛ {fa(left)} نفر باقی مانده' if left else ''
            elif hours <= 0:
                note = f'امروز {shift}'
            else:
                line = [r for r in plan(items, kind, window, shifts, today, today) if r['date'] == today]
                quota = line[0]['quota'] if line else 0
                if line:
                    start = max(window[0] or min(i.assigned_on for i in rows), min(i.assigned_on for i in rows))
                    span = [start + dt.timedelta(days=i) for i in range((window[1] - start).days + 1)]
                    total_hours = sum(shifts.info(d)[0] for d in span)
                    # سهم عادی: اگر از روز اول طبق برنامه پیش رفته بود
                    base = math.ceil(len(rows) * hours / total_hours - 1e-9) if total_hours else quota
                    # عقب‌ماندگی روزهای قبل کامل به امروز اضافه می‌شود؛ جلو بودن روی روزهای باقی‌مانده پخش می‌ماند
                    expected = 0.0
                    for item in rows:
                        first = max(window[0] or item.assigned_on, item.assigned_on)
                        hrs = [(d, shifts.info(d)[0]) for d in (first + dt.timedelta(days=i) for i in range((window[1] - first).days + 1))]
                        whole = sum(h for _d, h in hrs)
                        if whole:
                            expected += sum(h for d, h in hrs if d <= today) / whole
                    due = math.ceil(expected - 1e-9) - sum(1 for i in rows if i.contacted_on and i.contacted_on < today)
                    quota = min(line[0]['remaining'], max(quota, due))
                    ahead_full, ahead_partial = [], None
                    if line[0]['done'] > quota:
                        ahead_full, ahead_partial = covered_ahead(line[0]['remaining'], quota, line[0]['done'], window[1], shifts, today)
                    detail = {'deadline': jalali(window[1]), 'base': base, 'remaining': line[0]['remaining'],
                              'days_left': sum(1 for d in span if d >= today and shifts.info(d)[0] > 0)}
                if line and line[0]['done'] > quota:
                    ahead_full, ahead_partial = covered_ahead(line[0]['remaining'], quota, line[0]['done'], window[1], shifts, today)
            entry = out.setdefault(kind, {'quota': 0, 'done': 0, 'employees': []})
            entry['quota'] += quota
            entry['done'] += done
            people, days, points = schedule_balance(items, (kind,), windows, paused, shifts, today)
            ids = {'pending_ids': [i.item_id for i in rows if not i.contacted_on],
                   'done_ids': [i.item_id for i in rows if i.contacted_on == today]}
            # لیست اصلی تمام شده: نوبت «پاسخگو نبود»هاست
            retry = None if left or kind in paused else _retry_plan(user, term, kind, rows, no_answer_ids(kind), shifts, today)
            if retry:
                main_done, waiting = ids['done_ids'], len(retry['pending'])
                ids = {'pending_ids': retry['pending'], 'done_ids': list(dict.fromkeys(main_done + retry['done_today']))}
                extra_quota, extra_done = retry['quota'], len(retry['done_today'])
                entry['quota'] += done + extra_quota - quota
                entry['done'] += extra_done
                quota, done = done + extra_quota, done + extra_done
                note = (f'دور دوم «پاسخگو نبود»: {fa(waiting)} نفر باقی مانده، مهلت {jalali(retry["due"])}'
                        if waiting else 'دور دوم «پاسخگو نبود» هم تمام شد')
            if kind == 'class-survey':
                keys = _survey_row_keys(ids['pending_ids'] + ids['done_ids'])
                ids = {name: [keys[pk] for pk in values if pk in keys] for name, values in ids.items()}
            if retry:
                detail = {}
            second = {'due': retry['due'].isoformat(), 'due_jalali': jalali(retry['due']), 'left': len(retry['pending'])} if retry else None
            entry['employees'].append({**ids, **detail, 'retry': second, 'called': sum(1 for i in rows if i.contacted_on), 'balance_people': people, 'balance_days': days, 'balance_points': points, 'id': user.id, 'name': user.get_full_name() or user.username, 'quota': quota,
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
        people, days, points = schedule_balance(items, kinds, windows, paused, shifts, min(today, end))
        if points:
            side = 'جلوتر' if points > 0 else 'عقب‌تر'
            advice.insert(0, f'{fa(abs(days))} روز کاری {side} از برنامه ({fa(abs(people))} نفر): {fa(abs(points))} امتیاز {"مثبت" if points > 0 else "منفی"}.')
        results[group] = {'applicable': True, 'score': round(max(0, min(100, done * 100 / quota + points)), 2), 'formula': FORMULA, 'reason': '',
                          'metrics': {'quota_total': quota, 'quota_done': done, 'report': report,
                                      'schedule_people': people, 'schedule_days': days, 'schedule_points': points}, 'advice': advice[:8]}
    return results
