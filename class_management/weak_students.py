"""
ثبت و پیگیری دانش‌آموزان ضعیف: لیست، جست‌وجوی پیش‌گویانه، ثبت نتایج جلسات، خروج خودکار با رسیدن به حد مطلوب،
بایگانی و هشدار بازگشت، و برنامهٔ تمرین ۱۵ جلسه‌ای.
"""
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.menu_permissions import can_edit_menu, can_view_menu
from group_classes.models import GroupSessionParticipant
from .models import (
    ClassSlot, ClassSlotEnrollment, Term, WeakStudent, WeakStudentSession, WeakStudentSetting,
    get_current_term, infer_age_group_from_level,
)
from .models import WeakStudentDelivery, WeakStudentParentCall
from .weak_plan import SESSION_COUNT, build_plan, quiz_session_map
from .weak_schedule import delivery_info, delivery_stats, jal_dt, plan_target
from .teacher_status import teacher_display as _teacher_display

AGE_LABELS = {'kids': 'کودکان', 'teen': 'نوجوانان', 'adult': 'بزرگسالان'}


def _score(value, default=None):
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return number if 0 <= number <= 100 else default


def _enrollment(student_id, term_id):
    """ثبت‌نام فرد در ترم؛ قطعی بر ردیف خاکستری (انتقالیِ هنوز ثبت‌نام‌نشده) مقدم است."""
    return ClassSlotEnrollment.objects.filter(
        student_id=student_id, class_slot__term_id=term_id, payment_verified=True,
    ).select_related('class_slot').order_by('is_carryover', '-carryover_confirmed', 'id').first()


def _archive(student_id, exclude_id=None):
    qs = WeakStudent.objects.filter(student_id=student_id, status=WeakStudent.Status.REMOVED).select_related('term')
    if exclude_id:
        qs = qs.exclude(pk=exclude_id)
    return [{
        'term': w.term.title, 'level': w.level, 'reason': 'رسیدن به حد مطلوب' if w.removal_reason == 'target_reached' else 'حذف دستی',
        'removed_at': w.removed_at.date().isoformat() if w.removed_at else '',
    } for w in qs.order_by('-removed_at')[:5]]


def serialize(w, with_archive=False, memo=None, with_delivery=False):
    slot = w.class_slot
    extra_participant = None
    if w.extra_group_session_id:
        extra_participant = GroupSessionParticipant.objects.filter(
            group_session_id=w.extra_group_session_id, student_id=w.student_id,
        ).only('payment_status').first()
    sessions = [{
        'session_no': s.session_no, 'score': s.score, 'exercises_done': s.exercises_done, 'note': s.note,
        'quiz1_done': s.quiz1_done, 'quiz1_score': s.quiz1_score,
        'quiz2_done': s.quiz2_done, 'quiz2_score': s.quiz2_score,
    } for s in w.sessions.all()]
    parent_calls = [{
        'session_no': c.session_no, 'at': jal_dt(c.called_at), 'no_answer': c.no_answer,
        'by': c.called_by.get_full_name().strip() if c.called_by_id else '',
    } for c in w.calls.select_related('called_by').all()]
    latest = sessions[-1]['score'] if sessions else None
    span = max(1, w.target_score - w.start_score)
    # پیشرفت از میانگین نمرهٔ جلسات و کویزهای تکمیل‌شده حساب می‌شود؛ بنابراین
    # نمره‌های کویز مستقیماً در سنجش پیشرفت فرد اثر دارند.
    outcomes = [s['score'] for s in sessions]
    outcomes.extend(
        s[key] for s in sessions for done, key in (('quiz1_done', 'quiz1_score'), ('quiz2_done', 'quiz2_score'))
        if s[done] and s[key] is not None
    )
    current = round(sum(outcomes) / len(outcomes)) if outcomes else w.start_score
    group = infer_age_group_from_level(w.level) if w.level else ''
    data = {
        'id': w.id, 'student_id': w.student_id, 'name': w.student.get_full_name().strip(),
        'first_name': w.student.first_name, 'last_name': w.student.last_name,
        'national_code': w.student.national_code or '', 'phone': w.student.phone or '',
        'term_id': w.term_id, 'term_title': w.term.title,
        'class_slot_id': w.class_slot_id, 'class_number': slot.number if slot else None,
        'day': slot.day_type_display if slot else '', 'time_slot': slot.time_slot if slot else '',
        'teacher': _teacher_display(slot) if slot else '',
        'extra_kind': w.extra_kind, 'extra_online': w.extra_online, 'extra_sessions': w.extra_sessions,
        'extra_payment_status': extra_participant.payment_status if extra_participant else '',
        'extra_price': w.extra_price, 'extra_group_session_id': w.extra_group_session_id,
        'gender': getattr(w.student, 'gender', '') or '',
        'level': w.level, 'age_group': group, 'age_group_label': AGE_LABELS.get(group, 'نامشخص'),
        'start_score': w.start_score, 'target_score': w.target_score,
        'status': w.status, 'removal_reason': w.removal_reason, 'note': w.note,
        'created_at': w.created_at.date().isoformat(), 'removed_at': w.removed_at.date().isoformat() if w.removed_at else '',
        'sessions': sessions, 'latest_score': latest,
        'parent_calls': parent_calls,
        'progress_score': current,
        'progress_percent': max(0, min(100, round((current - w.start_score) * 100 / span))),
    }
    data['plan_sessions'] = w.plan_sessions
    data['delivery_stats'] = delivery_stats(w)
    if with_delivery and w.status == WeakStudent.Status.ACTIVE:
        data['delivery'] = delivery_info(w, memo)
    if with_archive:
        data['previously_weak'] = _archive(w.student_id, w.id)
    return data


def carry_forward(term):
    """ضعیف‌های فعالِ ترم‌های قبل تا حذف‌نشدن در ترم جدید ادامه می‌یابند (فقط اگر در این ترم ثبت‌نام دارند)."""
    old = WeakStudent.objects.filter(status=WeakStudent.Status.ACTIVE).exclude(term_id=term.pk).filter(
        term__start_date__lt=term.start_date,
    ).select_related('student', 'term').prefetch_related('sessions')
    taken = set(WeakStudent.objects.filter(term=term, status=WeakStudent.Status.ACTIVE).values_list('student_id', flat=True))
    setting = WeakStudentSetting.get()
    for record in old:
        if record.student_id in taken:
            continue
        enrollment = _enrollment(record.student_id, term.pk)
        if not enrollment:
            continue
        last = record.sessions.order_by('-session_no').first()
        with transaction.atomic():
            WeakStudent.objects.create(
                student_id=record.student_id, term=term, class_slot=enrollment.class_slot,
                level=enrollment.class_slot.assigned_level or '',
                start_score=last.score if last else record.start_score, target_score=record.target_score or setting.target_score,
                note=record.note, created_by=record.created_by,
            )
            record.status = WeakStudent.Status.CARRIED
            record.save(update_fields=['status'])
        taken.add(record.student_id)


def _can_view(user):
    return can_view_menu(user, 'class-management')


def _term_from(request):
    raw = request.query_params.get('term') or request.data.get('term_id')
    if raw:
        try:
            return Term.objects.filter(pk=int(raw)).first()
        except (TypeError, ValueError):
            return None
    return get_current_term()


class WeakStudentListView(APIView):
    """GET ?term=&status=active|removed|all&class_slot= ، POST ثبت دانش‌آموز ضعیف."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _can_view(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        term = _term_from(request)
        if not term:
            return Response({'error': 'ترم پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        which = request.query_params.get('status') or 'active'
        qs = WeakStudent.objects.select_related('student', 'term', 'class_slot').prefetch_related('sessions', 'deliveries', 'calls__called_by')
        if which == 'removed':
            qs = qs.filter(status=WeakStudent.Status.REMOVED)  # بایگانی همهٔ ترم‌ها
        else:
            if can_edit_menu(request.user, 'class-management') and term.start_date:
                carry_forward(term)
            qs = qs.filter(term=term)
            qs = qs.filter(status__in=['active', 'carried']) if which == 'all' else qs.filter(status=WeakStudent.Status.ACTIVE)
        if request.query_params.get('class_slot'):
            qs = qs.filter(class_slot_id=request.query_params['class_slot'])
        if which != 'removed' and (can_edit_menu(request.user, 'class-management') or can_edit_menu(request.user, 'group-classes')):
            from group_classes.models import GroupSession
            from .weak_extra import sync_weak_admin_class_requests
            linked_session_ids = qs.filter(extra_group_session__isnull=False).values_list('extra_group_session_id', flat=True).distinct()
            for group_session in GroupSession.objects.filter(pk__in=linked_session_ids):
                sync_weak_admin_class_requests(group_session)
        setting = WeakStudentSetting.get()
        memo = {}
        return Response({
            'term': {'id': term.pk, 'title': term.title},
            'settings': {'start_score': setting.start_score, 'target_score': setting.target_score},
            'rows': [serialize(w, with_archive=(which != 'removed'), memo=memo, with_delivery=True) for w in qs.order_by('class_slot__number', 'student__last_name')],
        })

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        term = _term_from(request)
        User = get_user_model()
        student = User.objects.filter(pk=request.data.get('student_id'), role='student').first()
        if not term or not student:
            return Response({'error': 'دانش‌آموز یا ترم پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if WeakStudent.objects.filter(student=student, term=term, status=WeakStudent.Status.ACTIVE).exists():
            return Response({'error': 'این فرد قبلاً در لیست دانش‌آموزان ضعیف این ترم ثبت شده است'}, status=status.HTTP_400_BAD_REQUEST)
        enrollment = _enrollment(student.pk, term.pk)
        slot = enrollment.class_slot if enrollment else ClassSlot.objects.filter(pk=request.data.get('class_slot_id'), term=term).first()
        if not slot:
            return Response({'error': 'این فرد در این ترم کلاسی ندارد؛ کلاس را انتخاب کنید'}, status=status.HTTP_400_BAD_REQUEST)
        setting = WeakStudentSetting.get()
        start = _score(request.data.get('start_score'), setting.start_score)
        target = _score(request.data.get('target_score'), setting.target_score)
        if start >= target:
            return Response({'error': 'حد ابتدایی باید کمتر از حد مطلوب باشد'}, status=status.HTTP_400_BAD_REQUEST)
        weak = WeakStudent.objects.create(
            student=student, term=term, class_slot=slot, level=slot.assigned_level or '',
            start_score=start, target_score=target, note=str(request.data.get('note') or '')[:2000], created_by=request.user,
        )
        return Response(serialize(weak, with_archive=True), status=status.HTTP_201_CREATED)


class WeakStudentSearchView(APIView):
    """جست‌وجوی پیش‌گویانه با نام/نام‌خانوادگی، سطح، کد ملی یا موبایل میان ثبت‌نام‌های ترم."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _can_view(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        term = _term_from(request)
        tokens = [t for t in str(request.query_params.get('q') or '').replace('ي', 'ی').replace('ك', 'ک').split() if t]
        if not term or not tokens:
            return Response({'results': []})
        qs = ClassSlotEnrollment.objects.filter(
            class_slot__term=term, payment_verified=True, student__role='student',
        ).select_related('student', 'class_slot')
        for token in tokens[:5]:
            qs = qs.filter(
                Q(student__first_name__icontains=token) | Q(student__last_name__icontains=token)
                | Q(student__national_code__icontains=token) | Q(student__phone__icontains=token)
                | Q(class_slot__assigned_level__iexact=token),
            )
        active = set(WeakStudent.objects.filter(term=term, status='active').values_list('student_id', flat=True))
        seen, results = set(), []
        for e in qs.order_by('is_carryover', 'student__last_name')[:80]:
            if e.student_id in seen:
                continue
            seen.add(e.student_id)
            slot = e.class_slot
            results.append({
                'student_id': e.student_id, 'name': e.student.get_full_name().strip(),
                'national_code': e.student.national_code or '', 'phone': e.student.phone or '',
                'level': slot.assigned_level or '', 'class_number': slot.number, 'class_slot_id': slot.pk,
                'day': slot.day_type_display or '', 'time_slot': slot.time_slot or '', 'teacher': _teacher_display(slot),
                'already_weak': e.student_id in active, 'previously_weak': _archive(e.student_id),
            })
            if len(results) >= 15:
                break
        return Response({'results': results})


class WeakStudentDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        weak = WeakStudent.objects.select_related('student', 'term', 'class_slot').filter(pk=pk).first()
        if not weak:
            return Response({'error': 'پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        data = request.data
        if 'note' in data:
            weak.note = str(data.get('note') or '')[:2000]
        start, target = _score(data.get('start_score'), weak.start_score), _score(data.get('target_score'), weak.target_score)
        if start >= target:
            return Response({'error': 'حد ابتدایی باید کمتر از حد مطلوب باشد'}, status=status.HTTP_400_BAD_REQUEST)
        weak.start_score, weak.target_score = start, target
        if data.get('class_slot_id'):
            slot = ClassSlot.objects.filter(pk=data['class_slot_id'], term_id=weak.term_id).first()
            if not slot:
                return Response({'error': 'کلاس انتخابی در همین ترم نیست'}, status=status.HTTP_400_BAD_REQUEST)
            weak.class_slot, weak.level = slot, slot.assigned_level or ''
        weak.save()
        return Response(serialize(weak, with_archive=True))

    def delete(self, request, pk):
        """حذف کامل ردیف (برای ثبت اشتباه) — برخلاف «خروج» در بایگانی هم نمی‌ماند."""
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        weak = WeakStudent.objects.filter(pk=pk).first()
        if not weak:
            return Response({'error': 'پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if weak.extra_group_session_id:
            return Response({'error': 'ابتدا ثبت او در کلاس ورکشاپ/خصوصی را لغو کنید (تیک ستون ورکشاپ/خصوصی)'}, status=status.HTTP_400_BAD_REQUEST)
        weak.delete()
        return Response({'ok': True})


class WeakStudentRemoveView(APIView):
    """خروج دستی از لیست (می‌ماند در بایگانی)."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        weak = WeakStudent.objects.filter(pk=pk, status=WeakStudent.Status.ACTIVE).first()
        if not weak:
            return Response({'error': 'فرد در لیست فعال نیست'}, status=status.HTTP_404_NOT_FOUND)
        weak.status, weak.removal_reason, weak.removed_at = WeakStudent.Status.REMOVED, 'manual', timezone.now()
        weak.save(update_fields=['status', 'removal_reason', 'removed_at'])
        return Response({'ok': True})


class WeakStudentResultView(APIView):
    """ثبت نتیجهٔ یک جلسه؛ با رسیدن به حد مطلوب فرد خودکار از لیست خارج می‌شود."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        weak = WeakStudent.objects.select_related('student', 'term', 'class_slot').filter(pk=pk, status=WeakStudent.Status.ACTIVE).first()
        if not weak:
            return Response({'error': 'فرد در لیست فعال نیست'}, status=status.HTTP_404_NOT_FOUND)
        try:
            number = int(request.data.get('session_no'))
        except (TypeError, ValueError):
            number = 0
        score = _score(request.data.get('score'))
        if not 1 <= number <= SESSION_COUNT or score is None:
            return Response({'error': 'شمارهٔ جلسه (۱ تا ۱۵) و نمرهٔ ۰ تا ۱۰۰ را درست وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)
        quiz_session_numbers = {session: quiz for quiz, session in quiz_session_map(weak.plan_sessions).items()}
        quiz_updates = {}
        for quiz_no in (1, 2):
            done_key, score_key = f'quiz{quiz_no}_done', f'quiz{quiz_no}_score'
            if quiz_session_numbers.get(number) != quiz_no:
                continue
            if done_key not in request.data and score_key not in request.data:
                continue
            raw_done = request.data.get(done_key, False)
            done = raw_done is True or str(raw_done).strip().lower() in ('1', 'true', 'yes', 'on')
            quiz_score = _score(request.data.get(score_key)) if done else None
            if done and quiz_score is None:
                return Response({'error': f'برای کویز {quiz_no} نمرهٔ ۰ تا ۱۰۰ وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)
            quiz_updates[done_key] = done
            quiz_updates[score_key] = quiz_score
        with transaction.atomic():
            WeakStudentSession.objects.update_or_create(weak=weak, session_no=number, defaults={
                'score': score, 'exercises_done': bool(request.data.get('exercises_done')),
                'note': str(request.data.get('note') or '')[:300],
            })
            session = WeakStudentSession.objects.get(weak=weak, session_no=number)
            if quiz_updates:
                for field, value in quiz_updates.items():
                    setattr(session, field, value)
                session.save(update_fields=list(quiz_updates))
            last = weak.sessions.order_by('-session_no').first()
            graduated = last.score >= weak.target_score
            if graduated:
                weak.status, weak.removal_reason, weak.removed_at = WeakStudent.Status.REMOVED, 'target_reached', timezone.now()
                weak.save(update_fields=['status', 'removal_reason', 'removed_at'])
        weak = WeakStudent.objects.select_related('student', 'term', 'class_slot').prefetch_related('sessions').get(pk=weak.pk)
        payload = serialize(weak)
        if graduated:
            payload['alert'] = (f'🎉 {payload["name"]} به حد مطلوب ({weak.target_score}) رسید و از لیست دانش‌آموزان ضعیف خارج شد؛ '
                                'از این پس در لیست کلاس مثل دانش‌آموز عادی نمایش داده می‌شود. نام او در بایگانی می‌ماند.')
        return Response(payload)


class WeakStudentPlanView(APIView):
    """GET ?id= (یک نفر) یا ?class_slot= (همهٔ ضعیف‌های فعال آن کلاس): برنامهٔ تمرین ۱۵ جلسه‌ای قابل چاپ."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _can_view(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        qs = WeakStudent.objects.filter(status=WeakStudent.Status.ACTIVE).select_related('student', 'term', 'class_slot').prefetch_related('sessions', 'deliveries')
        if request.query_params.get('id'):
            qs = qs.filter(pk=request.query_params['id'])
        elif request.query_params.get('class_slot'):
            qs = qs.filter(class_slot_id=request.query_params['class_slot'])
        else:
            return Response({'error': 'شناسهٔ فرد یا کلاس لازم است'}, status=status.HTTP_400_BAD_REQUEST)
        plans = []
        count = 8 if str(request.query_params.get('count') or '15') == '8' else 15
        for w in qs.order_by('student__last_name'):
            if w.plan_sessions != count:
                w.plan_sessions = count
                w.save(update_fields=['plan_sessions'])
            target = plan_target(w, count)
            plan = build_plan(target['level'], count)
            plan.update({k: target[k] for k in ('term_title', 'basis', 'level', 'term_start')})
            for item in plan['sessions']:
                item['session_date'] = target['dates'][item['session_no'] - 1]
                item['due_date'] = target['due'][item['session_no'] - 1]
            done = {s.session_no: s for s in w.sessions.all()}
            for item in plan['sessions']:
                if item['session_no'] in done:
                    result = done[item['session_no']]
                    item['result'] = {
                        'score': result.score, 'exercises_done': result.exercises_done,
                        'quiz1_done': result.quiz1_done, 'quiz1_score': result.quiz1_score,
                        'quiz2_done': result.quiz2_done, 'quiz2_score': result.quiz2_score,
                    }
            ser = serialize(w)
            ser['first_name'], ser['last_name'] = w.student.first_name, w.student.last_name
            plans.append({'student': ser, 'plan': plan})
        return Response({'plans': plans})


class WeakStudentSettingView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        s = WeakStudentSetting.get()
        return Response({'start_score': s.start_score, 'target_score': s.target_score})

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        s = WeakStudentSetting.get()
        start, target = _score(request.data.get('start_score'), s.start_score), _score(request.data.get('target_score'), s.target_score)
        if start >= target:
            return Response({'error': 'حد ابتدایی باید کمتر از حد مطلوب باشد'}, status=status.HTTP_400_BAD_REQUEST)
        s.start_score, s.target_score = start, target
        s.save()
        return Response({'start_score': s.start_score, 'target_score': s.target_score})


class WeakStudentDeliveryView(APIView):
    """POST {session_no, status: delivered|not_delivered|''}: ثبت/پاک‌کردن وضعیت تحویل تکلیف آن جلسه."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not (can_edit_menu(request.user, 'class-management') or can_edit_menu(request.user, 'followups')):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        weak = WeakStudent.objects.select_related('student', 'term', 'class_slot').filter(pk=pk, status=WeakStudent.Status.ACTIVE).first()
        if not weak:
            return Response({'error': 'فرد در لیست فعال نیست'}, status=status.HTTP_404_NOT_FOUND)
        try:
            session_no = int(request.data.get('session_no'))
        except (TypeError, ValueError):
            return Response({'error': 'شمارهٔ جلسه نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        value = request.data.get('status') or ''
        if value not in ('', 'delivered', 'not_delivered') or not 1 <= session_no <= 15:
            return Response({'error': 'وضعیت نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        if value:
            WeakStudentDelivery.objects.update_or_create(weak=weak, session_no=session_no, defaults={'status': value, 'recorded_by': request.user})
        else:
            WeakStudentDelivery.objects.filter(weak=weak, session_no=session_no).delete()
        weak = WeakStudent.objects.select_related('student', 'term', 'class_slot').prefetch_related('sessions', 'deliveries', 'calls__called_by').get(pk=pk)
        return Response(serialize(weak, with_delivery=True))


class WeakStudentParentCallView(APIView):
    """POST {session_no}: ثبت تماس با والدین با تاریخ و ساعت خودکار؛ فقط وقتی تکلیف همان جلسه «تحویل نشد» باشد."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not (can_edit_menu(request.user, 'class-management') or can_edit_menu(request.user, 'followups')):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        weak = WeakStudent.objects.select_related('student', 'term', 'class_slot').filter(pk=pk, status=WeakStudent.Status.ACTIVE).first()
        if not weak:
            return Response({'error': 'فرد در لیست فعال نیست'}, status=status.HTTP_404_NOT_FOUND)
        try:
            session_no = int(request.data.get('session_no'))
        except (TypeError, ValueError):
            return Response({'error': 'شمارهٔ جلسه نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        raw_exercises_done = request.data.get('exercises_done')
        explicitly_not_done = raw_exercises_done is False or str(raw_exercises_done).strip().lower() in ('0', 'false', 'no', 'off')
        result_not_done = WeakStudentSession.objects.filter(
            weak=weak, session_no=session_no, exercises_done=False,
        ).exists()
        delivery_not_done = WeakStudentDelivery.objects.filter(
            weak=weak, session_no=session_no, status='not_delivered',
        ).exists()
        if not (explicitly_not_done or result_not_done or delivery_not_done):
            return Response({'error': 'برای ثبت تماس، تیک «تمرین‌ها انجام شد» را بردارید یا وضعیت تحویل را «تحویل داده نشد» ثبت کنید'}, status=status.HTTP_400_BAD_REQUEST)
        if explicitly_not_done:
            result = WeakStudentSession.objects.filter(weak=weak, session_no=session_no).first()
            if result and result.exercises_done:
                result.exercises_done = False
                result.save(update_fields=['exercises_done', 'recorded_at'])
        WeakStudentParentCall.objects.create(weak=weak, session_no=session_no, called_by=request.user, no_answer=bool(request.data.get('no_answer')))
        weak = WeakStudent.objects.select_related('student', 'term', 'class_slot').prefetch_related('sessions', 'deliveries', 'calls__called_by').get(pk=pk)
        return Response(serialize(weak, with_delivery=True))
