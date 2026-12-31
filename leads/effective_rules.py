"""ددلاینِ مؤثر هر عنوان در یک ترم — همان چیزی که نمودار نشان می‌دهد؛ مبنای سهمیه و پاداش."""
import copy

from django.utils import timezone


def one_off_finished(one_off, fallback, now=None):
    """تکی الان فعال نیست و دوره‌ای باید برقرار باشد:
    یا تکی تمام شده و دوره‌ای هنوز ادامه دارد، یا تکی هنوز شروع نشده و دوره‌ای همین حالا در جریان است."""
    if not one_off or not fallback or not fallback.enabled:
        return False
    end, other = one_off.resolved_deadline_end_at(), fallback.resolved_deadline_end_at()
    if not end or not other:
        return False
    now = now or timezone.now()
    if end < now:
        return other > end
    begin, started = one_off.resolved_deadline_at(), fallback.resolved_deadline_at()
    return bool(begin and started and timezone.localdate(begin) > timezone.localdate(now)
                and started <= now <= other)


def effective_rules(term):
    """تکیِ همان ترم، بعد دوره‌ایِ همان ترم، بعد دوره‌ایِ هفته/جلسه‌ایِ ترم‌های قبل."""
    from .models import EmployeeFollowupDeadlineRule as Rule
    out = {}
    for rule in Rule.objects.filter(term=term, enabled=True).order_by('is_recurring'):
        out.setdefault(rule.followup_type, rule)
    # تاریخ ثابتِ ترم قبل برای این ترم معنا ندارد؛ فقط الگوی هفته/جلسه به ارث می‌رسد
    own = {r.followup_type: r for r in Rule.objects.filter(term=term, enabled=True, is_recurring=True)}
    seen = set()
    for kind, rule in own.items():
        seen.add(kind)
        if not out[kind].is_recurring and one_off_finished(out[kind], rule):
            out[kind] = rule
    for source in Rule.objects.filter(
        is_recurring=True, enabled=True, term__start_date__lt=term.start_date,
    ).exclude(mode=Rule.Mode.DATE).order_by('-term__start_date', '-id'):
        kind = source.followup_type
        if kind in seen or (kind in out and out[kind].is_recurring):
            continue
        seen.add(kind)  # فقط تازه‌ترین الگوی هر عنوان
        preview = copy.copy(source)
        preview.term = term
        if preview.mode == Rule.Mode.TERM_SESSION:
            preview.reference_slot = term.class_slots.order_by('id').first()
        if kind not in out or one_off_finished(out[kind], preview):
            out[kind] = preview
    return out
