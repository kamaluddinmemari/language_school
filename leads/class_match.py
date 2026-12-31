"""
تطبیق افراد «لیست انتظار ورودی‌های جدید» (در انتظار، با سطح و جنسیت) با کلاس‌های دارای جا.

ترم ملاک:
  • از تاریخ شروع پیش‌ثبت‌نام ترم بعد به بعد  ← فقط ترم بعد.
  • قبل از پیش‌ثبت‌نام  ← ترم جاری (فقط تا جلسهٔ ۳؛ بعد از آن عضو جدید نمی‌پذیرد) و ترم بعد (اگر کلاس دارد).
کلاس مناسب = هم‌سطح با سطح درخواستی، جنسیت مطابق یا مختلط، و دارای صندلی خالی.
"""
import re

from django.utils import timezone

JOIN_UP_TO_SESSION = 3  # تا جلسهٔ ۳ ترم جاری می‌شود وارد کلاس شد
TASK_KEY_PREFIX = 'leadmatch:'


def _canon(code):
    return re.sub(r'[\s_\-]+', '', str(code or '')).lower()


def target_terms(today=None):
    """[(term, kind)] — kind: 'current' | 'next'."""
    from class_management.models import Term
    today = today or timezone.localdate()
    next_term = Term.objects.filter(start_date__gt=today).order_by('start_date', 'id').first()
    current = Term.objects.filter(start_date__lte=today, end_date__gte=today).order_by('-start_date', '-id').first()
    if next_term and next_term.pre_registration_start and today >= next_term.pre_registration_start:
        return [(next_term, 'next')]
    out = []
    if current:
        out.append((current, 'current'))
    if next_term:
        out.append((next_term, 'next'))
    return out


def _slot_joinable(slot, kind, today):
    if kind != 'current':
        return True
    try:
        from class_management.attendance import session_dates_for_slot
        dates = session_dates_for_slot(slot, JOIN_UP_TO_SESSION)
    except Exception:
        dates = []
    if len(dates) >= JOIN_UP_TO_SESSION:
        return today <= dates[JOIN_UP_TO_SESSION - 1]
    if dates:
        return today <= dates[-1]
    return False  # بدون تقویم جلسه، نمی‌توان مهلت ورود را سنجید


def _gender_ok(slot, gender):
    if slot.gender == 'mixed' or not gender:
        return True
    return (slot.gender == 'girls' and gender == 'female') or (slot.gender == 'boys' and gender == 'male')


def _slot_brief(slot, kind):
    day = slot.get_day_type_display() if hasattr(slot, 'get_day_type_display') else ''
    return {
        'id': slot.id, 'number': slot.number, 'level': slot.assigned_level or '', 'day': day, 'time': slot.time_slot or '',
        'gender': slot.get_gender_display(), 'seats_left': slot.real_seats_left, 'term_id': slot.term_id,
        'term_title': getattr(slot.term, 'title', ''), 'term_kind': 'ترم جاری' if kind == 'current' else 'ترم بعد',
    }


def build_slot_pool(today=None):
    """کلاس‌های قابل‌ورود، گروه‌بندی‌شده بر اساس سطح (canon)."""
    from class_management.models import ClassSlot
    today = today or timezone.localdate()
    pool = {}
    for term, kind in target_terms(today):
        for slot in ClassSlot.objects.filter(term=term).exclude(assigned_level='').select_related('term'):
            if slot.real_seats_left <= 0 or not _slot_joinable(slot, kind, today):
                continue
            pool.setdefault(_canon(slot.assigned_level), []).append((slot, kind))
    return pool


def matches_for_lead(lead, pool):
    if lead.status != 'pending' or not lead.requested_level:
        return []
    return [_slot_brief(slot, kind) for slot, kind in pool.get(_canon(lead.requested_level), []) if _gender_ok(slot, lead.gender)]


def matches_for_pending_leads(today=None):
    """{lead_id: [slot_brief,…]} فقط برای افراد دارای کلاس مناسب.

    محاسبه سنگین است و در هر بار باز شدن صفحهٔ پیگیری برای هر کارمند تکرار می‌شد؛ ۲۰ ثانیه نگه داشته می‌شود.
    """
    if today is not None:
        return _matches_for_pending_leads(today)
    from django.core.cache import cache
    key = f'leadmatch:pending:{timezone.localdate().isoformat()}'
    result = cache.get(key)
    if result is None:
        result = _matches_for_pending_leads(None)
        cache.set(key, result, 20)
    return result


def _matches_for_pending_leads(today):
    from .models import NewLead
    pool = build_slot_pool(today)
    if not pool:
        return {}
    result = {}
    for lead in NewLead.objects.filter(status='pending').exclude(requested_level=''):
        found = matches_for_lead(lead, pool)
        if found:
            result[lead.id] = found
    return result


def _class_text(brief):
    return f"کلاس {brief['number']} ({brief['term_kind']}) — {brief['day']} {brief['time']} — {brief['gender']} — {brief['seats_left']} جای خالی"


def sync_class_match_task(today=None):
    """یک «کار امروز» خودکار برای همهٔ کارکنان: افراد لیست انتظار که کلاس مناسب دارند. اگر موردی نبود، کار امروز پاک می‌شود."""
    from notifications.models import DailyTask
    from .models import NewLead
    today = today or timezone.localdate()
    key = f'{TASK_KEY_PREFIX}{today.isoformat()}'
    matches = matches_for_pending_leads(today)
    stale = DailyTask.objects.filter(source_key__startswith=TASK_KEY_PREFIX).exclude(source_key=key)
    stale.delete()
    existing = DailyTask.objects.filter(source_key=key).first()
    if not matches:
        if existing:
            existing.delete()
        return None
    leads = {lead.id: lead for lead in NewLead.objects.filter(id__in=matches.keys())}
    lines = []
    for lead_id, briefs in matches.items():
        lead = leads.get(lead_id)
        if not lead:
            continue
        classes = '؛ '.join(_class_text(b) for b in briefs[:3])
        lines.append(f"• {lead.first_name} {lead.last_name} (ورودی جدید — لیست انتظار، سطح {lead.requested_level}، موبایل {lead.phone}) ← {classes}")
    title = f'پیگیری ثبت‌نام: برای {len(lines)} نفر از لیست انتظار کلاس مناسب وجود دارد'
    body = 'این افراد با این ستون کلاس (هم‌سطح، هم‌جنسیت یا مختلط، دارای جای خالی) موجودند؛ لطفاً برای ثبت‌نام پیگیری شوند:\n' + '\n'.join(lines)
    if existing:
        changed = [f for f, v in (('title', title), ('body', body)) if getattr(existing, f) != v]
        if changed:
            for f in changed:
                setattr(existing, f, dict(title=title, body=body)[f])
            existing.save(update_fields=changed + ['updated_at'])
        return existing
    return DailyTask.objects.create(
        title=title[:180], body=body, link_label='لیست انتظار ورودی‌های جدید', link_url='/new-leads',
        start_date=today, end_date=today, is_active=True, is_starred=True, show_body_with_title=True, source_key=key,
    )


def only_matching_enabled():
    from .models import WaitingListFollowupSetting
    return WaitingListFollowupSetting.objects.filter(pk=1, only_matching=True).exists()
