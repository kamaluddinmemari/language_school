"""ثبت و گروه‌بندی کلاس‌های مکمل دانش‌آموزان ضعیف.

افراد هم‌سطح، هم‌جنس و هم‌پروتکل در یک جلسهٔ باز مشترک جمع می‌شوند؛ وضعیت پرداخت
خصوصی برای هر عضو جداگانه نگه‌داری و به فهرست درخواست‌های خصوصی/جبرانی همگام می‌شود.
"""
from django.db import transaction
from django.db.models import Q
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.menu_permissions import can_edit_menu
from accounts.models import ClassRequest
from group_classes.models import GroupSession, GroupSessionParticipant, ensure_meetings
from .models import WeakStudent

TAG = '🎯 دانش‌آموز ضعیف'
DEFAULT_CAPACITY = {'workshop': 12, 'private': 6, 'makeup': 6}
PAYMENT_METHODS = {choice for choice, _label in ClassRequest.PaymentMethod.choices}


def _gender_tag(gender):
    return {'female': 'خانم‌ها', 'male': 'آقایان'}.get(gender, 'مختلط')


def _session_type(kind):
    return {
        'workshop': GroupSession.SessionType.WORKSHOP,
        'private': GroupSession.SessionType.PRIVATE_GROUP,
        'makeup': GroupSession.SessionType.MAKEUP,
    }[kind]


def _refresh_notes(gs):
    names = []
    for p in gs.participants.select_related('student'):
        if WeakStudent.objects.filter(student=p.student, extra_group_session=gs).exists():
            names.append(p.student.get_full_name().strip())
    base = gs.notes.split('\n')[0] if gs.notes else ''
    gs.notes = f'{base}\nافراد: ' + '، '.join(names)
    gs.save(update_fields=['notes'])


def _find_open_session(kind, online, level, gender, sessions, payment_status):
    legacy_head = f'{TAG} — {_gender_tag(gender)}'
    head = f'{legacy_head} — {kind}' + (f' — {payment_status}' if kind == 'private' else '')
    eligible_notes = Q(notes__startswith=head)
    # کلاس‌های خصوصی/ورکشاپ ساخته‌شده پیش از افزودن تفکیک وضعیت پرداخت نیز حفظ شوند؛
    # کلاس خصوصی قدیمی با وضعیت پیش‌فرضِ پرداخت‌نشده قابل استفادهٔ مجدد است.
    if kind == 'workshop' or (kind == 'private' and payment_status == ClassRequest.PaymentStatus.UNPAID):
        eligible_notes |= Q(notes=legacy_head) | Q(notes__startswith=f'{legacy_head}\n')
    for gs in GroupSession.objects.filter(
        session_type=_session_type(kind), is_online=online, language_level=level,
        session_count=sessions, status=GroupSession.Status.OPEN,
    ).filter(eligible_notes).order_by('created_at'):
        if gs.seats_left > 0:
            return gs
    return None


def sync_weak_admin_class_requests(gs):
    """همگام‌سازی اعضای کلاس با ردیف‌های گروهیِ پنل خصوصی/جبرانی."""
    weak_rows = list(WeakStudent.objects.filter(extra_group_session=gs).select_related('student'))
    if not weak_rows:
        return
    group_size = len(weak_rows)
    group_key = f'weak-extra-{gs.pk}'
    status_map = {
        GroupSession.Status.OPEN: ClassRequest.Status.PENDING,
        GroupSession.Status.ASSIGNING: ClassRequest.Status.REFERRED,
        GroupSession.Status.CONFIRMED: ClassRequest.Status.CONFIRMED,
        GroupSession.Status.COMPLETED: ClassRequest.Status.COMPLETED,
        GroupSession.Status.REJECTED: ClassRequest.Status.REJECTED,
        GroupSession.Status.CANCELLED: ClassRequest.Status.CANCELLED,
    }
    synced_rows = []
    for weak in weak_rows:
        kind = weak.extra_kind
        if kind not in ('private', 'workshop', 'makeup'):
            continue
        workshop = kind == 'workshop'
        makeup = kind == 'makeup'
        class_type = ClassRequest.ClassType.MAKEUP if (workshop or makeup) else ClassRequest.ClassType.PRIVATE
        if workshop:
            note = f'ثبت موازی از ورکشاپ #{gs.pk} [workshop-blue] [workshop-free] — {TAG}'
        elif makeup:
            note = f'{TAG} — ثبت‌نام خودکار از کلاس جبرانی گروهی #{gs.pk}'
        else:
            note = f'{TAG} — ثبت‌نام خودکار از کلاس خصوصی گروهی #{gs.pk}'
        participant = GroupSessionParticipant.objects.filter(group_session=gs, student=weak.student).first()
        values = {
            'class_type': class_type,
            'group_key': group_key,
            'group_size': group_size,
            'is_online': gs.is_online,
            'meeting_link': gs.meeting_link,
            'language_level': gs.language_level,
            'class_date': gs.class_date,
            'session_duration': gs.session_duration,
            'session_count': gs.session_count,
            'teacher': gs.teacher,
            'status': status_map.get(gs.status, ClassRequest.Status.PENDING),
            'payment_status': participant.payment_status if participant else ClassRequest.PaymentStatus.UNPAID,
            'payment_method': (participant.payment_method or '') if participant else '',
            'payment_reference': (participant.payment_reference or '') if participant else '',
            'payment_confirmed_at': participant.payment_confirmed_at if participant else None,
            'receipt': participant.receipt if participant else None,
            'is_completed': gs.is_completed,
            'completed_at': gs.completed_at,
            'notes': note,
        }
        request_row = ClassRequest.objects.filter(student=weak.student, group_key=group_key).first()
        if not request_row:
            request_row = ClassRequest.objects.filter(student=weak.student, notes=note).first()
        if request_row:
            for field, value in values.items():
                setattr(request_row, field, value)
            request_row.save()
        else:
            request_row = ClassRequest.objects.create(student=weak.student, **values)
        synced_rows.append(request_row)

    # یکسان‌کردن قیمت نمایشی جلسهٔ گروهی با همان تنظیمات رسمی که درخواست خصوصی محاسبه کرده است.
    if gs.session_type == GroupSession.SessionType.PRIVATE_GROUP and synced_rows:
        gs.price_per_session = synced_rows[0].price_per_session
        gs.save(update_fields=['price_per_session', 'updated_at'])


def sync_weak_students_from_group_session(gs):
    """بازتاب ویرایش‌های پنل کلاس اصلی در پیوندها و درخواست‌های دانش‌آموزان ضعیف."""
    kind_by_type = {
        GroupSession.SessionType.WORKSHOP: 'workshop',
        GroupSession.SessionType.PRIVATE_GROUP: 'private',
        GroupSession.SessionType.MAKEUP: 'makeup',
    }
    kind = kind_by_type.get(gs.session_type)
    rows = WeakStudent.objects.filter(extra_group_session=gs)
    if not kind:
        rows.update(extra_kind='', extra_online=False, extra_sessions=0, extra_price=None, extra_group_session=None)
        return
    rows.update(extra_kind=kind, extra_online=gs.is_online, extra_sessions=gs.session_count)
    sync_weak_admin_class_requests(gs)


def unlink_weak_students_from_deleted_group_session(gs):
    """پاک‌کردن تیک و لغو ردیف‌های متناظر پیش از حذف کلاس گروهی از پنل اصلی."""
    rows = list(WeakStudent.objects.filter(extra_group_session=gs).select_related('student'))
    if not rows:
        return
    group_key = f'weak-extra-{gs.pk}'
    for row in rows:
        requests = ClassRequest.objects.filter(student=row.student).filter(
            Q(group_key=group_key) | Q(notes__contains=f'#{gs.pk}')
        )
        for request_row in requests:
            request_row.status = ClassRequest.Status.CANCELLED
            request_row.group_key = ''
            request_row.group_size = 1
            request_row.notes = f'{request_row.notes}\nلغو به‌دلیل حذف کلاس از پنل اصلی'.strip()
            request_row.save(update_fields=['status', 'group_key', 'group_size', 'notes', 'updated_at'])
    WeakStudent.objects.filter(pk__in=[row.pk for row in rows]).update(
        extra_kind='', extra_online=False, extra_sessions=0, extra_price=None, extra_group_session=None,
    )


class WeakStudentExtraView(APIView):
    """POST: {kind: workshop|private|makeup, online, sessions, ...payment fields}; DELETE: لغو پیوند فرد."""
    permission_classes = [IsAuthenticated]

    def _weak(self, pk):
        return WeakStudent.objects.select_related('student').filter(pk=pk, status=WeakStudent.Status.ACTIVE).first()

    def post(self, request, pk):
        if not (can_edit_menu(request.user, 'class-management') or can_edit_menu(request.user, 'group-classes')):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        weak = self._weak(pk)
        if not weak:
            return Response({'error': 'فرد در لیست فعال نیست'}, status=status.HTTP_404_NOT_FOUND)
        if weak.extra_group_session_id:
            return Response({'error': 'این فرد قبلاً در کلاس مکمل ثبت شده است'}, status=status.HTTP_400_BAD_REQUEST)
        kind = request.data.get('kind')
        online = request.data.get('online') in (True, 'true', '1', 1)
        try:
            sessions = int(request.data.get('sessions'))
        except (TypeError, ValueError):
            sessions = 0
        if kind not in ('workshop', 'private', 'makeup') or not 1 <= sessions <= 100:
            return Response({'error': 'نوع کلاس و تعداد جلسات را درست وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)

        payment_status = ClassRequest.PaymentStatus.UNPAID
        payment_method = ''
        payment_reference = ''
        payment_confirmed_at = None
        if kind == 'private':
            payment_status = request.data.get('payment_status', ClassRequest.PaymentStatus.UNPAID)
            if payment_status not in (ClassRequest.PaymentStatus.PAID, ClassRequest.PaymentStatus.UNPAID):
                return Response({'error': 'وضعیت پرداخت خصوصی را مشخص کنید'}, status=status.HTTP_400_BAD_REQUEST)
            if payment_status == ClassRequest.PaymentStatus.PAID:
                payment_method = str(request.data.get('payment_method') or '').strip()
                payment_reference = str(request.data.get('payment_reference') or '').strip()
                payment_confirmed_at = request.data.get('payment_confirmed_at')
                if payment_method not in PAYMENT_METHODS or not payment_confirmed_at:
                    return Response({'error': 'برای پرداخت‌شده، روش پرداخت و تاریخ/ساعت پرداخت الزامی است'}, status=status.HTTP_400_BAD_REQUEST)
                if payment_method == ClassRequest.PaymentMethod.CARD_TO_CARD and not payment_reference:
                    return Response({'error': 'برای پرداخت کارت‌به‌کارت، شناسهٔ پرداخت الزامی است'}, status=status.HTTP_400_BAD_REQUEST)
                from django.utils.dateparse import parse_datetime
                if isinstance(payment_confirmed_at, str):
                    payment_confirmed_at = parse_datetime(payment_confirmed_at)
                if not payment_confirmed_at:
                    return Response({'error': 'تاریخ و ساعت پرداخت معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)

        student = weak.student
        level = weak.level or student.language_level or ''
        gender = getattr(student, 'gender', '') or ''
        with transaction.atomic():
            gs = _find_open_session(kind, online, level, gender, sessions, payment_status)
            created = gs is None
            if created:
                gs = GroupSession.objects.create(
                    session_type=_session_type(kind),
                    title=f'{TAG} {level}' if kind in ('workshop', 'makeup') else '',
                    is_online=online, language_level=level, session_count=sessions,
                    capacity=DEFAULT_CAPACITY[kind], created_by=request.user,
                    price_per_person=0 if kind in ('workshop', 'makeup') else None,
                    notes=f'{TAG} — {_gender_tag(gender)} — {kind}' + (f' — {payment_status}' if kind == 'private' else ''),
                )
            participant, _ = GroupSessionParticipant.objects.get_or_create(
                group_session=gs, student=student,
                defaults={
                    'payment_status': payment_status,
                    'payment_method': payment_method,
                    'payment_reference': payment_reference,
                    'payment_confirmed_at': payment_confirmed_at,
                },
            )
            # به‌روزرسانی قطعی فیلدها برای حالتی که شرکت‌کنندهٔ موجودِ ناسازگار از قبل وجود دارد.
            participant.payment_status = payment_status
            participant.payment_method = payment_method
            participant.payment_reference = payment_reference
            participant.payment_confirmed_at = payment_confirmed_at
            participant.save(update_fields=['payment_status', 'payment_method', 'payment_reference', 'payment_confirmed_at'])
            ensure_meetings(gs)
            weak.extra_kind, weak.extra_online, weak.extra_sessions = kind, online, sessions
            weak.extra_price, weak.extra_group_session = None, gs
            weak.save(update_fields=['extra_kind', 'extra_online', 'extra_sessions', 'extra_price', 'extra_group_session'])
            sync_weak_admin_class_requests(gs)
            _refresh_notes(gs)
        count = gs.participants.count()
        return Response({
            'ok': True, 'group_session_id': gs.id, 'created': created, 'participants': count,
            'message': (f'کلاس جدید ساخته شد و {student.get_full_name()} با برچسب دانش‌آموز ضعیف در فهرست اداری ثبت شد.' if created
                        else f'{student.get_full_name()} به کلاس هم‌سطح، هم‌جنس و هم‌پروتکل موجود اضافه شد؛ کلاس {count} نفره و فهرست اداری همگام شد.'),
        })

    def delete(self, request, pk):
        if not (can_edit_menu(request.user, 'class-management') or can_edit_menu(request.user, 'group-classes')):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        weak = self._weak(pk)
        if not weak or not weak.extra_group_session_id:
            return Response({'error': 'ثبتی وجود ندارد'}, status=status.HTTP_404_NOT_FOUND)
        gs = weak.extra_group_session
        part = GroupSessionParticipant.objects.filter(group_session=gs, student=weak.student).first()
        group_key = f'weak-extra-{gs.pk}'
        note_prefixes = [
            f'ثبت موازی از ورکشاپ #{gs.pk} [workshop-blue] [workshop-free] — {TAG}',
            f'{TAG} — ثبت‌نام خودکار از کلاس خصوصی گروهی #{gs.pk}',
            f'{TAG} — ثبت‌نام خودکار از کلاس جبرانی گروهی #{gs.pk}',
        ]
        with transaction.atomic():
            linked_requests = ClassRequest.objects.filter(student=weak.student).filter(
                Q(group_key=group_key) | Q(notes__in=note_prefixes)
            )
            for request_row in linked_requests:
                request_row.status = ClassRequest.Status.CANCELLED
                request_row.group_key = ''
                request_row.group_size = 1
                request_row.notes = f'{request_row.notes}\nلغو از بخش دانش‌آموزان ضعیف'.strip()
                request_row.save(update_fields=['status', 'group_key', 'group_size', 'notes', 'updated_at'])
            if part:
                part.delete()
            weak.extra_kind, weak.extra_online, weak.extra_sessions, weak.extra_price, weak.extra_group_session = '', False, 0, None, None
            weak.save(update_fields=['extra_kind', 'extra_online', 'extra_sessions', 'extra_price', 'extra_group_session'])
            if gs.participants.exists():
                sync_weak_admin_class_requests(gs)
                _refresh_notes(gs)
            else:
                gs.delete()
        return Response({'ok': True, 'message': f'ثبت کلاس {weak.student.get_full_name().strip()} از فهرست فعال لغو شد؛ سابقهٔ اداری در بایگانی لغوشده باقی می‌ماند.'})
