"""حجم هر پیگیری و توان تماس روزانهٔ کارمندان؛ مبنای ددلاین خودکار."""
import datetime as dt

from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User

DEFAULT_CALLS_PER_HOUR = 4
MIN_HISTORY_CALLS = 20
HISTORY_TERMS = 3


def _initial_count(term, kind):
    """تعداد اولیهٔ لیست یک ترم؛ ثبت‌نام‌شده‌هایی که بعداً خارج شده‌اند هم شمرده می‌شوند."""
    from django.db.models import Q
    from class_management.models import ClassSurveyResponse, MissedExamFollowup, WeakStudent
    from payroll.models import FollowupQuotaItem
    from .dropout_progress import dropout_followup_ids
    from .models import Debtor, NewLead, UnregisteredStudent
    referred = FollowupQuotaItem.objects.filter(term=term, kind=kind).values('item_id').distinct().count()
    rows = {
        'waiting-list': lambda: NewLead.objects.filter(lt_listed_at__isnull=True, created_at__date__range=(term.start_date, term.end_date)).count(),
        'level-test-unregistered': lambda: NewLead.objects.filter(term=term, lt_listed_at__isnull=False).count(),
        'unregistered': lambda: UnregisteredStudent.objects.filter(term=term).count(),
        'debtors': lambda: Debtor.objects.filter(term=term).count(),
        'consecutive-dropouts': lambda: len(set(dropout_followup_ids(term.pk, {}))),
        'class-survey': lambda: ClassSurveyResponse.objects.filter(Q(survey_list__term=term) | Q(class_slot__term=term)).distinct().count(),
        'missed-exam': lambda: MissedExamFollowup.objects.filter(term=term).count(),
        'weak-students': lambda: WeakStudent.objects.filter(term=term).count(),
    }
    return max(referred, rows[kind]())


def _history(term):
    """{عنوان: {average, terms, current}} — میانگین لیست اولیهٔ حداکثر ۳ ترم قبلیِ دارای داده."""
    from class_management.models import Term
    from payroll.quota import KINDS
    previous = list(Term.objects.filter(start_date__lt=term.start_date).order_by('-start_date')[:8])
    out = {}
    for kind in KINDS:
        counts = []
        for old in previous:
            count = _initial_count(old, kind)
            if count:
                counts.append(count)
            if len(counts) == HISTORY_TERMS:
                break
        out[kind] = {'average': round(sum(counts) / len(counts)) if counts else 0, 'terms': len(counts),
                     'current': _initial_count(term, kind)}
    return out


def _daily_capacity(user, term, settings_obj, today):
    """(تماس در روز کاری، ساعت کار متوسط، مبنا) بر اساس شیفت و سابقهٔ ۶۰ روز اخیر."""
    from payroll.models import FollowupQuotaItem
    from payroll.quota import Shifts
    since = today - dt.timedelta(days=60)
    shifts = Shifts(user, settings_obj, since, today + dt.timedelta(days=30))
    upcoming = [shifts.info(today + dt.timedelta(days=i))[0] for i in range(30)]
    working = [h for h in upcoming if h > 0]
    hours = sum(working) / len(working) if working else 4.0
    called = list(FollowupQuotaItem.objects.filter(user=user, contacted_on__gte=since, contacted_on__lt=today)
                  .values_list('contacted_on', flat=True))
    worked = sum(shifts.info(day)[0] for day in set(called))
    if len(called) >= MIN_HISTORY_CALLS and worked > 0:
        rate, basis = len(called) / worked, 'history'
    else:
        rate, basis = DEFAULT_CALLS_PER_HOUR, 'default'
    labels = [shifts.info(today + dt.timedelta(days=i))[1].split(' (')[0] for i in range(30) if upcoming[i] > 0]
    shift = max(set(labels), key=labels.count) if labels else 'نامشخص'
    return max(1, round(rate * hours)), round(hours, 1), basis, shift


class FollowupWorkloadView(APIView):
    """GET ?term_id=&employee_ids=1,2 — مانده‌های هر عنوان به تفکیک کارمند + توان روزانه."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from class_management.models import Term, WeakStudent
        from payroll.models import EmployeePerformanceSettings, OfficialHoliday
        from payroll.quota import _raw_items
        from .views import _six_type_stats, can_edit_menu
        if not (can_edit_menu(request.user, 'followups') or can_edit_menu(request.user, 'new-leads')):
            return Response({'error': 'دسترسی ندارید'}, status=403)
        term_id = request.query_params.get('term_id')
        term = Term.objects.filter(pk=term_id).first() if str(term_id or '').isdigit() else None
        if not term:
            return Response({'error': 'ترم انتخاب‌شده پیدا نشد'}, status=404)
        ids = [int(v) for v in (request.query_params.get('employee_ids') or '').split(',') if v.strip().isdigit()]
        settings_obj, today = EmployeePerformanceSettings.current(), timezone.localdate()

        from .followup_auto import find_auto_employees
        callers = {u.pk for u in find_auto_employees()}
        staff, assigned = [], {}
        for user in User.objects.filter(pk__in=ids, is_active=True):
            daily, hours, basis, shift = _daily_capacity(user, term, settings_obj, today)
            staff.append({'id': user.pk, 'name': user.get_full_name() or user.username,
                          'daily': daily, 'hours': hours, 'basis': basis, 'shift': shift,
                          'participates': user.pk in callers if callers else user.role != 'admin'})
            for (kind, _pk), (_created, call, skipped, boss) in _raw_items(user, term).items():
                if call is None and boss is None and not skipped and kind != 'weak-students':
                    counts = assigned.setdefault(kind, {})
                    counts[str(user.pk)] = counts.get(str(user.pk), 0) + 1

        stats = _six_type_stats(term.pk, {'assigned_to__isnull': True})
        unassigned = {kind: max(0, values[0] - values[1]) for kind, values in stats.items()}
        # آمار لیست انتظار، تعیین‌سطح‌شده‌ها را هم دارد؛ دو بار شمرده نشوند
        if 'waiting-list' in unassigned:
            unassigned['waiting-list'] = max(0, unassigned['waiting-list'] - unassigned.get('level-test-unregistered', 0))
        # فهرست دانش‌آموزان ضعیف بین مسئولان مشترک است
        unassigned['weak-students'] = sum(
            1 for r in WeakStudent.objects.filter(term=term, removed_at__isnull=True, status='active')
            .prefetch_related('calls', 'sessions', 'deliveries')
            if not r.calls.all() and (any(not s.exercises_done for s in r.sessions.all())
                                      or any(d.status == 'not_delivered' for d in r.deliveries.all())))

        kinds = {kind: {'assigned': assigned.get(kind, {}), 'unassigned': unassigned.get(kind, 0)}
                 for kind in set(assigned) | set(unassigned)}
        holidays = OfficialHoliday.objects.filter(
            is_active=True, date__range=(today, today + dt.timedelta(days=400))).values_list('date', flat=True)
        return Response({'staff': staff, 'kinds': kinds, 'history': _history(term), 'off_weekdays': sorted(settings_obj.off_weekdays),
                         'holidays': [d.isoformat() for d in holidays]})
