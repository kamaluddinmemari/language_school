"""ذخیرهٔ یکجای تغییرات نمودار ددلاین و تغییر عنوان پیگیری‌ها."""
from datetime import time

from django.db import transaction
from django.utils.dateparse import parse_date
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .followup_auto import RULE_COPY_FIELDS
from .followup_titles import followup_titles
from .models import EmployeeFollowupDeadlineRule as Rule, FollowupTitle

STAFF_REQUIRED = ('library', 'weak-students')


def _allowed(user):
    from .views import can_edit_menu
    return can_edit_menu(user, 'followups') or can_edit_menu(user, 'new-leads')


def _source_rule(term, kind):
    """قاعدهٔ مؤثر فعلی: تکی، بعد دوره‌ای همین ترم، بعد دوره‌ایِ ترم‌های قبل."""
    own = Rule.objects.filter(term=term, followup_type=kind, enabled=True).order_by('is_recurring').first()
    return own or Rule.objects.filter(
        followup_type=kind, is_recurring=True, enabled=True, term__start_date__lt=term.start_date,
    ).order_by('-term__start_date', '-id').first()


def _apply(item, user):
    from accounts.models import User
    from class_management.models import Term
    from notifications.models import DailyTask

    kind = str(item.get('followup_type') or '')
    label = followup_titles().get(kind)
    term = Term.objects.filter(pk=item.get('term_id')).first()
    if not label or not term:
        raise ValueError('ترم یا نوع پیگیری نامعتبر است')
    source = _source_rule(term, kind)
    sessions = None
    if item.get('start_session') is not None:  # دوره‌ای بر اساس جلسه
        sessions = (int(item.get('start_session')), int(item.get('end_session') or 0))
        if not all(1 <= n <= 15 for n in sessions):
            raise ValueError(f'«{label}»: شمارهٔ جلسه باید بین ۱ تا ۱۵ باشد')
    start = parse_date(str(item.get('start_date') or ''))
    end = parse_date(str(item.get('end_date') or ''))
    if (start or end) and not (start and end and start <= end):
        raise ValueError(f'«{label}»: تاریخ شروع و پایان معتبر نیست')
    if not source and not start and not sessions:
        raise ValueError(f'«{label}»: ابتدا تاریخ ددلاین را مشخص کنید')

    employees = None
    if 'assigned_employee_ids' in item:
        ids = {int(value) for value in item['assigned_employee_ids']}
        employees = list(User.objects.filter(id__in=ids, is_active=True, role__in=('admin', 'office', 'employee', 'evaluator')))
        if len(employees) != len(ids):
            raise ValueError(f'«{label}»: یکی از کارمندان فعال یا مجاز نیست')
    elif source:
        employees = list(source.assigned_employees.all())
    if kind in STAFF_REQUIRED and not employees:
        raise ValueError(f'«{label}»: حداقل یک کارمند مسئول لازم است')

    recurring = bool(sessions)
    rule = Rule.objects.filter(term=term, followup_type=kind, is_recurring=recurring).first()
    if not rule:
        rule = Rule(term=term, followup_type=kind, is_recurring=recurring)
    if source and source.pk != rule.pk:
        for field in RULE_COPY_FIELDS:
            setattr(rule, field, getattr(source, field))
        if rule.mode == Rule.Mode.TERM_SESSION and source.term_id != term.pk:
            rule.reference_slot = term.class_slots.order_by('id').first()
    rule.enabled = True
    if start:
        if not source:
            rule.deadline_time, rule.deadline_end_time = time(8, 0), time(23, 59)
        elif start == end and rule.deadline_end_time < rule.deadline_time:
            rule.deadline_end_time = time(23, 59)
        rule.mode = Rule.Mode.DATE
        rule.deadline_date, rule.deadline_end_date = start, end
        rule.deadline_week = rule.deadline_end_week = None
        rule.deadline_session_number = rule.deadline_end_session_number = None
        rule.reference_slot = None
    if sessions:
        rule.deadline_time, rule.deadline_end_time = time(8, 0), time(23, 59)
        rule.mode = Rule.Mode.TERM_SESSION
        rule.deadline_date = rule.deadline_end_date = rule.deadline_week = rule.deadline_end_week = None
        rule.deadline_session_number, rule.deadline_end_session_number = sessions
        rule.reference_slot = term.class_slots.order_by('id').first()
        # تکیِ همین ترم، دوره‌ایِ تازه را کنار نزند
        Rule.objects.filter(term=term, followup_type=kind, is_recurring=False).update(enabled=False)
    rule.updated_by = user
    rule.save()
    if employees is not None:
        rule.assigned_employees.set(employees)
    # پیام‌های هشدارِ تاریخ قبلی حذف می‌شوند تا با تاریخ جدید دوباره ساخته شوند
    DailyTask.objects.filter(source_key__in=[f'followup-deadline:{term.pk}:{kind}:{scope}' for scope in ('recurring', 'one-off')]).delete()


class FollowupDeadlineBulkView(APIView):
    """همهٔ تغییرات با هم ذخیره می‌شوند؛ اگر یکی خطا داشته باشد هیچ‌کدام اعمال نمی‌شود."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not _allowed(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=403)
        items = request.data.get('items')
        if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
            return Response({'error': 'تغییری برای ذخیره ارسال نشده است'}, status=400)
        try:
            with transaction.atomic():
                for item in items:
                    _apply(item, request.user)
        except (ValueError, TypeError) as error:
            return Response({'error': str(error)}, status=400)
        return Response({'saved': len(items)})


class FollowupTitleView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({'titles': followup_titles()})

    def post(self, request):
        if not _allowed(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=403)
        kind = str(request.data.get('followup_type') or '')
        if kind not in Rule.FollowupType.values:
            return Response({'error': 'نوع پیگیری نامعتبر است'}, status=400)
        title = str(request.data.get('title') or '').strip()[:120]
        if title:
            FollowupTitle.objects.update_or_create(followup_type=kind, defaults={'title': title})
        else:
            FollowupTitle.objects.filter(followup_type=kind).delete()
        return Response({'titles': followup_titles()})
