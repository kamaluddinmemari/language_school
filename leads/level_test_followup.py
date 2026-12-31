"""پیگیری «تعیین سطح شده و ثبت‌نام نکرده».

هر ردیف همان NewLead (لیست انتظار ورودی‌های جدید) است که lt_listed_at دارد؛
پس هم‌زمان در لیست انتظار هم ثبت می‌شود و در پیگیری هر دو بخش حساب می‌شود
(پیگیرِ فرد در هر دو یکی است).
"""
import datetime as dt
import logging

from core.background import run_in_background
from django.core.cache import cache
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from accounts.menu_permissions import can_edit_menu

from .models import NewLead, NewLeadFollowup, normalize_national_code, normalize_phone

logger = logging.getLogger(__name__)

GRACE_DAYS = 3       # تا ۳ روز بعد از تعیین سطح فرصت ثبت‌نام
LOOKBACK_DAYS = 180  # تعیین سطح‌های قدیمی‌تر وارد لیست نمی‌شوند
STAFF_ROLES = ('admin', 'office', 'employee')


def _keys(code, first, last, phone):
    keys = []
    code = normalize_national_code(code or '')
    phone = normalize_phone(phone or '')
    if code:
        keys.append(('code', code))
    if phone:
        keys.append(('phone', (first or '').strip(), (last or '').strip(), phone))
    return keys


def sync_level_test_leads(force=False):
    if not force and not cache.add('lt_followup_sync', 1, 600):
        return 0
    try:
        return _sync()
    except Exception:
        logger.exception('level test followup sync failed')
        return 0


def _sync():
    from class_management.models import ClassSlotEnrollment, get_current_term
    from level_tests.models import LevelTest
    from .services import auto_register_waiting_leads_throttled

    today = timezone.localdate()
    term = get_current_term()
    added = 0
    since = timezone.now() - dt.timedelta(days=LOOKBACK_DAYS + 30)
    tests = list(LevelTest.objects.filter(status=LevelTest.Status.COMPLETED, created_at__gte=since)
                 .select_related('student').order_by('-id'))
    listed = set(NewLead.objects.filter(lt_listed_at__isnull=False, level_test__isnull=False).values_list('level_test_id', flat=True))
    seen = set()
    for lead in NewLead.objects.filter(lt_listed_at__isnull=False):
        seen.update(_keys(lead.national_code, lead.first_name, lead.last_name, lead.phone))

    enrolled = {}
    for e in (ClassSlotEnrollment.objects.filter(payment_verified=True, class_slot__term__end_date__gte=today - dt.timedelta(days=LOOKBACK_DAYS + 30))
              .exclude(is_carryover=True, carryover_confirmed=False).select_related('student', 'class_slot__term')):
        end = e.class_slot.term.end_date
        for key in _keys(e.student.national_code, e.student.first_name, e.student.last_name, e.student.phone):
            enrolled[key] = max(enrolled.get(key, end), end)

    others = {}
    for lead in NewLead.objects.filter(lt_listed_at__isnull=True):
        for key in _keys(lead.national_code, lead.first_name, lead.last_name, lead.phone):
            others.setdefault(key, lead)

    for test in tests:
        day = timezone.localtime(test.test_date or test.created_at).date()
        if not (GRACE_DAYS < (today - day).days <= LOOKBACK_DAYS):
            continue
        keys = _keys(test.national_code, test.first_name, test.last_name, test.phone)
        if test.id in listed or any(k in seen for k in keys):
            continue
        seen.update(keys)
        if any(enrolled.get(k) and enrolled[k] >= day for k in keys):
            continue
        lead = test.followup_lead or next((others[k] for k in keys if k in others), None)
        if lead and lead.status != NewLead.Status.PENDING:
            if not term or lead.term_id in (None, term.pk):
                continue
            lead = None  # سابقهٔ ترم‌های قبل مانع ورود دوباره با تعیین سطح تازه نیست
        if not lead:
            lead = NewLead(
                first_name=test.first_name, last_name=test.last_name, father_name=test.father_name,
                national_code=test.national_code, birth_date=test.birth_date, phone=test.phone, term=term,
            )
            if term and NewLead.objects.filter(term=term, identity_key__in=[
                    _identity(test.national_code, test.phone, test.first_name, test.last_name)]).exists():
                continue
        lead.level_test = test
        lead.lt_listed_at = timezone.now()
        lead.requested_level = test.level or lead.requested_level  # سطح تعیین‌شده مقدم است
        lead.gender = lead.gender or test.gender or getattr(test.student, 'gender', '') or ''
        lead.father_name = lead.father_name or test.father_name
        lead.birth_date = lead.birth_date or test.birth_date
        lead.term = lead.term or term
        lead.save()
        LevelTest.objects.filter(pk=test.pk).update(followup_lead=lead)
        added += 1
    auto_register_waiting_leads_throttled()  # ثبت‌نام‌شده‌ها خودکار از پیگیری خارج می‌شوند
    return added


def _identity(code, phone, first, last):
    from .models import build_identity_key
    return build_identity_key(code, phone, first, last)


def _name(user):
    return (user.get_full_name().strip() or user.username) if user else ''


def _jalali(value):
    from .models import _jalali as convert
    return convert(value)


def payload(lead):
    test = lead.level_test
    calls = list(lead.followups.all())
    if lead.status == NewLead.Status.REGISTERED:
        state = 'registered'
    elif lead.status == NewLead.Status.CANCELLED:
        state = 'not_coming'
    elif lead.no_response:
        state = 'no_answer'
    else:
        state = 'contacted' if calls else ''
    test_day = (test.test_date or test.created_at) if test else None
    test_date = (_jalali(test_day) or '') if test_day else ''
    last = calls[-1] if calls else None
    level = (test.level if test else lead.requested_level) or 'نامشخص'
    date_part, _, time_part = test_date.partition(' - ')
    return {
        'id': lead.id, 'first_name': lead.first_name, 'last_name': lead.last_name,
        'national_code': lead.national_code, 'phone': lead.phone,
        'level': test.level if test else lead.requested_level,
        'suitable_class': (test.assigned_class_display if test else '') or '',
        'test_date': test_date, 'term_id': lead.term_id,
        'label': (f'در تاریخ {date_part}' + (f' ساعت {time_part}' if time_part else '')
                  + f' سطح {level} تعیین سطح داده ولی ثبت‌نام نکرده — از پیگیری تعیین سطح‌ها به لیست انتظار آمده'),
        'state': state, 'assigned_to': lead.assigned_to_id, 'assigned_to_name': _name(lead.assigned_to),
        'last_call': f'{_jalali(last.followed_up_at)} — {_name(last.followed_up_by)}' if last else '',
    }


class LevelTestFollowupView(APIView):
    """GET: فهرست. POST: contacted / no_answer / not_coming / reset / assign / auto_assign."""
    permission_classes = [IsAuthenticated]

    def _manager(self, user):
        return can_edit_menu(user, 'new-leads') or can_edit_menu(user, 'level-tests') or can_edit_menu(user, 'followups')

    def get(self, request):
        manager = self._manager(request.user)
        if not manager and request.user.role not in STAFF_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=403)
        run_in_background('level-test-sync', sync_level_test_leads)
        qs = (NewLead.objects.filter(lt_listed_at__isnull=False).select_related('level_test', 'assigned_to')
              .prefetch_related('followups__followed_up_by').order_by('-lt_listed_at', '-id'))
        if not manager:
            qs = qs.filter(assigned_to=request.user)
        params = request.query_params
        if str(params.get('assigned_to', '')).isdigit():
            qs = qs.filter(assigned_to_id=int(params['assigned_to']))
        if str(params.get('term_id', '')).isdigit():
            qs = qs.filter(term_id=int(params['term_id']))
        staff = User.objects.filter(role__in=STAFF_ROLES, is_active=True)
        return Response({'results': [payload(x) for x in qs], 'can_assign': manager,
                         'staff': [{'id': u.id, 'name': _name(u)} for u in staff] if manager else []})

    def post(self, request):
        user, action = request.user, str(request.data.get('action') or '')
        manager = self._manager(user)
        ids = [int(i) for i in (request.data.get('ids') or []) if str(i).isdigit()]
        qs = NewLead.objects.filter(lt_listed_at__isnull=False, pk__in=ids)
        if action in ('assign', 'auto_assign'):
            if not manager:
                return Response({'error': 'دسترسی ندارید'}, status=403)
            staff = User.objects.filter(role__in=STAFF_ROLES, is_active=True)
            raw = request.data.get('employee_ids') or []
            chosen = list(staff.filter(id__in=[i for i in raw if str(i).isdigit()]).values_list('id', flat=True))
            if action == 'assign':  # بدون کارمند = برداشتن ارجاع
                return Response({'updated': qs.update(assigned_to_id=chosen[0] if chosen else None)})
            if not chosen:
                return Response({'error': 'کارمند انتخاب نشده است'}, status=400)
            if request.data.get('reset'):  # فقط موارد بدون تماس برداشته و دوباره تقسیم می‌شوند
                qs.filter(status=NewLead.Status.PENDING, followups__isnull=True).update(assigned_to=None)
            pending = qs.filter(assigned_to__isnull=True, status=NewLead.Status.PENDING).order_by('lt_listed_at', 'id')
            counts = {i: NewLead.objects.filter(lt_listed_at__isnull=False, assigned_to_id=i, status=NewLead.Status.PENDING).count() for i in chosen}
            assigned = []
            for lead in list(pending):
                target = min(chosen, key=lambda i: counts[i])
                NewLead.objects.filter(pk=lead.pk).update(assigned_to_id=target)
                counts[target] += 1
                assigned.append(target)
            return Response({'updated': len(assigned), 'assigned': assigned})
        if action not in ('contacted', 'no_answer', 'not_coming', 'reset'):
            return Response({'error': 'اکشن نامعتبر است'}, status=400)
        if not manager:
            qs = qs.filter(assigned_to=user)
        lead = qs.first()
        if not lead:
            return Response({'error': 'مورد پیدا نشد'}, status=404)
        if lead.status == NewLead.Status.REGISTERED:
            return Response({'error': 'این فرد ثبت‌نام کرده است'}, status=400)
        lead.no_response = action == 'no_answer'
        lead.status = NewLead.Status.CANCELLED if action == 'not_coming' else NewLead.Status.PENDING
        lead.cancelled_at = timezone.now() if action == 'not_coming' else None
        lead.save()
        if action == 'reset':
            lead.followups.all().delete()
        else:
            NewLeadFollowup.objects.create(lead=lead, followed_up_by=user, answered=action != 'no_answer')
        return Response(payload(lead))
