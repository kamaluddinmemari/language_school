from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from datetime import timedelta
from django.db import transaction
from django.db.models import Case, IntegerField, Q, Value, When
from accounts.models import ClassRequest, User
from notifications.utils import send_notification
from classes.models import ClassSession, PrintedClassRequest, ensure_sessions
from .serializers import (
    ClassRequestAdminSerializer,
    ClassRequestAdminCreateSerializer,
    ClassRequestCreateSerializer,
    ClassRequestTeacherSerializer,
    ClassRequestStudentSerializer,
    ClassSessionSerializer,
)
from accounts.menu_permissions import can_view_menu


def _private_class_queue_ordering(queryset):
    """صف پنل: «فوری»ها (خصوصیِ پرداخت‌شده/جبرانی) اول، بعد پرداخت‌شده‌ها/جبرانی‌ها، خصوصیِ پرداخت‌نشده بعد؛ قدیمی به جدید."""
    queue_group = Case(
        When(sequence_warning=True, then=Value(-2)),
        When(force_last=True, then=Value(3)),
        When(
            Q(is_urgent=True) & (
                Q(class_type=ClassRequest.ClassType.MAKEUP)
                | Q(class_type=ClassRequest.ClassType.PRIVATE, payment_status=ClassRequest.PaymentStatus.PAID)
            ),
            then=Value(-1),
        ),
        When(
            Q(class_type=ClassRequest.ClassType.MAKEUP)
            | Q(payment_status=ClassRequest.PaymentStatus.PAID),
            then=Value(0),
        ),
        When(class_type=ClassRequest.ClassType.PRIVATE, then=Value(1)),
        default=Value(2),
        output_field=IntegerField(),
    )
    return queryset.annotate(_private_queue_group=queue_group).order_by(
        '_private_queue_group', 'created_at', 'id'
    )


class PendingPrivateClassRequestsView(generics.ListAPIView):
    """
    GET: خواسته‌ی «پاپ‌آپ درخواست کلاس خصوصیِ جدید در صفحه‌ی اصلی پنل ادمین» — فقط
    درخواست‌های کلاسِ خصوصیِ در-انتظار که هنوز مدیر ندیده/نبسته (seen_by_admin=False).
    """
    permission_classes = [IsAuthenticated]
    serializer_class = ClassRequestAdminSerializer

    def get_queryset(self):
        if self.request.user.role not in ('admin', 'evaluator', 'office', 'employee'):
            return ClassRequest.objects.none()
        return ClassRequest.objects.filter(
            class_type=ClassRequest.ClassType.PRIVATE,
            status=ClassRequest.Status.PENDING,
            seen_by_admin=False,
        ).order_by('-created_at')


class MarkClassRequestsSeenView(APIView):
    """POST: با زدن دکمه‌ی «بستن» روی پاپ‌آپ، همین درخواست‌ها seen_by_admin=True می‌شوند تا دیگر خودکار باز نشوند"""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if request.user.role not in ('admin', 'evaluator', 'office', 'employee'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        ids = request.data.get('ids') or []
        ClassRequest.objects.filter(id__in=ids).update(seen_by_admin=True)
        return Response({'message': 'علامت‌گذاری شد'})


class PrintedClassRequestsView(APIView):
    """GET: شناسهٔ درخواست‌های چاپ‌شده. POST {ids}: ثبت چاپِ تأییدشده."""
    permission_classes = [IsAuthenticated]
    ROLES = ('admin', 'evaluator', 'office', 'employee')

    def get(self, request):
        if request.user.role not in self.ROLES:
            raise PermissionDenied('دسترسی ندارید')
        records = PrintedClassRequest.objects
        latest = records.order_by('-printed_at').values_list('printed_at', flat=True).first()
        # ردیف‌های یک تأیید چاپ با هم ثبت می‌شوند (فاصلهٔ چند میلی‌ثانیه)
        last = records.filter(printed_at__gte=latest - timedelta(seconds=5)) if latest else records.none()
        return Response({
            'ids': list(records.values_list('class_request_id', flat=True)),
            'last_ids': list(last.values_list('class_request_id', flat=True)),
        })

    def post(self, request):
        if request.user.role not in self.ROLES:
            raise PermissionDenied('دسترسی ندارید')
        try:
            ids = [int(value) for value in request.data.get('ids', [])]
        except (TypeError, ValueError):
            return Response({'error': 'شناسه‌ها نامعتبرند'}, status=status.HTTP_400_BAD_REQUEST)
        existing = ClassRequest.objects.filter(pk__in=ids).values_list('pk', flat=True)
        ids = list(existing)
        with transaction.atomic():  # چاپ دوباره هم «آخرین چاپ» حساب می‌شود
            PrintedClassRequest.objects.filter(class_request_id__in=ids).delete()
            PrintedClassRequest.objects.bulk_create(
                [PrintedClassRequest(class_request_id=pk, printed_by=request.user) for pk in ids],
                ignore_conflicts=True,
            )
        return Response({'ok': True})


class ClassRequestListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        if self.request.method == 'POST':
            if self.request.user.role in ('admin', 'office', 'employee'):
                return ClassRequestAdminCreateSerializer
            return ClassRequestCreateSerializer
        if self.request.user.role in ('admin', 'evaluator', 'office', 'employee'):
            return ClassRequestAdminSerializer
        if self.request.user.role in User.TEACHER_LIKE_ROLES:
            return ClassRequestTeacherSerializer
        return ClassRequestStudentSerializer

    def get_queryset(self):
        user = self.request.user
        if user.role in ('admin', 'evaluator', 'office', 'employee'):
            return _private_class_queue_ordering(ClassRequest.objects.all()).select_related(
                'student', 'teacher', 'refund_recorded_by',
            ).prefetch_related('assigned_teachers', 'accepted_teachers', 'sessions')
        elif user.role in User.TEACHER_LIKE_ROLES:
            from django.db.models import Q
            return ClassRequest.objects.filter(
                Q(assigned_teachers=user) | Q(teacher=user)
            ).distinct().order_by('-created_at')
        return ClassRequest.objects.filter(student=user).order_by('-created_at')

    def list(self, request, *args, **kwargs):
        # نبض سبک برای اعلان صوتی «کلاس خصوصی جدید»: فقط شناسه‌ها، نه کل اطلاعات هر درخواست
        if request.query_params.get('pulse') and request.user.role in ('admin', 'evaluator', 'office', 'employee'):
            ids = ClassRequest.objects.filter(class_type=ClassRequest.ClassType.PRIVATE).values_list('id', flat=True)
            return Response([{'id': pk, 'class_type': 'private'} for pk in ids])
        return super().list(request, *args, **kwargs)

    def perform_create(self, serializer):
        if self.request.user.role == 'evaluator':
            raise PermissionDenied('مدیر آموزش نمی‌تواند درخواست کلاس بسازد — فقط گزارش‌گیری/ویرایش/حذف')
        if self.request.user.role in ('admin', 'office', 'employee'):
            serializer.save()
        else:
            instance = serializer.save(student=self.request.user)
            admins = User.objects.filter(role='admin')
            send_notification(
                sender=self.request.user,
                recipients=list(admins),
                title='درخواست کلاس جدید از اپ',
                body=f'دانش‌آموز {self.request.user.get_full_name()} یک درخواست کلاس {instance.get_class_type_display()} ثبت کرد',
                notif_type='general'
            )
            from notifications.utils import send_web_push_to_roles
            send_web_push_to_roles(
                roles=('admin', 'office', 'employee'),
                title='درخواست کلاس خصوصی جدید',
                body=f'{self.request.user.get_full_name()} — کلاس {instance.get_class_type_display()}',
                url='/students',
            )


class ClassRequestDetailView(generics.RetrieveUpdateDestroyAPIView):
    """
    گزارش‌گیری/ویرایش/حذف: مدیر روی هر کلاسی، مدیر آموزش هم مثل مدیر (فقط دسترسی گزارشی —
    اکشن‌های گردش‌کاری مثل ارجاع/تایید/پرداخت جدا هستند و فقط مدیر می‌تواند آن‌ها را بزند).
    """
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        user = self.request.user
        if user.role in User.TEACHER_LIKE_ROLES:
            return ClassRequestTeacherSerializer
        if user.role == 'student':
            return ClassRequestStudentSerializer
        return ClassRequestAdminSerializer

    def get_queryset(self):
        user = self.request.user
        if user.role in ('admin', 'evaluator', 'office', 'employee'):
            return ClassRequest.objects.all()
        elif user.role in User.TEACHER_LIKE_ROLES:
            from django.db.models import Q
            return ClassRequest.objects.filter(Q(assigned_teachers=user) | Q(teacher=user)).distinct()
        return ClassRequest.objects.filter(student=user)

    def update(self, request, *args, **kwargs):
        if request.user.role not in ('admin', 'evaluator'):
            return Response({'error': 'فقط مدیر یا مدیر آموزش می‌تونه ویرایش کنه'}, status=status.HTTP_403_FORBIDDEN)

        # تغییر تعداد جلسات (مثلاً هنگام ترکیب چند کلاس به کلاس چندنفره): ردیف‌های جلسه باید با
        # تعداد جدید هم‌خوان بماند. کاهش فقط وقتی مجاز است که جلسه‌های اضافه هنوز هیچ داده‌ای
        # (زمان، تأیید، برگزاری، کنسلی) نداشته باشند.
        instance = self.get_object()
        raw_count = request.data.get('session_count')
        new_count = None
        if raw_count not in (None, ''):
            try:
                new_count = int(raw_count)
            except (TypeError, ValueError):
                new_count = None
        if new_count is not None and new_count >= 1 and new_count < instance.session_count:
            used = instance.sessions.filter(session_number__gt=new_count).filter(
                Q(completed_at__isnull=False) | Q(held=True) | Q(student_confirmed=True) | Q(is_cancelled=True)
            )
            if used.exists():
                return Response(
                    {'error': 'برخی از جلساتی که با کاهش تعداد حذف می‌شوند زمان‌بندی/تأیید/برگزار شده‌اند؛ ابتدا آن‌ها را اصلاح کنید.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        response = super().update(request, *args, **kwargs)

        if new_count is not None and new_count >= 1 and response.status_code == 200:
            instance.refresh_from_db()
            if instance.sessions.exists() or instance.status in (ClassRequest.Status.CONFIRMED, ClassRequest.Status.COMPLETED):
                instance.sessions.filter(session_number__gt=instance.session_count).delete()
                ensure_sessions(instance)
                response.data = self.get_serializer(instance).data
        if response.status_code == 200 and str(instance.group_key or '').startswith('weak-extra-'):
            instance.refresh_from_db()
            try:
                session_id = int(str(instance.group_key)[len('weak-extra-'):])
            except ValueError:
                session_id = None
            if session_id:
                from group_classes.models import GroupSession
                from class_management.weak_extra import sync_weak_students_from_group_session
                group_session = GroupSession.objects.filter(pk=session_id).first()
                if group_session:
                    status_map = {
                        ClassRequest.Status.PENDING: GroupSession.Status.OPEN,
                        ClassRequest.Status.REFERRED: GroupSession.Status.ASSIGNING,
                        ClassRequest.Status.CONFIRMED: GroupSession.Status.CONFIRMED,
                        ClassRequest.Status.COMPLETED: GroupSession.Status.COMPLETED,
                        ClassRequest.Status.REJECTED: GroupSession.Status.REJECTED,
                        ClassRequest.Status.CANCELLED: GroupSession.Status.CANCELLED,
                    }
                    for field in ('session_count', 'is_online', 'meeting_link', 'language_level', 'class_date', 'session_duration', 'teacher', 'is_completed', 'completed_at'):
                        setattr(group_session, field, getattr(instance, field))
                    group_session.status = status_map.get(instance.status, group_session.status)
                    group_session.save()
                    sync_weak_students_from_group_session(group_session)
        return response

    def destroy(self, request, *args, **kwargs):
        if request.user.role not in ('admin', 'evaluator'):
            return Response({'error': 'فقط مدیر یا مدیر آموزش می‌تونه حذف کنه'}, status=status.HTTP_403_FORBIDDEN)
        instance = self.get_object()
        group_key = str(instance.group_key or '')
        if group_key.startswith('weak-extra-'):
            try:
                session_id = int(group_key[len('weak-extra-'):])
            except ValueError:
                session_id = None
            if session_id:
                from class_management.models import WeakStudent
                from group_classes.models import GroupSession, GroupSessionParticipant
                from class_management.weak_extra import _refresh_notes, sync_weak_admin_class_requests
                group_session = GroupSession.objects.filter(pk=session_id).first()
                weak = WeakStudent.objects.filter(
                    extra_group_session_id=session_id, student_id=instance.student_id,
                ).first()
                if group_session and weak:
                    with transaction.atomic():
                        GroupSessionParticipant.objects.filter(
                            group_session=group_session, student_id=instance.student_id,
                        ).delete()
                        weak.extra_kind = ''
                        weak.extra_online = False
                        weak.extra_sessions = 0
                        weak.extra_price = None
                        weak.extra_group_session = None
                        weak.save(update_fields=['extra_kind', 'extra_online', 'extra_sessions', 'extra_price', 'extra_group_session'])
                        instance.delete()
                        if group_session.participants.exists():
                            sync_weak_admin_class_requests(group_session)
                            _refresh_notes(group_session)
                        else:
                            group_session.delete()
                    return Response(status=status.HTTP_204_NO_CONTENT)
        return super().destroy(request, *args, **kwargs)


class AssignTeachersView(APIView):
    """مرحله ۱: مدیر کلاس را به یک یا چند استاد ارجاع می‌دهد"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر می‌تونه ارجاع بده'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(pk=pk)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

        if class_request.status not in [ClassRequest.Status.PENDING, ClassRequest.Status.REFERRED]:
            return Response({'error': 'این کلاس در مرحله‌ای نیست که قابل ارجاع باشد'}, status=status.HTTP_400_BAD_REQUEST)

        teacher_ids = request.data.get('teacher_ids', [])
        teachers = list(User.objects.filter(id__in=teacher_ids, role__in=User.TEACHER_LIKE_ROLES))
        if not teachers:
            return Response({'error': 'حداقل یک استاد معتبر باید انتخاب شود'}, status=status.HTTP_400_BAD_REQUEST)

        class_request.assigned_teachers.set(teachers)
        class_request.accepted_teachers.clear()
        class_request.status = ClassRequest.Status.REFERRED
        class_request.save()

        send_notification(
            sender=request.user,
            recipients=teachers,
            title='کلاس جدید برای بررسی',
            body=f'یک کلاس {class_request.get_class_type_display()} سطح {class_request.language_level} به شما ارجاع شد',
            notif_type='class_approved'
        )
        return Response({'message': 'کلاس به استاد(ها) ارجاع شد'})


class TeacherAcceptView(APIView):
    """مرحله ۲: استاد ارجاع را تایید اولیه می‌کند (هنوز نهایی نشده)"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in User.TEACHER_LIKE_ROLES:
            return Response({'error': 'فقط استاد می‌تونه قبول کنه'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(
                pk=pk, assigned_teachers=request.user, status=ClassRequest.Status.REFERRED
            )
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد یا در دسترس نیست'}, status=status.HTTP_404_NOT_FOUND)

        class_request.accepted_teachers.add(request.user)

        admins = User.objects.filter(role='admin')
        send_notification(
            sender=request.user,
            recipients=list(admins),
            title='تایید اولیه استاد',
            body=f'استاد {request.user.get_full_name()} کلاس را تایید اولیه کرد. منتظر تایید نهایی شما.',
            notif_type='class_accepted'
        )
        return Response({'message': 'تایید اولیه شما ثبت شد، منتظر تایید نهایی مدیر باشید'})


class TeacherDeclineView(APIView):
    """استاد ارجاع را رد می‌کند (قبل از تایید نهایی مدیر)"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in User.TEACHER_LIKE_ROLES:
            return Response({'error': 'فقط استاد می‌تونه رد کنه'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(pk=pk, assigned_teachers=request.user)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

        class_request.assigned_teachers.remove(request.user)
        class_request.accepted_teachers.remove(request.user)
        if not class_request.assigned_teachers.exists() and not class_request.teacher:
            class_request.status = ClassRequest.Status.PENDING
            class_request.save(update_fields=['status'])

        admins = User.objects.filter(role='admin')
        send_notification(
            sender=request.user,
            recipients=list(admins),
            title='رد ارجاع توسط استاد',
            body=f'استاد {request.user.get_full_name()} ارجاع کلاس را رد کرد',
            notif_type='class_rejected'
        )
        return Response({'message': 'ارجاع رد شد'})


class DirectAssignClassView(APIView):
    """
    انتخاب و تخصیص نهایی مستقیم استاد توسط مدیر/مدیر آموزش — بدون مرحله‌ی میانی «ارجاع و
    انتظار پذیرش استاد» (آن فرایند حذف شده است؛ این تنها راه تبدیل یک درخواست از حالت
    «در انتظار» به «تایید نهایی» است).
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'evaluator'):
            return Response({'error': 'فقط مدیر یا مدیر آموزش می‌تواند استاد را تخصیص نهایی بدهد'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(pk=pk)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if class_request.status in [ClassRequest.Status.COMPLETED, ClassRequest.Status.CANCELLED, ClassRequest.Status.REJECTED]:
            return Response({'error': 'این درخواست دیگر قابل ارجاع نیست'}, status=status.HTTP_400_BAD_REQUEST)

        teacher_id = request.data.get('teacher_id')
        try:
            chosen_teacher = User.objects.get(pk=teacher_id, role__in=User.TEACHER_LIKE_ROLES)
        except (User.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'استاد معتبر انتخاب نشده است'}, status=status.HTTP_400_BAD_REQUEST)

        previous_teachers = list(class_request.assigned_teachers.exclude(pk=chosen_teacher.pk))
        class_request.assigned_teachers.add(chosen_teacher)
        class_request.accepted_teachers.add(chosen_teacher)
        class_request.teacher = chosen_teacher
        class_request.status = ClassRequest.Status.CONFIRMED
        class_request.workflow_stage = max(class_request.workflow_stage or 1, 2)
        class_request.teacher_assigned_at = timezone.now()
        class_request.save()
        ensure_sessions(class_request)

        if previous_teachers:
            send_notification(
                sender=request.user,
                recipients=previous_teachers,
                title='ارجاع کلاس تغییر کرد',
                body='این کلاس توسط مدیر به استاد دیگری ارجاع نهایی شد',
                notif_type='class_rejected'
            )
        send_notification(
            sender=request.user,
            recipients=[chosen_teacher],
            title='ارجاع نهایی کلاس توسط مدیر',
            body=f'این کلاس مستقیماً توسط مدیر به شما ارجاع شد. سهم شما: {class_request.teacher_share:,} تومان',
            notif_type='class_accepted'
        )
        send_notification(
            sender=request.user,
            recipients=[class_request.student],
            title='استاد کلاس شما مشخص شد',
            body=f'کلاس شما با استاد {chosen_teacher.get_full_name()} نهایی شد',
            notif_type='class_accepted'
        )
        return Response({'message': 'کلاس مستقیماً به استاد انتخاب‌شده ارجاع نهایی شد'})


class ReturnToPendingView(APIView):
    """
    مدیر/کارمند می‌تواند کلاسی را که ارجاع شده (referred) یا تایید نهایی شده (confirmed)
    را دوباره به بخش «درخواست‌های جدید» برگرداند: تمام ارجاع‌های فعلی (استاد نهایی،
    استادهای ارجاع‌شده، استادهای تاییدکننده) پاک می‌شود تا در اپ آن استادها هم دیگر دیده نشود.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(pk=pk)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

        if class_request.status not in [ClassRequest.Status.REFERRED, ClassRequest.Status.CONFIRMED]:
            return Response(
                {'error': 'این کلاس در مرحله‌ای نیست که قابل بازگشت به درخواست‌های جدید باشد'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if class_request.is_completed:
            return Response(
                {'error': 'این کلاس توسط استاد تمام‌شده ثبت شده و قابل بازگشت نیست'},
                status=status.HTTP_400_BAD_REQUEST
            )

        previous_teacher_ids = set(class_request.assigned_teachers.values_list('pk', flat=True))
        if class_request.teacher_id:
            previous_teacher_ids.add(class_request.teacher_id)
        previous_teachers = list(User.objects.filter(pk__in=previous_teacher_ids))

        class_request.assigned_teachers.clear()
        class_request.accepted_teachers.clear()
        class_request.teacher = None
        class_request.status = ClassRequest.Status.PENDING
        class_request.workflow_stage = 1
        class_request.teacher_proposed_at = None
        class_request.student_time_confirmed = False
        class_request.student_time_rejected = False
        class_request.seen_by_admin = False
        class_request.save()

        if previous_teachers:
            send_notification(
                sender=request.user,
                recipients=previous_teachers,
                title='بازگشت کلاس به درخواست‌های جدید',
                body='ارجاع این کلاس توسط مدیر لغو شد و کلاس به درخواست‌های جدید بازگردانده شد',
                notif_type='class_rejected'
            )
        return Response({'message': 'کلاس به درخواست‌های جدید بازگردانده شد'})


class FinalizeClassView(APIView):
    """
    مرحله ۳: مدیر از بین استادهایی که تایید اولیه کرده‌اند، یک نفر را به صورت نهایی انتخاب می‌کند.
    به سایر استادهایی که تایید اولیه کرده بودند ولی انتخاب نشدند، اعلان «تایید نشد» ارسال می‌شود.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر می‌تونه تایید نهایی کنه'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(pk=pk, status=ClassRequest.Status.REFERRED)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد یا در مرحله‌ی مناسب نیست'}, status=status.HTTP_404_NOT_FOUND)

        teacher_id = request.data.get('teacher_id')
        try:
            chosen_teacher = class_request.accepted_teachers.get(pk=teacher_id)
        except User.DoesNotExist:
            return Response({'error': 'این استاد در لیست تاییدکنندگان نیست'}, status=status.HTTP_400_BAD_REQUEST)

        class_request.teacher = chosen_teacher
        class_request.status = ClassRequest.Status.CONFIRMED
        class_request.workflow_stage = max(class_request.workflow_stage or 1, 2)
        class_request.teacher_assigned_at = timezone.now()
        class_request.save()
        ensure_sessions(class_request)

        not_chosen = class_request.accepted_teachers.exclude(pk=chosen_teacher.pk)
        send_notification(
            sender=request.user,
            recipients=list(not_chosen),
            title='کلاس تایید نهایی نشد',
            body='این کلاس به استاد دیگری ارجاع نهایی شد',
            notif_type='class_rejected'
        )
        send_notification(
            sender=request.user,
            recipients=[chosen_teacher],
            title='تایید نهایی کلاس',
            body=f'کلاس به شما تایید نهایی شد. سهم شما: {class_request.teacher_share:,} تومان',
            notif_type='class_accepted'
        )
        send_notification(
            sender=request.user,
            recipients=[class_request.student],
            title='استاد کلاس شما مشخص شد',
            body=(
                f'کلاس {class_request.get_language_level_display() if hasattr(class_request, "get_language_level_display") else class_request.language_level} '
                f'با استاد {chosen_teacher.get_full_name()} نهایی شد'
            ),
            notif_type='class_accepted'
        )
        return Response({'message': 'کلاس به صورت نهایی تایید شد'})


class CancelClassView(APIView):
    """مدیر کلاس را به طور کامل کنسل می‌کند — به دانش‌آموز و همه استادهای ارجاع‌شده اطلاع داده می‌شود"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر می‌تونه کنسل کنه'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.exclude(
                status__in=[ClassRequest.Status.COMPLETED, ClassRequest.Status.CANCELLED]
            ).get(pk=pk)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد یا قابل کنسل کردن نیست'}, status=status.HTTP_404_NOT_FOUND)

        recipients = list(class_request.assigned_teachers.all())
        if class_request.teacher and class_request.teacher not in recipients:
            recipients.append(class_request.teacher)

        class_request.status = ClassRequest.Status.CANCELLED
        class_request.save()

        send_notification(
            sender=request.user,
            recipients=recipients + [class_request.student],
            title='کلاس کنسل شد',
            body='این کلاس توسط مدیر آموزشگاه کنسل شد',
            notif_type='class_rejected'
        )
        return Response({'message': 'کلاس کنسل شد'})


class RefundClassView(APIView):
    """ثبتِ استرداد وجه کلاس خصوصی و انتقال آن به بایگانی کنسل‌شده‌ها."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر یا کارشناس اداری می‌تواند استرداد را ثبت کند'}, status=status.HTTP_403_FORBIDDEN)
        reference = str(request.data.get('refund_reference') or '').strip()[:100]
        note = str(request.data.get('refund_note') or '').strip()
        now = timezone.now()
        try:
            with transaction.atomic():
                anchor = ClassRequest.objects.select_for_update().get(pk=pk)
                if anchor.class_type != ClassRequest.ClassType.PRIVATE:
                    return Response({'error': 'ثبت استرداد از این دکمه فقط برای کلاس خصوصی امکان‌پذیر است'}, status=status.HTTP_400_BAD_REQUEST)
                members_qs = ClassRequest.objects.select_for_update()
                if anchor.group_key:
                    members_qs = members_qs.filter(group_key=anchor.group_key)
                else:
                    members_qs = members_qs.filter(pk=anchor.pk)
                members = list(members_qs.select_related('student', 'teacher'))
                if any(m.status == ClassRequest.Status.COMPLETED or m.sessions.filter(held=True, is_cancelled=False).exists() for m in members):
                    return Response({'error': 'کلاسی که جلسه‌ای از آن برگزار شده یا مختومه است از این مسیر قابل استرداد کامل نیست'}, status=status.HTTP_400_BAD_REQUEST)
                refund_targets = [m for m in members if m.payment_status == ClassRequest.PaymentStatus.PAID and not m.is_refunded]
                if not refund_targets:
                    return Response({'error': 'در این کلاس عضوِ پرداخت‌شده‌ی قابل استردادی وجود ندارد'}, status=status.HTTP_400_BAD_REQUEST)
                refund_total = sum(int(member.total_price or member.amount or 0) for member in refund_targets)
                for member in members:
                    member.status = ClassRequest.Status.CANCELLED
                    update_fields = ['status', 'updated_at']
                    if member in refund_targets:
                        # هر رکورد گروهی سهم همان زبان‌آموز را بایگانی می‌کند.
                        member.is_refunded = True
                        member.refund_amount = int(member.total_price or member.amount or 0)
                        member.refund_date = now
                        member.refund_reference = reference
                        member.refund_note = note
                        member.refund_recorded_by = request.user
                        update_fields.extend([
                            'is_refunded', 'refund_amount', 'refund_date', 'refund_reference',
                            'refund_note', 'refund_recorded_by',
                        ])
                    # update_fields مانع بازحسابِ قیمت قدیمی در model.save می‌شود.
                    member.save(update_fields=update_fields)
                recipients = []
                for member in members:
                    recipients.append(member.student)
                    recipients.extend(member.assigned_teachers.all())
                    if member.teacher:
                        recipients.append(member.teacher)
                recipients = list({person.pk: person for person in recipients if person}.values())
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست کلاس پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        send_notification(
            sender=request.user, recipients=recipients,
            title='کلاس کنسل و استرداد وجه ثبت شد',
            body='در سامانه، کنسلی کلاس و ثبت استرداد وجه ثبت شده است. برای جزئیات با آموزشگاه هماهنگ کنید.',
            notif_type='class_rejected',
        )
        return Response({
            'message': 'کلاس کنسل شد و استرداد وجه در بایگانی ثبت شد',
            'cancelled_count': len(members), 'refunded_count': len(refund_targets),
            'refund_total': refund_total,
        })


class RejectClassView(APIView):
    """رد درخواست در مرحله‌ی اولیه (قبل از ارجاع به استاد)"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(pk=pk, status=ClassRequest.Status.PENDING)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد یا قابل رد کردن نیست'}, status=status.HTTP_404_NOT_FOUND)

        class_request.status = ClassRequest.Status.REJECTED
        class_request.save()
        send_notification(
            sender=request.user,
            recipients=[class_request.student],
            title='درخواست رد شد',
            body='متاسفانه درخواست کلاس شما رد شد',
            notif_type='class_rejected'
        )
        return Response({'message': 'درخواست رد شد'})


class CompleteClassView(APIView):
    """استاد پس از برگزاری کلاس، اتمام آن را اعلام می‌کند"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in User.TEACHER_LIKE_ROLES:
            return Response({'error': 'فقط استاد می‌تونه کلاس رو تموم کنه'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(
                pk=pk, teacher=request.user, status=ClassRequest.Status.CONFIRMED
            )
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

        completed_at = request.data.get('completed_at')
        class_request.is_completed = True
        class_request.completed_at = completed_at if completed_at else timezone.now()
        class_request.save()

        admins = User.objects.filter(role='admin')
        send_notification(
            sender=request.user,
            recipients=list(admins),
            title='کلاس برگزار شد',
            body=f'کلاس توسط استاد {request.user.get_full_name()} برگزار شد',
            notif_type='class_accepted'
        )
        return Response({'message': 'کلاس تموم شد — منتظر تایید مدیر'})


class ClassSessionListView(APIView):
    """لیست جلسات یک کلاس (برای کلاس‌هایی با بیش از یک جلسه). ردیف‌های ناموجود خودکار ساخته می‌شن."""
    permission_classes = [IsAuthenticated]

    def _get_class_request(self, request, pk):
        user = request.user
        if user.role in ('admin', 'office'):
            qs = ClassRequest.objects.all()
        elif user.role in User.TEACHER_LIKE_ROLES:
            qs = ClassRequest.objects.filter(Q(assigned_teachers=user) | Q(teacher=user)).distinct()
        else:
            qs = ClassRequest.objects.filter(student=user)
        return qs.get(pk=pk)

    def get(self, request, pk):
        try:
            class_request = self._get_class_request(request, pk)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        sessions = ensure_sessions(class_request)
        return Response(ClassSessionSerializer(sessions, many=True).data)


class ClassSessionUpdateView(APIView):
    """
    ثبت/ویرایش تاریخ و ساعت اتمام یک جلسه‌ی مشخص.
    همیشه توسط استاد (کلاس خودش) یا مدیر قابل ویرایشه — حتی بعد از مختومه شدن کلاس.
    وقتی همه‌ی جلسات تاریخ اتمام داشته باشن، کلاس خودکار «برگزار شده» علامت می‌خوره (منتظر تایید مدیر).
    """
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk, session_number):
        user = request.user
        if user.role not in ('admin', 'evaluator', 'office', 'teacher'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            if user.role in ('admin', 'evaluator', 'office'):
                class_request = ClassRequest.objects.get(pk=pk)
            else:
                class_request = ClassRequest.objects.filter(
                    Q(assigned_teachers=user) | Q(teacher=user)
                ).distinct().get(pk=pk)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

        ensure_sessions(class_request)
        try:
            session = class_request.sessions.get(session_number=session_number)
        except ClassSession.DoesNotExist:
            return Response({'error': 'جلسه پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

        # خواسته: برای کلاس‌های بیش از یک جلسه، جلساتِ ۲ به بعد به‌طور مستقل قابل کنسل‌شدن
        # باشند (جلسه‌ی ۱ کنسل نمی‌شود). با کنسل‌شدن، آن جلسه دیگر در محاسبه‌ی سهم استاد/مدرسه
        # و در شرط «همه‌ی جلسات برگزار شد» شمرده نمی‌شود.
        if 'is_cancelled' in request.data:
            if user.role not in ('admin', 'evaluator', 'office'):
                return Response({'error': 'فقط مدیر می‌تونه جلسه رو کنسل کنه'}, status=status.HTTP_403_FORBIDDEN)
            is_cancelled = bool(request.data.get('is_cancelled'))
            if session.session_number == 1:
                # جلسه ۱ «کنسل نهایی» نمی‌شود؛ فقط برای تشکیل دوباره به مرحله ۲
                # برمی‌گردد تا پس از ثبت زمان جدید، همان جلسه دوباره فعال شود.
                session.is_cancelled = False
                session.cancel_reason = ''
                session.cancelled_at = None
                session.cancelled_by = None
                session.completed_at = None
                session.student_confirmed = False
                session.student_rejected = False
                session.held = False
                # جلسه ۱ جلسه مادر است؛ با شروع دوباره‌ی آن، وضعیت زمانی/تأیید/
                # برگزاری تمام جلسات بعدیِ فعال نیز از چرخه‌ی قبلی پاک می‌شود.
                # جلسات بعدیِ واقعاً کنسل‌شده دست‌نخورده می‌مانند.
                for later_session in class_request.sessions.exclude(pk=session.pk).filter(is_cancelled=False):
                    later_session.completed_at = None
                    later_session.student_confirmed = False
                    later_session.student_rejected = False
                    later_session.held = False
                    later_session.save(update_fields=['completed_at', 'student_confirmed', 'student_rejected', 'held', 'updated_at'])
                class_request.workflow_stage = 2
                class_request.status = ClassRequest.Status.CONFIRMED
                class_request.is_completed = False
                class_request.completed_at = None
                class_request.teacher_proposed_at = None
                class_request.class_date = None
                class_request.class_date_approved = False
                class_request.student_time_confirmed = False
                class_request.student_time_rejected = False
                class_request.teacher_coordinated = False
                class_request.student_coordinated = False
                class_request.save(update_fields=['workflow_stage', 'status', 'is_completed', 'completed_at', 'teacher_proposed_at', 'class_date', 'class_date_approved', 'student_time_confirmed', 'student_time_rejected', 'teacher_coordinated', 'student_coordinated', 'updated_at'])
            else:
                session.is_cancelled = is_cancelled
                session.cancel_reason = request.data.get('cancel_reason', session.cancel_reason if is_cancelled else '')
                session.cancelled_at = timezone.now() if is_cancelled else None
                session.cancelled_by = user if is_cancelled else None
                if is_cancelled:
                    session.completed_at = None
                    session.student_confirmed = False
                    session.student_rejected = False
                    session.held = False

        completed_at = request.data.get('completed_at')
        if session.session_number == 1 and completed_at is not None and session.is_cancelled:
            session.is_cancelled = False
            session.cancel_reason = ''
            session.cancelled_at = None
            session.cancelled_by = None
            for later_session in class_request.sessions.exclude(pk=session.pk).filter(is_cancelled=False):
                later_session.completed_at = None
                later_session.student_confirmed = False
                later_session.student_rejected = False
                later_session.held = False
                later_session.save(update_fields=['completed_at', 'student_confirmed', 'student_rejected', 'held', 'updated_at'])
        if completed_at is not None:
            proposed_at = parse_datetime(str(completed_at)) if completed_at else None
            if proposed_at and timezone.is_naive(proposed_at):
                proposed_at = timezone.make_aware(proposed_at, timezone.get_current_timezone())
            if proposed_at and class_request.teacher_id:
                conflicts = ClassSession.objects.filter(
                    class_request__teacher_id=class_request.teacher_id,
                    class_request__status=ClassRequest.Status.CONFIRMED,
                    completed_at__isnull=False,
                    completed_at__gte=proposed_at - timedelta(minutes=90),
                    completed_at__lte=proposed_at + timedelta(minutes=90),
                ).exclude(pk=session.pk).select_related('class_request')
                if conflicts.exists():
                    conflict = conflicts.first()
                    return Response({'error': f"تداخل تایم خصوصی با جلسه کلاس دیگر استاد در بازه ۹۰ دقیقه‌ای وجود دارد ({conflict.completed_at.strftime('%Y-%m-%d %H:%M')})"}, status=status.HTTP_400_BAD_REQUEST)
            session.completed_at = proposed_at
        notes = request.data.get('notes')
        if notes is not None:
            session.notes = notes
        if 'student_confirmed' in request.data and user.role in ('admin', 'evaluator', 'office'):
            session.student_confirmed = bool(request.data.get('student_confirmed'))
            if session.student_confirmed:
                session.student_rejected = False
            else:
                session.held = False
        if 'student_rejected' in request.data and user.role in ('admin', 'evaluator', 'office'):
            session.student_rejected = bool(request.data.get('student_rejected'))
            if session.student_rejected:
                session.student_confirmed = False
        if 'held' in request.data and user.role in ('admin', 'evaluator', 'office'):
            held = bool(request.data.get('held'))
            if held and (session.is_cancelled or not session.completed_at or not session.student_confirmed):
                return Response({'error': 'برای ثبت برگزاری، ابتدا تاریخ جلسه را ثبت و تأیید مرحله ۳ را انجام دهید'}, status=status.HTTP_400_BAD_REQUEST)
            session.held = held
        session.completed_by = user
        session.save()

        # خواسته: جلساتِ کنسل‌شده در شرط «همه‌ی جلسات برگزار شد» به حساب نمی‌آیند.
        total = class_request.active_session_count
        done = class_request.sessions.filter(held=True, is_cancelled=False).count()
        # مرحله ۴ فقط با دکمه «برگزار شد» برای همه‌ی جلسات فعال کامل می‌شود.
        if done >= total and not class_request.is_completed:
            class_request.is_completed = True
            class_request.completed_at = timezone.now()
            class_request.save()
            admins = User.objects.filter(role='admin')
            send_notification(
                sender=user,
                recipients=list(admins),
                title='کلاس برگزار شد',
                body='همه‌ی جلسات این کلاس ثبت شدند — منتظر تایید مدیر',
                notif_type='class_accepted'
            )
        elif done < total and class_request.is_completed:
            # اگر یکی از جلسات ویرایش و تاریخش پاک شد، حالت «برگزار شده» رو برگردون
            class_request.is_completed = False
            class_request.save()

        return Response(ClassSessionSerializer(session).data)


class AdminConfirmCompleteView(APIView):
    """
    مدیر/مدیر آموزش اتمام کلاس را تایید می‌کند و کلاس مختومه می‌شود.
    خواسته: دکمه‌ی «پایان کلاس» باید برای هر ردیفِ تایید‌شده همیشه در دسترس باشد — بدون
    اینکه از قبل لازم باشد تاریخ همه‌ی جلسات ثبت شده باشد (is_completed از قبل True باشد)؛
    اینجا هم آن پیش‌شرط را برمی‌داریم و هم خودمان is_completed را True می‌کنیم.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'office', 'evaluator'):
            return Response({'error': 'فقط مدیر یا مدیر آموزش می‌تونه تایید کنه'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(pk=pk, status=ClassRequest.Status.CONFIRMED)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

        # پایان کلاس بدون پیش‌شرطِ ثبت/برگزاری جلسات مجاز است (در لیست پایان‌یافته‌ها نارنجی نمایش داده می‌شود).
        class_request.is_completed = True
        class_request.status = ClassRequest.Status.COMPLETED
        class_request.save()

        send_notification(
            sender=request.user,
            recipients=[class_request.student],
            title='کلاس مختومه شد',
            body='کلاس شما به پایان رسید. لطفاً نظر خود را ثبت کنید',
            notif_type='class_accepted'
        )
        if class_request.teacher:
            send_notification(
                sender=request.user,
                recipients=[class_request.teacher],
                title='تایید اتمام کلاس',
                body='مدیر اتمام کلاس را تایید کرد',
                notif_type='class_accepted'
            )
        return Response({'message': 'کلاس مختومه شد'})


class RestoreCompletedClassView(APIView):
    """بازگرداندن کلاس مختومه به وضعیت فعالِ مرحله ۴ برای اصلاح یا ادامه روند."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'office', 'evaluator'):
            return Response({'error': 'فقط مدیر می‌تواند کلاس مختومه را بازگرداند'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(pk=pk, status=ClassRequest.Status.COMPLETED)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'کلاس پیدا نشد یا مختومه نیست'}, status=status.HTTP_404_NOT_FOUND)
        class_request.status = ClassRequest.Status.CONFIRMED
        class_request.is_completed = False
        class_request.workflow_stage = 4
        # بازگشت به «تایید نهایی» یعنی ورود دوباره به این بخش؛ برای مرتب‌سازی (جدیدترین در بالا) زمان ورود به‌روز می‌شود.
        class_request.teacher_assigned_at = timezone.now()
        class_request.save(update_fields=['status', 'is_completed', 'workflow_stage', 'teacher_assigned_at', 'updated_at'])
        return Response({'message': 'کلاس به مرحله قبل بازگردانده شد'})


class SatisfactionView(APIView):
    """دانش‌آموز پس از اتمام کلاس به آن امتیاز می‌دهد (یا مدیر، به‌جای دانش‌آموزی که اپ ندارد)"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role == 'student':
            try:
                class_request = ClassRequest.objects.get(
                    pk=pk, student=request.user, status=ClassRequest.Status.COMPLETED
                )
            except ClassRequest.DoesNotExist:
                return Response({'error': 'کلاس پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        elif request.user.role in ('admin', 'office'):
            try:
                class_request = ClassRequest.objects.get(
                    pk=pk, status=ClassRequest.Status.COMPLETED
                )
            except ClassRequest.DoesNotExist:
                return Response({'error': 'کلاس پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        else:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)

        satisfaction = request.data.get('satisfaction')
        if not satisfaction or int(satisfaction) not in range(1, 6):
            return Response({'error': 'امتیاز باید بین ۱ تا ۵ باشه'}, status=status.HTTP_400_BAD_REQUEST)

        class_request.satisfaction = satisfaction
        class_request.satisfaction_text = request.data.get('satisfaction_text', '')
        class_request.save()

        admins = User.objects.filter(role='admin')
        send_notification(
            sender=request.user,
            recipients=list(admins),
            title='نظر دانش‌آموز',
            body=f'دانش‌آموز {request.user.get_full_name()} امتیاز {satisfaction} داد',
            notif_type='general'
        )
        return Response({'message': 'نظر شما ثبت شد'})


class ApproveSatisfactionView(APIView):
    """مدیر نظر متنی دانش‌آموز را تایید می‌کند تا در اپ استاد قابل مشاهده شود"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر می‌تونه تایید کنه'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(pk=pk, status=ClassRequest.Status.COMPLETED)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'کلاس پیدا نشد یا هنوز مختومه نشده'}, status=status.HTTP_404_NOT_FOUND)

        if not class_request.satisfaction:
            return Response({'error': 'دانش‌آموز هنوز نظری ثبت نکرده'}, status=status.HTTP_400_BAD_REQUEST)

        class_request.satisfaction_approved = True
        class_request.save()

        if class_request.teacher:
            send_notification(
                sender=request.user,
                recipients=[class_request.teacher],
                title='نظر دانش‌آموز شما تایید شد',
                body='نظر دانش‌آموز درباره‌ی این کلاس الان توی اپ شما قابل مشاهده‌ست',
                notif_type='general'
            )
        return Response({'message': 'نظر دانش‌آموز برای استاد نمایش داده شد'})


class PayTeacherView(APIView):
    """مدیر پرداخت سهم استاد را ثبت می‌کند"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر می‌تونه پرداخت رو ثبت کنه'}, status=status.HTTP_403_FORBIDDEN)
        try:
            class_request = ClassRequest.objects.get(pk=pk)
        except ClassRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

        # خواسته: اگر جلسه‌ای کنسل شده، پیش‌فرضِ مبلغِ پرداختی سهم استاد باید طبق جلساتِ
        # باقی‌مانده (effective_teacher_share) باشد، نه سهمِ کاملِ محاسبه‌شده برای همه‌ی جلسات.
        paid = request.data.get('paid', True)
        if isinstance(paid, str):
            paid = paid.lower() not in ('false', '0', 'no', 'off')
        amount = request.data.get('amount', class_request.effective_teacher_share)
        class_request.teacher_payment_status = bool(paid)
        class_request.teacher_payment_date = timezone.now() if paid else None
        class_request.teacher_payment_amount = amount if paid else 0
        class_request.save()

        if class_request.teacher and paid:
            send_notification(
                sender=request.user,
                recipients=[class_request.teacher],
                title='پرداخت سهم شما ثبت شد',
                body=f'مبلغ {amount:,} تومان به شما پرداخت شد',
                notif_type='general'
            )
        return Response({'message': 'پرداخت ثبت شد'})


class ClassStatsView(APIView):
    """
    گزارش آمار تجمیعی کلاس‌های برگزار شده (مختومه) در یک بازه‌ی زمانی.
    پارامترهای اختیاری: start_date و end_date (فرمت YYYY-MM-DD) — بر اساس تاریخ اتمام کلاس.
    اگر داده نشوند، همه‌ی کلاس‌های مختومه در نظر گرفته می‌شوند.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_view_menu(request.user, 'stats'):
            return Response({'error': 'فقط مدیر به این گزارش دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)

        queryset = ClassRequest.objects.filter(status=ClassRequest.Status.COMPLETED)

        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        if start_date:
            queryset = queryset.filter(completed_at__date__gte=start_date)
        if end_date:
            queryset = queryset.filter(completed_at__date__lte=end_date)

        total_classes = queryset.count()
        total_sessions = sum(c.session_count for c in queryset)
        total_price = sum(c.total_price for c in queryset)
        total_teacher_share = sum(c.teacher_share for c in queryset)
        total_school_share = sum(c.school_share for c in queryset)

        by_type = {}
        for c in queryset:
            key = c.class_type
            if key not in by_type:
                by_type[key] = {'count': 0, 'total_price': 0}
            by_type[key]['count'] += 1
            by_type[key]['total_price'] += c.total_price

        by_teacher = {}
        for c in queryset:
            if not c.teacher:
                continue
            key = c.teacher.id
            if key not in by_teacher:
                by_teacher[key] = {
                    'teacher_id': c.teacher.id,
                    'teacher_name': c.teacher.get_full_name(),
                    'count': 0,
                    'total_teacher_share': 0,
                }
            by_teacher[key]['count'] += 1
            by_teacher[key]['total_teacher_share'] += c.teacher_share

        return Response({
            'start_date': start_date,
            'end_date': end_date,
            'total_classes': total_classes,
            'total_sessions': total_sessions,
            'total_price': total_price,
            'total_teacher_share': total_teacher_share,
            'total_school_share': total_school_share,
            'by_class_type': by_type,
            'by_teacher': list(by_teacher.values()),
        })
