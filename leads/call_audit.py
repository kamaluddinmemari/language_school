"""کنترل تماس‌های پیگیری: نمونه‌گیری تصادفی برای رضایت‌سنجی و هشدارهای مشکوک (فقط مدیر)."""
import datetime as dt
import math
import random

from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from .models import CallAudit, CallNote, DebtorFollowup, NewLeadFollowup, UnregisteredStudentFollowup, _jalali

BURST_COUNT, BURST_MINUTES = 5, 3
NO_ANSWER_WORDS = ('جواب نداد', 'پاسخگو نبود', 'جوابگو نبود')


def _person(obj):
    if obj is None:
        return '', ''
    name = f'{getattr(obj, "first_name", "") or ""} {getattr(obj, "last_name", "") or ""}'.strip()
    return name, getattr(obj, 'phone', '') or ''


def collect_calls(start, end):
    """همهٔ تماس‌های ثبت‌شدهٔ بازه از همهٔ فهرست‌های پیگیری."""
    from class_management.models import ClassSurveyResponse, DropoutExtractFollowUp, MissedExamFollowup, WeakStudentParentCall
    calls = []

    def add(category, source_id, user_id, at, name, phone, no_answer=False, note=''):
        if user_id and at:
            calls.append({'category': category, 'source_id': source_id, 'employee': user_id, 'at': at,
                          'name': name, 'phone': phone, 'no_answer': bool(no_answer), 'note': (note or '').strip()})

    window = (start, end)
    for f in NewLeadFollowup.objects.filter(followed_up_at__range=window).select_related('lead'):
        category = 'تعیین سطح' if f.lead.lt_listed_at else 'لیست انتظار'
        add(category, f.lead_id, f.followed_up_by_id, f.followed_up_at, *_person(f.lead), f.lead.no_response)
    for model, field, category in ((UnregisteredStudentFollowup, 'student', 'ثبت‌نام‌نشده'), (DebtorFollowup, 'debtor', 'بدهکار')):
        for f in model.objects.filter(followed_up_at__range=window).select_related(field):
            add(category, getattr(f, f'{field}_id'), f.followed_up_by_id, f.followed_up_at, *_person(getattr(f, field)),
                any(w in (f.note or '') for w in NO_ANSWER_WORDS), f.note)
    for f in WeakStudentParentCall.objects.filter(called_at__range=window).select_related('weak__student'):
        add('دانش‌آموز ضعیف', f.weak_id, f.called_by_id, f.called_at, *_person(f.weak.student), f.no_answer)
    for f in ClassSurveyResponse.objects.filter(contacted_at__range=window).select_related('student'):
        add('نظرسنجی', f.pk, f.updated_by_id or f.assigned_to_id, f.contacted_at, *_person(f.student), f.call_status == 'no_answer')
    for f in MissedExamFollowup.objects.filter(contacted_at__range=window):
        add('امتحان نداده', f.pk, f.completed_by_id or f.assigned_to_id, f.contacted_at, *_person(f), f.no_answer)
    dropouts = list(DropoutExtractFollowUp.objects.filter(contacted_at__range=window))
    people = {u.national_code: u for u in User.objects.filter(national_code__in=[d.national_code for d in dropouts if d.national_code])}
    for f in dropouts:
        add('ریزشی', f.pk, f.updated_by_id or f.assigned_to_id, f.contacted_at, *_person(people.get(f.national_code)), f.no_answer, f.note)
    return calls


def flags(calls, sample_rows):
    """آمار هر کارمند و نشانه‌های مشکوک (برای بررسی مدیر، نه اثبات تقلب)."""
    by_user = {}
    for c in calls:
        by_user.setdefault(c['employee'], []).append(c)
    team = sum(c['no_answer'] for c in calls) / len(calls) if calls else 0
    result = {}
    for user_id, rows in by_user.items():
        times = sorted(c['at'] for c in rows)
        bursts = sum(1 for i in range(len(times) - BURST_COUNT + 1)
                     if times[i + BURST_COUNT - 1] - times[i] <= dt.timedelta(minutes=BURST_MINUTES))
        people, notes = {}, {}
        for c in rows:
            people.setdefault((c['category'], c['source_id']), []).append(c)
            if c['note'] and not any(w in c['note'] for w in NO_ANSWER_WORDS):
                notes[c['note']] = notes.get(c['note'], 0) + 1
        single = sum(1 for v in people.values() if len(v) == 1 and v[0]['no_answer'])
        rate = sum(c['no_answer'] for c in rows) / len(rows)
        repeated = max(notes.values(), default=0)
        denied = sum(1 for s in sample_rows if s.employee_id == user_id and s.feedback == 'not_contacted')
        warnings = []
        if bursts:
            warnings.append(f'ثبت پشت‌سرهم: {BURST_COUNT} مورد یا بیشتر در {BURST_MINUTES} دقیقه')
        if len(rows) >= 10 and rate >= 0.3 and rate > team * 1.5:
            warnings.append('نسبت «پاسخگو نبود» خیلی بالاتر از میانگین تیم')
        if repeated >= 3:
            warnings.append(f'یک یادداشت {repeated} بار تکرار شده')
        if denied:
            warnings.append(f'{denied} نفر گفته‌اند با آن‌ها تماس گرفته نشده')
        result[user_id] = {'calls': len(rows), 'people': len(people), 'no_answer_percent': round(rate * 100),
                           'single_no_answer': single, 'warnings': warnings}
    return result


class CallAuditView(APIView):
    """GET: آمار و نمونه‌ها. POST action=sample (percent) یا feedback (id, feedback, note)."""
    permission_classes = [IsAuthenticated]

    def _range(self, data):
        try:
            days = max(1, min(90, int(data.get('days') or 7)))
        except (TypeError, ValueError):
            days = 7
        end = timezone.now()
        return end - dt.timedelta(days=days), end

    def get(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر'}, status=403)
        start, end = self._range(request.query_params)
        samples = list(CallAudit.objects.filter(called_at__range=(start, end)).select_related('employee').order_by('employee_id', '-called_at'))
        stats = flags(collect_calls(start, end), samples)
        names = {u.pk: u.get_full_name() or u.username for u in User.objects.filter(pk__in=list(stats) + [s.employee_id for s in samples])}
        notes = CallNote.objects.filter(created_at__range=(start, end)).select_related('user').order_by('-created_at')[:100]
        return Response({
            'notes': [{'id': n.pk, 'employee': n.user.get_full_name() or n.user.username, 'note': n.note, 'at': _jalali(n.created_at)} for n in notes],
            'employees': [{'id': k, 'name': names.get(k, ''), **v} for k, v in stats.items()],
            'samples': [{'id': s.pk, 'employee': names.get(s.employee_id, ''), 'name': s.name, 'phone': s.phone,
                         'category': s.category, 'called_at': _jalali(s.called_at), 'feedback': s.feedback, 'note': s.note} for s in samples],
        })

    def post(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر'}, status=403)
        data = request.data
        if data.get('action') == 'feedback':
            value = data.get('feedback') or ''
            if value not in dict(CallAudit.FEEDBACK) and value != '':
                return Response({'error': 'بازخورد نامعتبر'}, status=400)
            updated = CallAudit.objects.filter(pk=data.get('id')).update(feedback=value, note=str(data.get('note') or '')[:300])
            return Response({'updated': updated})
        try:
            percent = max(1, min(100, int(data.get('percent') or 10)))
        except (TypeError, ValueError):
            return Response({'error': 'درصد نامعتبر'}, status=400)
        start, end = self._range(data)
        per_user = {}
        for c in collect_calls(start, end):
            if c['phone']:  # هر فرد فقط یک‌بار
                per_user.setdefault(c['employee'], {})[(c['category'], c['source_id'])] = c
        existing = list(CallAudit.objects.filter(called_at__range=(start, end)).values_list('employee_id', 'category', 'source_id'))
        taken = set(existing)
        added = 0
        rng = random.SystemRandom()
        for user_id, people in per_user.items():
            # سهم کل بازه درصدی از افراد است؛ اجرای دوباره نمونهٔ اضافه نمی‌سازد
            need = math.ceil(len(people) * percent / 100) - sum(1 for e in existing if e[0] == user_id)
            pool = [c for key, c in people.items() if (user_id, *key) not in taken]
            for c in rng.sample(pool, max(0, min(need, len(pool)))):
                CallAudit.objects.create(employee_id=user_id, category=c['category'], source_id=c['source_id'],
                                         name=c['name'], phone=c['phone'], called_at=c['at'])
                added += 1
        return Response({'added': added})
