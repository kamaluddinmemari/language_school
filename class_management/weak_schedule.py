"""زمان‌بندی تکالیف دانش‌آموزان ضعیف: ترم هدف، تاریخ جلسه‌ها، مهلت تحویل به کانتر و وضعیت تحویل جلسهٔ جاری."""
from datetime import timedelta

from django.utils import timezone

from .models import ClassSlotEnrollment, Term
from .weak_plan import next_level_code


def jal(d):
    import jdatetime
    return jdatetime.date.fromgregorian(date=d).strftime('%Y/%m/%d') if d else ''


def jal_dt(dt):
    import jdatetime
    if not dt:
        return ''
    local = timezone.localtime(dt)
    return jdatetime.datetime.fromgregorian(datetime=local).strftime('%Y/%m/%d - %H:%M')


def plan_target(w, count, memo=None):
    """برنامه همیشه برای ترم بعد از ترمِ ثبت‌شدهٔ دانش‌آموز ساخته می‌شود.
    سطح از ثبت‌نام همان ترم خوانده می‌شود؛ اگر هنوز ثبت‌نام نشده باشد سطح بعدیِ فرد ملاک است."""
    from .attendance import session_dates_for_slot
    memo = memo if memo is not None else {}
    today = timezone.localdate()
    term_key = ('next_term', w.term_id)
    if term_key not in memo:
        memo[term_key] = Term.objects.filter(start_date__gt=w.term.start_date).order_by('start_date', 'id').first()
    term = memo[term_key] or w.term
    next_term_defined = term.pk != w.term_id
    enrollment = ClassSlotEnrollment.objects.filter(
        student_id=w.student_id, class_slot__term=term,
    ).select_related('class_slot').order_by('is_carryover', '-carryover_confirmed', 'id').first()
    if next_term_defined and enrollment and enrollment.class_slot.assigned_level:
        slot, level, basis = enrollment.class_slot, enrollment.class_slot.assigned_level, 'ثبت‌نام او در ترم بعد'
    else:
        level = next_level_code(w.level)
        slot = (term.class_slots.filter(assigned_level=level).order_by('id').first() or term.class_slots.order_by('id').first()) if next_term_defined else None
        basis = 'سطح بعدیِ او (هنوز در ترم بعد ثبت‌نام نشده)' if next_term_defined else 'سطح بعدیِ او (ترم بعد هنوز تعریف نشده)'
    key = (slot.pk if slot else None, term.pk, count)
    if key in memo:
        dates = memo[key]
    else:
        try:
            dates = list(session_dates_for_slot(slot, session_count=count)) if slot else []
        except Exception:
            dates = []
        start = term.start_date if next_term_defined else (w.term.end_date + timedelta(days=7) if w.term.end_date else today + timedelta(days=7))
        if len(dates) < count:  # تقویم ناقص: هفتگی از تاریخ شروع ترم
            base = dates[-1] + timedelta(days=7) if dates else start
            dates += [base + timedelta(days=7 * i) for i in range(count - len(dates))]
        memo[key] = dates
    due = [dates[i + 1] if i + 1 < count else dates[i] + timedelta(days=7) for i in range(count)]
    term_title = term.title if next_term_defined else f'پس از {w.term.title} (ترم بعد هنوز تعریف نشده)'
    planned_start = term.start_date if next_term_defined else (w.term.end_date + timedelta(days=7) if w.term.end_date else today + timedelta(days=7))
    return {'level': level, 'term_title': term_title, 'basis': basis, 'term_start': jal(planned_start),
            'dates': [jal(d) for d in dates[:count]], 'due': [jal(d) for d in due],
            'raw_dates': dates[:count], 'raw_due': due}


def delivery_info(w, memo=None):
    """وضعیت تحویل جلسه‌ای که مهلتش به امروز رسیده/گذشته (آخرین مهلت سررسیدشده). با رسیدن مهلت جلسهٔ بعد خودبه‌خود ریست می‌شود."""
    count = w.plan_sessions if w.plan_sessions in (8, 15) else 15
    target = plan_target(w, count, memo)
    today = timezone.localdate()
    idx = None
    for i, d in enumerate(target['raw_due']):
        if d <= today:
            idx = i
    if idx is None:
        return None
    due_date = target['raw_due'][idx]
    if due_date < today - timedelta(days=int(7 * 2)) and idx == count - 1:
        return None  # برنامه تمام شده است
    session_no = idx + 1
    rec = next((d for d in w.deliveries.all() if d.session_no == session_no), None)
    calls = [c for c in w.calls.all() if c.session_no == session_no]
    return {
        'session_no': session_no, 'due_date': target['due'][idx], 'is_due_today': due_date == today,
        'is_overdue': due_date < today and not rec, 'status': rec.status if rec else '',
        'calls': [{'at': jal_dt(c.called_at), 'by': c.called_by.get_full_name().strip() if c.called_by_id else ''} for c in calls],
    }


def delivery_stats(w):
    rows = list(w.deliveries.all())
    delivered = sum(1 for r in rows if r.status == 'delivered')
    missed = sum(1 for r in rows if r.status == 'not_delivered')
    total = delivered + missed
    return {'delivered': delivered, 'not_delivered': missed, 'percent': round(delivered * 100 / total) if total else None,
            'history': [{'session_no': r.session_no, 'status': r.status} for r in sorted(rows, key=lambda r: r.session_no)]}
