"""فهرست زندهٔ «پاسخ داده شد» (سبز)، «پاسخگو نبود» و «کلاً نمی‌آید» در همهٔ بخش‌های پیگیری.

هر ردیف دقیقاً یکی از سه وضعیت را دارد (اولویت: کلاً نمی‌آید ← پاسخگو نبود ← پاسخ داده شد) تا
شمارنده‌های بالای صفحهٔ کارمند با رنگ ردیف‌ها یکی باشند و هیچ ردیفی دو بار شمرده نشود.
«پاسخ داده شد» یعنی تماس موفقِ ثبت‌شده (همان ردیف‌های سبز)؛ پاسخگو نبودنِ بعدی، تماس موفقِ قبلی را
برای شمارشِ سبز پاک نمی‌کند (سابقهٔ تماس حفظ می‌شود)، مگر اینکه وضعیت فعلی صریحاً «پاسخگو نبود» باشد
و هیچ تماس موفقی ثبت نشده باشد.
"""
import logging

from django.db.models import Q
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from class_management.models import (
    ClassSurveyResponse, DropoutExtractFollowUp, MissedExamFollowup, Term, WeakStudent,
)

from .models import Debtor, EmployeeFollowupDeadlineRule, NewLead, UnregisteredStudent
from .no_answer import jalali, retry_state, tries
from .note_required import _no_answer_text

NOT_COMING, NO_ANSWER, ANSWERED, IN_CLASS = 'not_coming', 'no_answer', 'answered', 'in_class'
logger = logging.getLogger(__name__)
STATES = (NOT_COMING, IN_CLASS, NO_ANSWER, ANSWERED)


def _name(user):
    return (user.get_full_name().strip() or user.username) if user else ''


def _row(kind, pk, name, phone, state, owners, national_code=''):
    return {'kind': kind, 'id': pk, 'name': name or '—', 'national_code': national_code or '', 'phone': phone or '', 'state': state,
            'owner_ids': [u.pk for u in owners if u], 'owners': '، '.join(_name(u) for u in owners if u)}


def _followup_answered(followups):
    """از روی سابقهٔ پیگیری‌ها: آیا دست‌کم یک تماسِ پاسخ‌داده‌شده ثبت شده است؟"""
    return any(getattr(f, 'answered', True) and not _no_answer_text({'note': getattr(f, 'note', '')})
               for f in followups)


def _leads(kind, term):
    rows = (NewLead.objects.filter(lt_listed_at__isnull=kind == 'waiting-list')
            .select_related('assigned_to').prefetch_related('followups').order_by('created_at', 'id'))
    for r in rows:
        if r.status == NewLead.Status.CANCELLED:
            state = NOT_COMING
        elif r.status == NewLead.Status.PENDING and r.no_response:
            state = NO_ANSWER  # وضعیت آخرین تماس؛ تماس موفق قبلی نباید تماس بی‌پاسخ بعدی را بپوشاند
        elif _followup_answered(r.followups.all()) or (
                (r.followup1_at or r.followup2_at) and not r.no_response):
            state = ANSWERED
        else:
            continue  # هنوز تماسی ثبت نشده: در هیچ شمارنده‌ای نیست
        yield _row(kind, r.pk, f'{r.first_name} {r.last_name}'.strip(), r.phone, state, [r.assigned_to], getattr(r, 'national_code', ''))


def _unregistered(kind, term):
    from .views import _apply_unregistered_status_filter
    rows = _apply_unregistered_status_filter(
        UnregisteredStudent.objects.filter(term=term).exclude(followup_category='waiting', not_coming=False)
    )  # لیست زرد پایین جزو لیست پیگیری کارمند نیست
    for r in rows.select_related('assigned_to').order_by('created_at', 'id'):
        if r.not_coming:
            state = NOT_COMING
        elif r.in_class:
            state = IN_CLASS
        elif r.contacted and not r.no_answer:
            state = ANSWERED
        elif r.no_answer and r.status != 'registered':
            state = NO_ANSWER
        else:
            continue
        yield _row(kind, r.pk, f'{r.first_name} {r.last_name}'.strip(), r.phone, state, [r.assigned_to], getattr(r, 'national_code', ''))


def _debtors(kind, term):
    from .views import _all_terms_debtors_q
    rows = Debtor.objects.filter(_all_terms_debtors_q(term.pk)).select_related('assigned_to').prefetch_related('followups').order_by('created_at', 'id')
    for r in rows:
        followups = list(r.followups.all())
        last = max(followups, key=lambda f: f.followed_up_at, default=None)
        if r.not_coming:
            state = NOT_COMING
        elif r.status != 'settled' and last and _no_answer_text({'note': last.note}):
            state = NO_ANSWER  # تماس اخیر ملاک است، نه تماس موفق قدیمی‌تر
        elif _followup_answered(followups) or (r.contacted and last and not _no_answer_text({'note': last.note})):
            state = ANSWERED
        else:
            continue
        yield _row(kind, r.pk, f'{r.first_name} {r.last_name}'.strip(), r.phone, state, [r.assigned_to], getattr(r, 'national_code', ''))


def _dropouts(kind, term):
    # prefetch: لیست ذخیره‌شده (JSON بزرگ) فقط یک بار خوانده می‌شود
    rows = (DropoutExtractFollowUp.objects.filter(
                Q(not_coming=True) | Q(in_class=True) | Q(no_answer=True) | Q(contacted=True, no_answer=False),
                term=term)
            .select_related('assigned_to').prefetch_related('saved_list'))
    names = {}  # {لیست: {کد ملی: ردیف}}
    for r in rows:
        person = {}
        if r.saved_list_id:
            if r.saved_list_id not in names:
                names[r.saved_list_id] = {str(x.get('key')): x for x in r.saved_list.rows or [] if isinstance(x, dict)}
            person = names[r.saved_list_id].get(str(r.national_code), {})
        name = f"{person.get('first_name', '')} {person.get('last_name', '')}".strip()
        # همان ترتیبِ رنگ ردیف در جدول، تا عدد دکمه با فهرست یکی باشد
        if r.not_coming:
            state = NOT_COMING
        elif r.in_class:
            state = IN_CLASS
        elif r.no_answer:
            state = NO_ANSWER
        else:
            state = ANSWERED
        yield _row(kind, r.pk, name, person.get('phone', ''),
                   state, [r.assigned_to], person.get('national_code') or r.national_code)


def _surveys(kind, term):
    rows = ClassSurveyResponse.objects.filter(
        Q(class_slot__term=term) | Q(survey_list__term=term)).filter(
        Q(completed=True) | Q(call_status__in=('answered', 'no_answer')))
    for r in rows.select_related('student', 'assigned_to'):
        state = ANSWERED if r.completed or r.call_status == 'answered' else NO_ANSWER
        yield _row(kind, r.pk, _name(r.student), getattr(r.student, 'phone', ''), state, [r.assigned_to], getattr(r.student, 'national_code', ''))


def _missed(kind, term):
    rows = MissedExamFollowup.objects.filter(term=term).filter(Q(completed=True) | Q(no_answer=True)).select_related('assigned_to')
    for r in rows:
        yield _row(kind, r.pk, f'{r.first_name} {r.last_name}'.strip(), r.phone,
                   ANSWERED if r.completed else NO_ANSWER, [r.assigned_to], getattr(r, 'national_code', ''))


def _weak(kind, term):
    rule = EmployeeFollowupDeadlineRule.objects.filter(term=term, followup_type=kind).first()
    owners = list(rule.assigned_employees.all()) if rule else []
    rows = WeakStudent.objects.filter(term=term, removed_at__isnull=True).select_related('student').prefetch_related('calls')
    for r in rows:
        calls = list(r.calls.all())
        if not calls:
            continue
        last = max(calls, key=lambda c: c.called_at)
        state = ANSWERED if any(not c.no_answer for c in calls) else NO_ANSWER
        yield _row(kind, r.pk, _name(r.student), getattr(r.student, 'phone', ''), state, owners, getattr(r.student, 'national_code', ''))


BUILDERS = {
    'waiting-list': _leads, 'level-test-unregistered': _leads, 'unregistered': _unregistered, 'debtors': _debtors,
    'consecutive-dropouts': _dropouts, 'class-survey': _surveys, 'missed-exam': _missed, 'weak-students': _weak,
}


def build_rows(kind, term):
    """ردیف‌های یک بخش؛ خطای یک بخش نباید آمار و نمودار بقیه را از کار بیندازد."""
    try:
        return list(BUILDERS[kind](kind, term))
    except Exception:
        logger.exception('followup outcomes failed: %s', kind)
        return []


def retry_stats(kind, term):
    """تنها منبع آمار «تماس مجدد»: {کارمند: {done, total, left, percent}} روی همان فهرستِ خودِ کارمند.

    کارت‌ها، باتری بالای صفحه و نوار فهرست پاسخگو‌نبوده همه همین اعداد را نشان می‌دهند.
    ردیف‌های تکراریِ لیست‌های دیگر (که کارمند نمی‌بیند) شمرده نمی‌شوند.
    """
    try:
        rows = build_rows(kind, term)
        groups, qs, querysets = {}, None, None
        if kind == 'weak-students':
            rule = EmployeeFollowupDeadlineRule.objects.filter(term=term, followup_type=kind).first()
            ids = {r['id'] for r in rows}
            groups = {u.pk: ids for u in rule.assigned_employees.all()} if rule else {}
        else:
            from .views import _followup_querysets
            querysets = _followup_querysets(term.pk)
            qs = querysets[kind][0]
            for owner, pk in qs.values_list('assigned_to_id', 'pk'):
                groups.setdefault(owner, set()).add(pk)
        silent_all = {r['id'] for r in rows if r['state'] == NO_ANSWER}
        if kind == 'unregistered':  # ردیف‌های لیست پایین هم هنوز بی‌پاسخ‌اند
            silent_all |= set(qs.filter(no_answer=True, not_coming=False).values_list('pk', flat=True))
        from class_management.withdrawals import hidden_ids
        silent_all -= hidden_ids(kind, term.pk)  # پنهان‌شده‌ها رسیدگی‌شده حساب می‌شوند
        called = set()
        if querysets is not None:
            called = set(querysets[kind][1].values_list('assigned_to_id', flat=True))
        result = {}
        for owner, ids in groups.items():
            silent = silent_all & ids
            first, again = retry_state(kind, term, ids, silent)
            result[owner] = {'done': len(again), 'total': len(first), 'left': len(silent),
                             'percent': min(100, round(len(again) * 100 / len(first))) if first
                             else (100 if owner in called else 0)}
        return result
    except Exception:
        logger.exception('retry stats failed: %s', kind)
        return {}


def _main_term():
    from .views import followup_main_term
    return followup_main_term()


def _tries_for(raw):
    """raw: «kind:id,…»؛ کلید نظرسنجی «class-survey:لیست:دانش‌آموز:کلاس» است."""
    wanted = {}
    for key in raw.split(',')[:2000]:
        kind, _, rest = key.partition(':')
        parts = rest.split(':')
        if kind == 'class-survey' and len(parts) == 3 and all(x.isdigit() for x in parts):
            pk = ClassSurveyResponse.objects.filter(
                survey_list_id=parts[0], student_id=parts[1], class_slot_id=parts[2]).values_list('pk', flat=True).first()
        else:
            pk = int(rest) if rest.isdigit() else None
        if kind in BUILDERS and pk:
            wanted.setdefault(kind, {})[pk] = key
    result = {}
    for kind, ids in wanted.items():
        for pk, (count, at) in tries(kind, ids).items():
            result[ids[pk]] = {'count': count, 'at': jalali(at)}
    return result


class FollowupOutcomesView(APIView):
    """GET ?kinds=a,b&employee_id=&term_id= — شمارنده‌ها و ردیف‌ها؛ با employee_id فقط مال همان کارمند."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role not in ('admin', 'office', 'employee'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from class_management.models import get_current_term
        term_id = request.query_params.get('term_id')
        term = Term.objects.filter(pk=term_id).first() if str(term_id or '').isdigit() else None
        term = term or _main_term() or get_current_term()
        if request.query_params.get('keys'):  # تعداد دفعات بی‌پاسخِ ردیف‌های روی صفحه
            return Response({'tries': _tries_for(request.query_params['keys'])})
        kinds = [k for k in (request.query_params.get('kinds') or ','.join(BUILDERS)).split(',') if k in BUILDERS]
        all_rows = [row for kind in kinds for row in build_rows(kind, term)] if term else []
        rows = [dict(row) for row in all_rows]
        employee = request.query_params.get('employee_id')
        if str(employee or '').isdigit():
            rows = [r for r in rows if int(employee) in r['owner_ids']]
        counts = {state: sum(r['state'] == state for r in rows) for state in STATES}
        # جمع کل باید دقیقاً جمع شمارنده‌های هر کارمند باشد، نه تعداد یکتای ردیف‌ها.
        # بعضی پیگیری‌ها (مثل دانش‌آموزان ضعیف) چند مسئول دارند؛ در دکمهٔ هر
        # کارمند همان مورد برای آن کارمند شمرده می‌شود، پس جمع کل هم باید همان
        # منطق را داشته باشد. ردیفِ بدون مسئول نیز جزو آمار هیچ کارمندی نیست.
        totals = {state: sum(row['state'] == state for row in all_rows) for state in STATES}
        for data in (counts, totals):
            if not data[IN_CLASS]:
                del data[IN_CLASS]
        for kind in kinds:
            ids = [r['id'] for r in rows if r['kind'] == kind]
            found = tries(kind, ids)
            again = retry_state(kind, term, ids, [r['id'] for r in rows if r['kind'] == kind and r['state'] == NO_ANSWER])[1] if term else set()
            for r in rows:
                if r['kind'] == kind:
                    count, at = found.get(r['id'], (0, None))
                    r['tries'] = max(count, 1) if r['state'] == NO_ANSWER else count
                    if r['id'] in again:  # تماس دوم ثبت شده
                        r['tries'] = max(r['tries'], 2)
                    r['tried_at'] = jalali(at)
        retry = {kind: retry_stats(kind, term) for kind in kinds} if term else {}
        return Response({'rows': rows, 'totals': totals, 'counts': counts, 'retry': retry, 'me': request.user.pk})
