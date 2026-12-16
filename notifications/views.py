from rest_framework import generics, status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import MultiPartParser, FormParser
from django.utils import timezone
from datetime import timedelta
from django.utils.dateparse import parse_datetime
from django.db import models
from accounts.models import User
from django.conf import settings
from .models import REPEAT_FOREVER_DATE, Notification, ContactFeedback, WebPushSubscription, DailyTask, DailyTaskCompletion, DailyTaskReply
from .serializers import (
    NotificationSerializer, SendNotificationSerializer,
    ContactFeedbackSerializer, ContactFeedbackCreateSerializer, ContactFeedbackReplySerializer,
    DailyTaskSerializer, DailyTaskCompletionSerializer, DailyTaskStaffSerializer, DailyTaskReplySerializer,
)
from accounts.menu_permissions import can_edit_menu, can_view_menu

# منسوخ — از تنظیمات دسترسی (accounts.menu_permissions) جایگزین شد؛ فقط برای مرجع نگه داشته شده.
MANAGE_ROLES = ('admin', 'evaluator', 'office')


class NotificationListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = NotificationSerializer

    def get_queryset(self):
        return Notification.objects.filter(
            recipients=self.request.user
        ).order_by('-created_at')


class SendNotificationView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if request.user.role not in ('admin', 'office'):
            return Response(
                {'error': 'فقط مدیر می‌تونه نوتیف بفرسته'},
                status=status.HTTP_403_FORBIDDEN
            )
        serializer = SendNotificationSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save(sender=request.user)
            return Response(
                {'message': 'نوتیفیکیشن ارسال شد'},
                status=status.HTTP_201_CREATED
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class MarkAsReadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            notification = Notification.objects.get(
                pk=pk,
                recipients=request.user
            )
            notification.is_read = True
            notification.save()
            return Response({'message': 'نوتیف خوانده شد'})
        except Notification.DoesNotExist:
            return Response(
                {'error': 'نوتیف پیدا نشد'},
                status=status.HTTP_404_NOT_FOUND
            )


# ---------- خواسته‌ی ۱۶: «تماس با ما» / ثبت نظرات از اپ + بخش «نظرات و پیشنهادات» در پنل ادمین ----------

class ContactFeedbackCreateView(APIView):
    """POST: هر کاربر (دانش‌آموز/استاد/...) از اپ برای مدیریت پیام می‌فرستد"""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ContactFeedbackCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fb = ContactFeedback.objects.create(
            sender=request.user, subject=serializer.validated_data.get('subject', ''),
            message=serializer.validated_data['message'],
        )
        from .utils import send_web_push_to_roles
        send_web_push_to_roles(
            roles=('admin', 'office', 'employee'),
            title='پیام جدید — تماس با ما',
            body=f"{request.user.get_full_name()}: {fb.subject or fb.message[:60]}",
            url='/feedback',
        )
        return Response(ContactFeedbackSerializer(fb).data, status=status.HTTP_201_CREATED)


class MyContactFeedbackListView(generics.ListAPIView):
    """GET: پیام‌های خودِ کاربر به همراه پاسخ مدیریت (اگر داده شده) — برای نمایش در اپ"""
    permission_classes = [IsAuthenticated]
    serializer_class = ContactFeedbackSerializer

    def get_queryset(self):
        return ContactFeedback.objects.filter(sender=self.request.user)


class AdminContactFeedbackListView(generics.ListAPIView):
    """GET: لیست همه‌ی پیام‌های واصل‌شده از اپ — برای بخش «نظرات و پیشنهادات» در پنل ادمین"""
    permission_classes = [IsAuthenticated]
    serializer_class = ContactFeedbackSerializer

    def get_queryset(self):
        if not can_view_menu(self.request.user, 'feedback'):
            return ContactFeedback.objects.none()
        return ContactFeedback.objects.select_related('sender', 'replied_by')


class AdminContactFeedbackDetailView(APIView):
    """
    PATCH: ثبت/ویرایش پاسخ مدیر به یک پیام (و علامت‌گذاری «دیده‌شده»)
    DELETE: حذف کامل پیام
    """
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        if not can_edit_menu(request.user, 'feedback'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            fb = ContactFeedback.objects.get(pk=pk)
        except ContactFeedback.DoesNotExist:
            return Response({'error': 'پیام پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        serializer = ContactFeedbackReplySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fb.admin_reply = serializer.validated_data['admin_reply']
        fb.replied_by = request.user
        fb.replied_at = timezone.now()
        fb.seen_by_admin = True
        fb.save()
        return Response(ContactFeedbackSerializer(fb).data)

    def delete(self, request, pk):
        if not can_edit_menu(request.user, 'feedback'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            fb = ContactFeedback.objects.get(pk=pk)
        except ContactFeedback.DoesNotExist:
            return Response({'error': 'پیام پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        fb.delete()
        return Response({'message': 'پیام حذف شد'})


class MarkContactFeedbackSeenView(APIView):
    """POST: فقط علامت‌گذاری «دیده‌شده» بدون ثبت پاسخ (برای وقتی مدیر فقط بازش کرده ولی هنوز پاسخ نداده)"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, 'feedback'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            fb = ContactFeedback.objects.get(pk=pk)
        except ContactFeedback.DoesNotExist:
            return Response({'error': 'پیام پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        fb.seen_by_admin = True
        fb.save(update_fields=['seen_by_admin'])
        return Response({'message': 'علامت‌گذاری شد'})

# ---------- Web Push (اعلان ناتیو صدادار برای ادمین/اداری، حتی وقتی پنل بسته است) ----------

class WebPushPublicKeyView(APIView):
    """GET: کلید عمومی VAPID که مرورگر برای pushManager.subscribe لازم دارد"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({'public_key': settings.VAPID_PUBLIC_KEY})


class WebPushSubscribeView(APIView):
    """POST: مرورگر بعد از گرفتن اجازه‌ی نوتیف، خروجی pushManager.subscribe().toJSON() را اینجا می‌فرستد"""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if request.user.role not in ('admin', 'office', 'employee'):
            return Response({'error': 'این قابلیت فقط برای مدیر و کارکنان اداری است'}, status=status.HTTP_403_FORBIDDEN)
        data = request.data
        endpoint = data.get('endpoint')
        keys = data.get('keys') or {}
        if not endpoint or not keys.get('p256dh') or not keys.get('auth'):
            return Response({'error': 'اطلاعات اشتراک ناقص است'}, status=status.HTTP_400_BAD_REQUEST)
        WebPushSubscription.objects.update_or_create(
            endpoint=endpoint,
            defaults={
                'user': request.user,
                'p256dh': keys['p256dh'],
                'auth': keys['auth'],
                'user_agent': request.META.get('HTTP_USER_AGENT', '')[:255],
            },
        )
        return Response({'message': 'اعلان دسکتاپ برای این مرورگر فعال شد'}, status=status.HTTP_201_CREATED)


class WebPushUnsubscribeView(APIView):
    """POST: خاموش‌کردن اعلان دسکتاپ برای همین مرورگر"""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        endpoint = request.data.get('endpoint')
        if endpoint:
            WebPushSubscription.objects.filter(endpoint=endpoint, user=request.user).delete()
        return Response({'message': 'اعلان دسکتاپ برای این مرورگر خاموش شد'})


# ---------- «کارهایی که امروز باید انجام بدهم» ----------
TASK_MANAGER_ROLES = ('admin', 'office', 'evaluator')
TASK_STAFF_ROLES = ('admin', 'office', 'employee', 'evaluator')
NOTICE_KEY = 'notice:followup'  # پیام اطلاع‌رسانی ارجاع پیگیری؛ بعد از ۲ روز به بایگانی می‌رود


def _apply_repeat(payload, task=None):
    """فیلد repeat_daily را به تاریخ پایانِ نمادین تبدیل می‌کند (بدون ستون جدید)."""
    if 'repeat_daily' not in payload:
        return
    raw = payload.pop('repeat_daily')
    flag = raw is True or str(raw).lower() in ('1', 'true', 'on', 'yes')
    if flag:
        payload['end_date'] = REPEAT_FOREVER_DATE.isoformat()
        payload['end_time'] = None
    elif task is not None and task.end_date == REPEAT_FOREVER_DATE:
        payload['end_date'] = None
        payload['end_time'] = None
    elif task is None and payload.get('end_date') == REPEAT_FOREVER_DATE.isoformat():
        payload['end_date'] = None


def _task_open_today(task, today):
    """آیا امروز می‌شود انجامش را ثبت کرد؟ بازهٔ فعال، یا ددلاینِ گذشته‌ای که هنوز کسی انجامش نداده (دیرکرد)."""
    if task.start_date > today:
        return False
    if not task.end_date or today <= task.end_date:
        return True
    return not task.completions.exists()


def _task_manager(user):
    return user.role in TASK_MANAGER_ROLES


class FollowupNoticeView(APIView):
    """پیام اطلاع‌رسانی ارجاع جدید پیگیری به کارمندان؛ فقط پس از تأیید مدیر ساخته می‌شود و ۲ روز می‌ماند."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if request.user.role not in TASK_MANAGER_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        items = request.data.get('items')
        label = str(request.data.get('label') or 'پیگیری موارد').strip()[:120]
        if not isinstance(items, list) or not items:
            return Response({'error': 'کارمندی مشخص نشده است'}, status=status.HTTP_400_BAD_REQUEST)
        counts = {}
        for item in items:
            try:
                employee_id = int(item.get('employee_id'))
                count = int(item.get('count') or 0)
            except (AttributeError, TypeError, ValueError):
                continue
            counts[employee_id] = counts.get(employee_id, 0) + max(count, 0)
        staff = {u.id: u for u in User.objects.filter(id__in=counts, role__in=TASK_STAFF_ROLES, is_active=True)}
        today = timezone.localdate()
        # اگر برای این کارمند و این بخش از قبل پیام فعال (منقضی‌نشده و بایگانی‌نشده) وجود دارد، پیام جدید لازم نیست.
        active_notices = DailyTask.objects.filter(is_active=True, archived_at__isnull=True).filter(
            models.Q(source_key=f'{NOTICE_KEY}:{label}'[:80]) | models.Q(source_key=NOTICE_KEY, title=f'ارجاع جدید: {label}'[:180])
        ).filter(models.Q(end_date__isnull=True) | models.Q(end_date__gte=today))
        already = set(active_notices.filter(assigned_to__id__in=list(staff)).values_list('assigned_to__id', flat=True))
        needed = [employee_id for employee_id in counts if employee_id in staff and employee_id not in already]
        if str(request.data.get('check', '')).lower() in ('1', 'true', 'yes'):
            return Response({'needed': needed, 'already_active': sorted(already)})
        # عنوان، متن، مهلت (روز) و ستاره‌دار بودن را مدیر هنگام تأیید تنظیم می‌کند؛ پیش‌فرض‌ها مثل قبل است.
        try:
            days = int(request.data.get('days', 2))
        except (TypeError, ValueError):
            days = 2
        days = min(max(days, 0), 365)
        custom_title = str(request.data.get('title') or '').strip()[:180]
        custom_body = str(request.data.get('body') or '').strip()
        is_starred = str(request.data.get('is_starred', 'true')).lower() in ('1', 'true', 'yes', 'on')
        created = 0
        for employee_id, count in counts.items():
            user = staff.get(employee_id)
            if not user or employee_id in already:
                continue
            count_text = f'{count} مورد جدید' if count else 'مورد جدید'
            default_body = f'{count_text} در بخش «{label}» به شما ارجاع شد. از بخش «پیگیری موارد توسط کارمندان» پیگیری کنید.'
            body = custom_body.replace('{count}', str(count) if count else 'چند').replace('{label}', label) if custom_body else default_body
            task = DailyTask.objects.create(
                title=(custom_title or f'ارجاع جدید: {label}')[:180], body=body, link_label='اینجا', link_url='/employee-followups',
                start_date=today, end_date=today + timedelta(days=days), show_body_with_title=True,
                is_information=True, is_active=True, is_starred=is_starred, created_by=request.user,
                source_key=f'{NOTICE_KEY}:{label}'[:80],
            )
            task.assigned_to.set([user])
            created += 1
        return Response({'created': created}, status=status.HTTP_201_CREATED)




class FollowupDeadlineAlertView(APIView):
    """هشدار سراسری دو روز مانده به فعال‌شدن پیگیری ترمی."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role not in ('admin', 'office', 'employee', 'evaluator'):
            return Response({'alerts': [], 'server_now': timezone.now().isoformat()})
        from .followup_tasks import upcoming_followup_deadline_alerts
        alerts = upcoming_followup_deadline_alerts()
        return Response({'alerts': alerts, 'server_now': timezone.now().isoformat()})


class DailyTaskListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        today = timezone.localdate()
        try:  # هشدار خودکار: افراد لیست انتظار که کلاس مناسب دارند (حداکثر هر ۵ دقیقه یک‌بار محاسبه می‌شود)
            from django.core.cache import cache
            if cache.add('leadmatch:last_sync', 1, 300):
                from leads.class_match import sync_class_match_task
                sync_class_match_task(today)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('lead class-match task sync failed')
        archive_cutoff = timezone.now() - timedelta(days=5)
        archived_ids = DailyTask.objects.filter(is_information=False).annotate(last_completion=models.Max('completions__completed_at')).filter(last_completion__lte=archive_cutoff).values('pk')
        # کارِ دارای ددلاینِ گذشته تا وقتی هیچ‌کس انجامش نداده در فهرست می‌ماند (شمارندهٔ تأخیر قرمز)؛ فقط ۳۰ روز اخیر تا کارهای قدیمی فهرست را شلوغ نکنند
        overdue_open = models.Q(is_information=False, end_date__lt=today, end_date__gte=today - timedelta(days=30), completions__isnull=True)
        qs = DailyTask.objects.filter(is_active=True, start_date__lte=today).filter(
            models.Q(end_date__isnull=True) | models.Q(end_date__gte=today) | overdue_open
        ).filter(archived_at__isnull=True).exclude(pk__in=archived_ids).prefetch_related('assigned_to', 'completions', 'replies').distinct()
        if request.user.role not in TASK_MANAGER_ROLES:
            qs = qs.filter(models.Q(audience_mode='normal') | models.Q(assigned_to__isnull=True) | models.Q(assigned_to=request.user)).distinct()
        return Response(DailyTaskSerializer(qs, many=True, context={'request': request}).data)

    def post(self, request):
        if not _task_manager(request.user):
            return Response({'error': 'فقط مدیر یا مسئول آموزش می‌تواند دستور کاری ثبت کند'}, status=status.HTTP_403_FORBIDDEN)
        payload = request.data.copy()
        assigned = payload.pop('assigned_to', [])
        if assigned is None:
            assigned = []
        _apply_repeat(payload)
        serializer = DailyTaskSerializer(data=payload, context={'request': request})
        serializer.is_valid(raise_exception=True)
        try:
            recurrence = serializer.validated_data.pop('recurrence', None)
            task = serializer.save(created_by=request.user)
            if recurrence:
                from .models import RecurringDailyTask
                RecurringDailyTask.objects.create(
                    task=task,
                    reference_slot=recurrence['reference_slot_obj'],
                    cadence_sessions=recurrence['cadence_sessions'],
                    first_session_number=recurrence['first_session_number'],
                    session_count=recurrence['session_count'],
                )
                # رکورد الگو خودش دستورِ قابل‌مشاهده نیست؛ فقط نسخه‌های موعددار نمایش داده شوند.
                from datetime import date
                task.start_date = date(2999, 12, 31)
                task.end_date = date(2999, 12, 31)
                task.save(update_fields=['start_date', 'end_date', 'updated_at'])
            valid_staff = User.objects.filter(id__in=assigned, role__in=TASK_STAFF_ROLES, is_active=True)
            task.assigned_to.set(valid_staff)
            return Response(DailyTaskSerializer(task, context={'request': request}).data, status=status.HTTP_201_CREATED)
        except Exception as exc:  # علت واقعی خطا به‌جای ۵۰۰ مبهم نمایش داده شود و در لاگ هم بماند
            import logging
            logging.getLogger(__name__).exception('daily task create failed')
            return Response({'error': f'ثبت دستور انجام نشد ({type(exc).__name__}: {exc}). اگر مربوط به ستون/جدول است، migrate را اجرا و سرور را restart کنید.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class DailyTaskDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        if not _task_manager(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        task = DailyTask.objects.filter(pk=pk).first()
        if not task:
            return Response({'error': 'دستور کاری پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        payload = request.data.copy()
        assigned = payload.pop('assigned_to', None)
        _apply_repeat(payload, task)
        serializer = DailyTaskSerializer(task, data=payload, partial=True, context={'request': request})
        serializer.is_valid(raise_exception=True)
        task = serializer.save()
        if assigned is not None:
            valid_staff = User.objects.filter(id__in=assigned, role__in=TASK_STAFF_ROLES, is_active=True)
            task.assigned_to.set(valid_staff)
        return Response(DailyTaskSerializer(task, context={'request': request}).data)

    def delete(self, request, pk):
        if not _task_manager(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        task = DailyTask.objects.filter(pk=pk).first()
        if not task:
            return Response({'error': 'دستور کاری پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        try:
            for reply in DailyTaskReply.objects.filter(task=task).exclude(attachment=''):
                try:
                    reply.attachment.delete(save=False)
                except Exception:  # نبودنِ فایل روی دیسک نباید مانع حذف دستور شود
                    pass
            task.delete()
        except Exception as exc:
            import logging
            logging.getLogger(__name__).exception('daily task delete failed')
            return Response({'error': f'حذف دستور انجام نشد ({type(exc).__name__}: {exc})'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        return Response({'message': 'دستور کاری حذف شد'})


class DailyTaskArchiveView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        cutoff = timezone.now() - timedelta(days=5)
        today = timezone.localdate()
        expired_notice = (models.Q(source_key=NOTICE_KEY) | models.Q(source_key__startswith=f'{NOTICE_KEY}:')) & models.Q(end_date__lt=today)
        qs = DailyTask.objects.filter(is_active=True).annotate(
            last_completion=models.Max('completions__completed_at')
        ).filter(
            models.Q(is_information=False) & (models.Q(archived_at__isnull=False) | models.Q(last_completion__lte=cutoff)) | expired_notice
        ).order_by('-archived_at', '-last_completion', '-created_at').prefetch_related('assigned_to', 'completions', 'replies')
        if request.user.role not in TASK_MANAGER_ROLES:
            qs = qs.filter(models.Q(audience_mode='normal') | models.Q(assigned_to__isnull=True) | models.Q(assigned_to=request.user)).distinct()
        return Response(DailyTaskSerializer(qs, many=True, context={'request': request, 'archive_mode': True}).data)

    def post(self, request):
        if request.data.get('action') == 'delete':
            return self._permanently_delete(request)
        if request.user.role not in TASK_MANAGER_ROLES:
            return Response({'error': 'فقط مدیر می‌تواند دستور را به بایگانی منتقل کند'}, status=status.HTTP_403_FORBIDDEN)
        task_id = request.data.get('task_id')
        task = DailyTask.objects.filter(pk=task_id, is_active=True, is_information=False).first()
        if not task:
            return Response({'error': 'دستور کاری پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        target = request.user
        employee_id = request.data.get('employee_id')
        if employee_id:
            target = User.objects.filter(pk=employee_id, role__in=('office', 'employee'), is_active=True).first()
            if not target:
                return Response({'error': 'کارمند انتخاب‌شده معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
        is_self_manager = target.pk == request.user.pk and request.user.role in TASK_MANAGER_ROLES
        if not is_self_manager and task.assigned_to.exists() and not task.assigned_to.filter(pk=target.pk).exists():
            return Response({'error': 'این دستور به این کارمند ارجاع نشده است'}, status=status.HTTP_403_FORBIDDEN)
        if not DailyTaskCompletion.objects.filter(task=task, employee=target, completed_on=timezone.localdate()).exists():
            return Response({'error': 'ابتدا دستور را برای این کارمند انجام‌شده ثبت کنید'}, status=status.HTTP_400_BAD_REQUEST)
        task.archived_at = timezone.now()
        task.save(update_fields=['archived_at'])
        return Response({'archived': True, 'task_id': task.pk})

    def _permanently_delete(self, request):
        if request.user.role not in TASK_MANAGER_ROLES:
            return Response({'error': 'فقط مدیر می‌تواند موارد بایگانی را برای همیشه حذف کند'}, status=status.HTTP_403_FORBIDDEN)
        raw_ids = request.data.get('task_ids', [])
        if not isinstance(raw_ids, list) or not raw_ids:
            return Response({'error': 'فهرست دستورهای انتخاب‌شده خالی است'}, status=status.HTTP_400_BAD_REQUEST)
        cutoff = timezone.now() - timedelta(days=5)
        if request.data.get('force') in (True, 'true', '1', 1):
            # حذف مستقیم یک دستور از فهرست اصلی (حتی انجام‌نشده یا اطلاع‌رسانی) — با POST تا به محدودیت متد DELETE نخورد
            archived_ids = list(DailyTask.objects.filter(pk__in=raw_ids).values_list('pk', flat=True))
        else:
            archived_ids = list(DailyTask.objects.filter(pk__in=raw_ids, is_active=True).annotate(
                last_completion=models.Max('completions__completed_at')
            ).filter(
                models.Q(is_information=False) & (models.Q(archived_at__isnull=False) | models.Q(last_completion__lte=cutoff))
                | (models.Q(source_key=NOTICE_KEY) | models.Q(source_key__startswith=f'{NOTICE_KEY}:')) & models.Q(end_date__lt=timezone.localdate())
            ).values_list('pk', flat=True))
        if not archived_ids:
            return Response({'deleted': 0})
        for reply in DailyTaskReply.objects.filter(task_id__in=archived_ids).exclude(attachment=''):
            reply.attachment.delete(save=False)
        deleted, _ = DailyTask.objects.filter(pk__in=archived_ids).delete()
        return Response({'deleted': deleted})


    def delete(self, request):
        return self._permanently_delete(request)

class DailyTaskStaffView(APIView):
    permission_classes = [IsAuthenticated]
    def get(self, request):
        if not _task_manager(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        staff = User.objects.filter(role__in=('office', 'employee'), is_active=True).order_by('first_name', 'last_name')
        return Response(DailyTaskStaffSerializer(staff, many=True).data)


class DailyTaskCompleteView(APIView):
    permission_classes = [IsAuthenticated]
    def post(self, request, pk):
        if request.user.role not in TASK_STAFF_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        task = DailyTask.objects.filter(pk=pk, is_active=True).first()
        if not task:
            return Response({'error': 'دستور کاری پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if task.is_information:
            return Response({'error': 'این مورد اطلاع‌رسانی است و ثبت انجام ندارد'}, status=status.HTTP_400_BAD_REQUEST)
        today = timezone.localdate()
        if not _task_open_today(task, today):
            return Response({'error': 'این دستور در بازهٔ امروز فعال نیست'}, status=status.HTTP_400_BAD_REQUEST)
        target = request.user
        requested_employee = request.data.get('employee_id')
        if request.user.role in MANAGE_ROLES and requested_employee:
            target = User.objects.filter(pk=requested_employee, role__in=('office', 'employee'), is_active=True).first()
            if not target:
                return Response({'error': 'کارمند انتخاب‌شده معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
        elif requested_employee and str(requested_employee) != str(request.user.pk):
            return Response({'error': 'هر کارمند فقط می‌تواند انجام کار خودش را ثبت کند'}, status=status.HTTP_403_FORBIDDEN)
        if target.role not in ('admin', 'office', 'employee', 'evaluator'):
            return Response({'error': 'این کاربر کارمند نیست'}, status=status.HTTP_400_BAD_REQUEST)
        is_self_manager = target.pk == request.user.pk and request.user.role in TASK_MANAGER_ROLES
        if not is_self_manager and task.assigned_to.exists() and not task.assigned_to.filter(pk=target.pk).exists():
            return Response({'error': 'این دستور به این کارمند ارجاع نشده است'}, status=status.HTTP_403_FORBIDDEN)
        if request.data.get('completed') is False or str(request.data.get('completed', '')).lower() in ('0', 'false', 'off'):
            DailyTaskCompletion.objects.filter(task=task, employee=target, completed_on=today).delete()
            return Response({'completed': False, 'employee_id': target.pk})
        note = str(request.data.get('note') or '').strip()[:4000]
        now = timezone.now()
        deadline = task.deadline_at
        delay_minutes = int((now - deadline).total_seconds() // 60) + 1 if deadline and now > deadline else 0  # تأخیر ثبت‌شده برای همیشه می‌ماند
        completion, created = DailyTaskCompletion.objects.get_or_create(
            task=task, employee=target, completed_on=today, defaults={'note': note, 'delay_minutes': delay_minutes}
        )
        if not created and note and completion.note != note:
            completion.note = note
            completion.save(update_fields=['note'])
        return Response(DailyTaskCompletionSerializer(completion).data)


    def delete(self, request, pk):
        if request.user.role not in TASK_STAFF_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        task = DailyTask.objects.filter(pk=pk, is_active=True).first()
        if not task:
            return Response({'error': 'دستور کاری پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        today = timezone.localdate()
        if not _task_open_today(task, today) and not task.completions.filter(completed_on=today).exists():
            return Response({'error': 'این دستور در بازهٔ امروز فعال نیست'}, status=status.HTTP_400_BAD_REQUEST)
        target = request.user
        requested_employee = request.data.get('employee_id')
        if request.user.role in TASK_MANAGER_ROLES and requested_employee:
            target = User.objects.filter(pk=requested_employee, role__in=('office', 'employee'), is_active=True).first()
            if not target:
                return Response({'error': 'کارمند انتخاب‌شده معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
        elif requested_employee and str(requested_employee) != str(request.user.pk):
            return Response({'error': 'هر کارمند فقط می‌تواند وضعیت انجام خودش را بازگرداند'}, status=status.HTTP_403_FORBIDDEN)
        is_self_manager = target.pk == request.user.pk and request.user.role in TASK_MANAGER_ROLES
        if not is_self_manager and task.assigned_to.exists() and not task.assigned_to.filter(pk=target.pk).exists():
            return Response({'error': 'این دستور به این کارمند ارجاع نشده است'}, status=status.HTTP_403_FORBIDDEN)
        DailyTaskCompletion.objects.filter(task=task, employee=target, completed_on=today).delete()
        return Response({'completed': False, 'employee_id': target.pk})


class DailyTaskReplyCreateView(APIView):
    """POST: پاسخ/توضیح روی یک دستور (با parent اختیاری برای حالت ریپلای)."""
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]
    def post(self, request, pk):
        if request.user.role not in TASK_STAFF_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        task = DailyTask.objects.filter(pk=pk, is_active=True).first()
        if not task:
            return Response({'error': 'دستور کاری پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if not _task_manager(request.user) and task.audience_mode == 'confidential' and task.assigned_to.exists() and not task.assigned_to.filter(pk=request.user.pk).exists():
            return Response({'error': 'این دستور به شما ارجاع نشده است'}, status=status.HTTP_403_FORBIDDEN)
        body = str(request.data.get('body') or '').strip()[:4000]
        if not body:
            return Response({'error': 'متن پاسخ خالی است'}, status=status.HTTP_400_BAD_REQUEST)
        parent = None
        parent_id = request.data.get('parent')
        if parent_id:
            try:
                parent = DailyTaskReply.objects.filter(pk=parent_id, task=task).first()
            except Exception:
                parent = None
            if not parent:
                return Response({'error': 'پیام مورد نظر برای ریپلای پیدا نشد'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            reply = DailyTaskReply.objects.create(
                task=task, author=request.user, parent=parent, body=body,
                attachment=request.FILES.get('attachment'),
                scheduled_at=parse_datetime(str(request.data.get('scheduled_at'))) if request.data.get('scheduled_at') else None,
            )
            return Response(DailyTaskReplySerializer(reply, context={'request': request}).data, status=status.HTTP_201_CREATED)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).exception('daily task reply failed')
            return Response({'error': f'ثبت پاسخ انجام نشد: {exc or type(exc).__name__}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class DailyTaskReplyDetailView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]
    def patch(self, request, pk):
        reply = DailyTaskReply.objects.select_related('task').filter(pk=pk).first()
        if not reply:
            return Response({'error': 'پاسخ پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if reply.author_id != request.user.pk and not _task_manager(request.user):
            return Response({'error': 'فقط نویسنده یا مدیر می‌تواند ویرایش کند'}, status=status.HTTP_403_FORBIDDEN)
        body = str(request.data.get('body', reply.body) or '').strip()[:4000]
        if not body:
            return Response({'error': 'متن پاسخ خالی است'}, status=status.HTTP_400_BAD_REQUEST)
        reply.body = body
        if str(request.data.get('remove_attachment', '')).lower() in ('1', 'true', 'yes') and reply.attachment:
            reply.attachment.delete(save=False)
            reply.attachment = None
        if 'scheduled_at' in request.data:
            reply.scheduled_at = parse_datetime(str(request.data.get('scheduled_at'))) if request.data.get('scheduled_at') else None
        if request.FILES.get('attachment'):
            reply.attachment = request.FILES['attachment']
        reply.save()
        return Response(DailyTaskReplySerializer(reply, context={'request': request}).data)
    def delete(self, request, pk):
        reply = DailyTaskReply.objects.filter(pk=pk).first()
        if not reply:
            return Response({'error': 'پاسخ پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if reply.author_id != request.user.pk and not _task_manager(request.user):
            return Response({'error': 'فقط نویسنده یا مدیر می‌تواند حذف کند'}, status=status.HTTP_403_FORBIDDEN)
        reply.delete()
        return Response({'message': 'پاسخ حذف شد'})
