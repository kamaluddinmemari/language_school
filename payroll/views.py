from rest_framework import generics, status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from django.contrib.auth import get_user_model
from django.db.models import Q
import jdatetime

from .models import EmployeeProfile, SalaryProfile, MonthlyPayroll, LeaveBalance, LeaveRequest, AttendanceLog, OfficialHoliday, HolidayWorkAssignment, OfficeQrToken, YearEndSettlement
from .year_end import calculate, schedule, KIND_LABELS
from .serializers import (
    EmployeeProfileSerializer, SalaryProfileSerializer, MonthlyPayrollSerializer,
    LeaveBalanceSerializer, LeaveRequestSerializer, AttendanceLogSerializer, OfficialHolidaySerializer, HolidayWorkAssignmentSerializer,
)

User = get_user_model()


def is_admin(user):
    return user.role == 'admin'


def allows_multiple_daily_attendance(user):
    """فلگ را مستقیماً از EmployeeProfile بخوان؛ به reverse relation وابسته نباش."""
    return EmployeeProfile.objects.filter(
        user_id=getattr(user, 'id', user),
        allows_multiple_daily_attendance=True,
    ).exists()


_ORDINAL_WORDS = ['اول', 'دوم', 'سوم', 'چهارم', 'پنجم', 'ششم', 'هفتم', 'هشتم', 'نهم', 'دهم']


def _ordinal_fa(n):
    """عدد ترتیبی فارسی — برای پیام «ورود اول»، «ورود دوم» و... (بعد از دهم، عدد ساده می‌نویسد)"""
    if 1 <= n <= len(_ORDINAL_WORDS):
        return _ORDINAL_WORDS[n - 1]
    return f'شماره {n}'


class AdminEditOwnViewMixin:
    """
    قاعده‌ی مشترک بیشتر endpointهای این اپ: مدیر کنترل کامل روی همه دارد (ساخت/ویرایش/حذف برای هر کارمند)؛
    خودِ کارمند (نقش اداری) فقط می‌تواند رکوردهای خودش را ببیند — نه ویرایش، نه رکورد کس دیگری.
    اگر زیرکلاس یک menu_key تعریف کند (مطابق «تنظیمات دسترسی»)، کارمند/کارشناسی که ادمین برایش
    دسترسی edit همان منو را روشن کرده هم می‌تواند ویرایش کند؛ در غیر این صورت (menu_key تعریف
    نشده، مثل پروفایل خودِ کارمندان) فقط مدیر مجاز است.
    """
    menu_key = None

    def get_queryset(self):
        qs = self.queryset_base()
        if is_admin(self.request.user) or (self.menu_key and self._has_menu_edit()):
            user_id = self.request.query_params.get('user')
            return qs.filter(user_id=user_id) if user_id else qs
        return qs.filter(user=self.request.user)

    def _has_menu_edit(self):
        from accounts.menu_permissions import can_edit_menu
        return can_edit_menu(self.request.user, self.menu_key)

    def check_write_permission(self):
        if is_admin(self.request.user):
            return True
        return bool(self.menu_key) and self._has_menu_edit()


class EmployeeProfileListCreateView(AdminEditOwnViewMixin, generics.ListCreateAPIView):
    serializer_class = EmployeeProfileSerializer
    permission_classes = [IsAuthenticated]

    def queryset_base(self):
        return EmployeeProfile.objects.select_related('user')

    def create(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند این اطلاعات را ثبت کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().create(request, *args, **kwargs)


class EmployeeProfileDetailView(AdminEditOwnViewMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = EmployeeProfileSerializer
    permission_classes = [IsAuthenticated]

    def queryset_base(self):
        return EmployeeProfile.objects.select_related('user')

    def update(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند ویرایش کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند حذف کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class SalaryProfileListCreateView(AdminEditOwnViewMixin, generics.ListCreateAPIView):
    """
    تنظیمات پایه‌ی حقوق — مشترک برای همه‌ی کارمندان، نه مخصوص یک نفر؛ همه (مدیر و کارمند) می‌توانند
    ببینند، فقط مدیر یا کسی‌که ادمین دسترسی ویرایش «حقوق و دستمزد» را برایش باز کرده می‌تواند ثبت/ویرایش کند.
    یک رکورد به ازای هر سال کاری (work_year یکتاست).
    """
    menu_key = 'payroll'
    serializer_class = SalaryProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return SalaryProfile.objects.all()

    def create(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند حقوق پایه را ثبت کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().create(request, *args, **kwargs)


class SalaryProfileDetailView(AdminEditOwnViewMixin, generics.RetrieveUpdateDestroyAPIView):
    menu_key = 'payroll'
    serializer_class = SalaryProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return SalaryProfile.objects.all()

    def update(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند ویرایش کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند حذف کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class MonthlyPayrollListCreateView(AdminEditOwnViewMixin, generics.ListCreateAPIView):
    menu_key = 'payroll'
    serializer_class = MonthlyPayrollSerializer
    permission_classes = [IsAuthenticated]

    def queryset_base(self):
        return MonthlyPayroll.objects.select_related('user')

    def create(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند فیش حقوقی ثبت کند'}, status=status.HTTP_403_FORBIDDEN)
        # اگه ساعت کارکرد صریحاً نیومده بود، به‌صورت پیش‌فرض از AttendanceLog همون ماه محاسبه می‌شه
        # (ولی همچنان دستی هم قابل‌جایگزینی/ویرایش هست، چون فقط پیش‌فرضِ اولیه‌ست)
        data = request.data.copy()
        if 'worked_hours' not in data or data.get('worked_hours') in (None, ''):
            try:
                user_id = int(data.get('user'))
                jy = int(data.get('jalali_year'))
                jm = int(data.get('jalali_month'))
                temp = MonthlyPayroll(user_id=user_id, jalali_year=jy, jalali_month=jm)
                data['worked_hours'] = temp.auto_worked_hours
            except (TypeError, ValueError):
                pass
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class MonthlyPayrollDetailView(AdminEditOwnViewMixin, generics.RetrieveUpdateDestroyAPIView):
    menu_key = 'payroll'
    serializer_class = MonthlyPayrollSerializer
    permission_classes = [IsAuthenticated]

    def queryset_base(self):
        return MonthlyPayroll.objects.select_related('user')

    def update(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند ویرایش کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند حذف کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class LeaveBalanceListCreateView(AdminEditOwnViewMixin, generics.ListCreateAPIView):
    menu_key = 'leaves'
    serializer_class = LeaveBalanceSerializer
    permission_classes = [IsAuthenticated]

    def queryset_base(self):
        return LeaveBalance.objects.select_related('user')

    def create(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند سقف مرخصی را تعیین کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().create(request, *args, **kwargs)


class LeaveBalanceDetailView(AdminEditOwnViewMixin, generics.RetrieveUpdateDestroyAPIView):
    menu_key = 'leaves'
    serializer_class = LeaveBalanceSerializer
    permission_classes = [IsAuthenticated]

    def queryset_base(self):
        return LeaveBalance.objects.select_related('user')

    def update(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند ویرایش کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند حذف کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class LeaveRequestListCreateView(generics.ListCreateAPIView):
    """
    GET: مدیر یا کسی‌که ادمین دسترسی «مرخصی» را برایش باز کرده، همه‌ی درخواست‌ها را می‌بیند
    (با فیلتر اختیاری user)؛ در غیر این صورت فقط درخواست‌های خودش را.
    POST: همان‌ها برای هر کارمندی می‌توانند ثبت کنند؛ کارمند عادی فقط برای خودش (با تاریخ/ساعت همان لحظه) — بدون امکان ویرایش بعدی.
    """
    serializer_class = LeaveRequestSerializer
    permission_classes = [IsAuthenticated]

    def _can_manage(self, user):
        from accounts.menu_permissions import can_edit_menu
        return is_admin(user) or can_edit_menu(user, 'leaves')

    def get_queryset(self):
        qs = LeaveRequest.objects.select_related('user', 'decided_by')
        if self._can_manage(self.request.user):
            user_id = self.request.query_params.get('user')
            return qs.filter(user_id=user_id) if user_id else qs
        return qs.filter(user=self.request.user)

    def create(self, request, *args, **kwargs):
        data = request.data.copy()
        if not self._can_manage(request.user):
            # کارمند فقط می‌تواند برای خودش درخواست ثبت کند
            data['user'] = request.user.id
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class LeaveRequestDetailView(generics.RetrieveUpdateDestroyAPIView):
    """مدیر یا کسی‌که ادمین دسترسی «مرخصی» را برایش باز کرده می‌تواند ویرایش/حذف کند (خودِ کارمند فقط ثبت‌کننده است، نه ویرایشگر)."""
    serializer_class = LeaveRequestSerializer
    permission_classes = [IsAuthenticated]

    def _can_manage(self, user):
        from accounts.menu_permissions import can_edit_menu
        return is_admin(user) or can_edit_menu(user, 'leaves')

    def get_queryset(self):
        qs = LeaveRequest.objects.select_related('user', 'decided_by')
        if self._can_manage(self.request.user):
            return qs
        return qs.filter(user=self.request.user)

    def update(self, request, *args, **kwargs):
        if not self._can_manage(request.user):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        if not self._can_manage(request.user):
            return Response({'error': 'دسترسی حذف ندارید'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class LeaveRequestDecideView(APIView):
    """POST: تایید یا رد یک درخواست مرخصی — مدیر یا کسی‌که ادمین دسترسی «مرخصی» را برایش باز کرده."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        from accounts.menu_permissions import can_edit_menu
        if not (is_admin(request.user) or can_edit_menu(request.user, 'leaves')):
            return Response({'error': 'دسترسی تصمیم‌گیری ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            leave = LeaveRequest.objects.get(pk=pk)
        except LeaveRequest.DoesNotExist:
            return Response({'error': 'درخواست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        decision = request.data.get('decision')
        if decision not in ('approved', 'rejected'):
            return Response({'error': "decision باید 'approved' یا 'rejected' باشد"}, status=status.HTTP_400_BAD_REQUEST)
        leave.status = decision
        leave.decided_at = timezone.now()
        leave.decided_by = request.user
        leave.save()
        return Response(LeaveRequestSerializer(leave).data)


class MonthlyPayrollAcknowledgeView(APIView):
    """
    POST: «مشاهده و تایید فیش» — فقط خودِ کارمندِ صاحبِ فیش می‌تواند بزند (نه مدیر برای او).
    تاریخ/ساعت شمسیِ همین لحظه ثبت می‌شود؛ اگر قبلاً تاییدشده باشد، همان تاریخ اول باقی می‌ماند.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            payroll = MonthlyPayroll.objects.get(pk=pk)
        except MonthlyPayroll.DoesNotExist:
            return Response({'error': 'فیش پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if payroll.user_id != request.user.id:
            return Response({'error': 'فقط خودِ کارمند می‌تواند فیش خودش را تایید کند'}, status=status.HTTP_403_FORBIDDEN)
        if not payroll.acknowledged_at:
            payroll.acknowledged_at = timezone.now()
            payroll.save()
        return Response(MonthlyPayrollSerializer(payroll).data)



def approved_daily_leave(user, day):
    """Return approved daily leave for this exact employee only, for this exact day.

    Use user_id rather than a reusable model instance so a leave record can never
    leak from one employee's dashboard into another employee's attendance flow.

    IMPORTANT: end_date is left empty on the request form for a single-day leave
    (see Leaves.js: `if (!body.end_date) delete body.end_date;`). A null end_date
    must therefore mean "only this one day" (start_date == day) — NOT "leave that
    never ends". The previous version used `Q(end_date__isnull=True)` unconditionally,
    which meant a single-day leave, once approved, showed the employee as on leave
    every single day forever afterward.
    """
    user_id = getattr(user, 'id', None) or getattr(user, 'pk', None) or user
    return LeaveRequest.objects.filter(
        user_id=int(user_id), status=LeaveRequest.Status.APPROVED,
        leave_type=LeaveRequest.LeaveType.DAILY, start_date__lte=day,
    ).filter(Q(end_date__gte=day) | Q(end_date__isnull=True, start_date=day)).first()

# ==================== ثبت ساعت ورود و خروج (AttendanceLog) ====================

class MyAttendanceTodayView(APIView):
    """GET: وضعیت ثبت ورود/خروج خودِ کارمند برای همین امروز — برای فعال/غیرفعال کردن دکمه‌های سبز/قرمز داشبورد"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        today = timezone.localtime(timezone.now()).date()
        # وضعیت مرخصی فقط برای کاربر جاری خوانده می‌شود و به‌صورت payload عادی برمی‌گردد.
        # پاسخ 400 در GET باعث می‌شد frontend خطا را نادیده بگیرد و وضعیت قبلی کاربر
        # (از جمله مرخصی کارمند دیگر) روی صفحه باقی بماند.
        leave = approved_daily_leave(request.user.id, today)
        # برای کارمندان چند-ثبتی ممکن است چند رکورد امروز باشد؛ با مرتب‌سازی بر اساس ساعت ورود،
        # آخرین رکورد (باز یا بسته) برای فعال/غیرفعال‌کردن دکمه‌ها معیار قرار می‌گیرد.
        logs_today = list(AttendanceLog.objects.filter(user_id=request.user.id, date=today).order_by('check_in', 'id'))
        latest = logs_today[-1] if logs_today else None
        payload = AttendanceLogSerializer(latest).data if latest else {'date': today.isoformat(), 'check_in': None, 'check_out': None}
        allow_multiple = allows_multiple_daily_attendance(request.user)
        # این فلگ باید مستقل از وجود رکورد امروز ارسال شود؛ کلاینت نباید از
        # sessions_today برای تشخیص تنظیمات کارمند استفاده کند، چون در شروع
        # روز هنوز هیچ رکوردی وجود ندارد.
        payload['allows_multiple_daily_attendance'] = bool(allow_multiple)
        if allow_multiple:
            payload['sessions_today'] = AttendanceLogSerializer(logs_today, many=True).data
            payload['total_hours_today'] = round(sum(float(l.worked_hours or 0) for l in logs_today), 2)
        payload.update({'on_leave': bool(leave), 'leave_message': 'کارمند در مرخصی می‌باشد' if leave else None, 'leave_shift': getattr(leave, 'leave_shift', 'full_day') if leave else None, 'leave_credited_hours': getattr(leave, 'credited_hours_label', '') if leave else None})
        return Response(payload)


class CheckInView(APIView):
    """POST: دکمه‌ی سبز «ثبت ورود» — عادی فقط یک‌بار در روز؛ برای کارمندانی با پرچم
    allows_multiple_daily_attendance (نقش‌هایی مثل خدمات)، هر بار که خروجِ قبلی ثبت شده باشد
    اجازه‌ی یک ورودِ جدید (رکورد جدید) هم داده می‌شود."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        method = getattr(request, '_attendance_method', 'manual')
        today = timezone.localtime(timezone.now()).date()
        leave = approved_daily_leave(request.user.id, today)
        if leave:
            return Response({'error': 'کارمند در مرخصی می‌باشد', 'on_leave': True, 'leave_shift': getattr(leave, 'leave_shift', 'full_day'), 'leave_credited_hours': getattr(leave, 'credited_hours_label', ''),}, status=status.HTTP_400_BAD_REQUEST)

        allow_multiple = allows_multiple_daily_attendance(request.user)
        if allow_multiple:
            open_log = AttendanceLog.objects.filter(user=request.user, date=today, check_in__isnull=False, check_out__isnull=True).order_by('-check_in').first()
            if open_log:
                return Response({'error': f'یک ورودِ بازِ ثبت‌نشده از ساعت {open_log.check_in_time_jalali} دارید — اول باید همان را خروج بزنید'}, status=status.HTTP_400_BAD_REQUEST)
            log = AttendanceLog.objects.create(user=request.user, date=today, check_in=timezone.now(), check_in_method=method)
            check_in_number = AttendanceLog.objects.filter(user=request.user, date=today).count()
            data = AttendanceLogSerializer(log).data
            data['message'] = f'ورود {_ordinal_fa(check_in_number)} شما ثبت شد (ساعت {log.check_in_time_jalali})'
            return Response(data, status=status.HTTP_201_CREATED)

        log, created = AttendanceLog.objects.get_or_create(user=request.user, date=today)
        if log.check_in:
            return Response({'error': f'شما قبلاً امروز ساعت {log.check_in_time_jalali} ورودتان را با {log.check_in_method_label or "دکمه"} ثبت کرده‌اید — هر روز فقط یک‌بار قابل ثبت است'}, status=status.HTTP_400_BAD_REQUEST)
        log.check_in = timezone.now()
        log.check_in_method = method
        log.save(update_fields=['check_in', 'check_in_method', 'updated_at'])
        return Response(AttendanceLogSerializer(log).data, status=status.HTTP_201_CREATED)


class CheckOutView(APIView):
    """POST: دکمه‌ی قرمز «ثبت خروج» — عادی فقط یک‌بار در روز؛ برای کارمندان چند-ثبتی، همیشه
    روی آخرین ورودِ بازِ (بدون خروج) همان روز اعمال می‌شود."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        method = getattr(request, '_attendance_method', 'manual')
        today = timezone.localtime(timezone.now()).date()

        allow_multiple = allows_multiple_daily_attendance(request.user)
        if allow_multiple:
            log = AttendanceLog.objects.filter(user=request.user, date=today, check_in__isnull=False, check_out__isnull=True).order_by('-check_in').first()
            if not log:
                return Response({'error': 'اول باید ورودتان را ثبت کنید'}, status=status.HTTP_400_BAD_REQUEST)
            log.check_out = timezone.now()
            log.check_out_method = method
            log.save(update_fields=['check_out', 'check_out_method', 'updated_at'])
            check_out_number = AttendanceLog.objects.filter(user=request.user, date=today, check_out__isnull=False).count()
            data = AttendanceLogSerializer(log).data
            data['message'] = f'خروج {_ordinal_fa(check_out_number)} شما ثبت شد (ساعت {log.check_out_time_jalali})'
            return Response(data)

        log = AttendanceLog.objects.filter(user=request.user, date=today).first()
        if not log or not log.check_in:
            return Response({'error': 'اول باید ورودتان را ثبت کنید'}, status=status.HTTP_400_BAD_REQUEST)
        if log.check_out:
            return Response({'error': f'شما قبلاً امروز ساعت {log.check_out_time_jalali} خروجتان را با {log.check_out_method_label or "دکمه"} ثبت کرده‌اید — هر روز فقط یک‌بار قابل ثبت است'}, status=status.HTTP_400_BAD_REQUEST)
        log.check_out = timezone.now()
        log.check_out_method = method
        log.save(update_fields=['check_out', 'check_out_method', 'updated_at'])
        return Response(AttendanceLogSerializer(log).data)


class OfficeQrGenerateView(APIView):
    """مدیر QR محل ورود/خروج کارکنان را تولید، چرخش یا غیرفعال می‌کند."""
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _payload(token):
        return {
            'qr_token': str(token.token),
            'payload': f'LSCHOOL-OFFICE:{token.token}',
            'is_active': token.is_active,
            'created_at': token.created_at,
        }

    def get(self, request):
        """فقط QR فعالِ فعلی را برمی‌گرداند — بدون چرخش. برای نمایش/چاپ QR قبلی وقتی صفحه دوباره باز می‌شود."""
        if not is_admin(request.user):
            return Response({'error': 'فقط مدیر می‌تواند QR اداری را ببیند'}, status=status.HTTP_403_FORBIDDEN)
        token = OfficeQrToken.objects.filter(is_active=True).order_by('-created_at').first()
        if not token:
            token = OfficeQrToken.objects.create()
        return Response(self._payload(token))

    def post(self, request):
        if not is_admin(request.user):
            return Response({'error': 'فقط مدیر می‌تواند QR اداری تولید کند'}, status=status.HTTP_403_FORBIDDEN)

        action = request.data.get('action')

        if action == 'disable':
            token = OfficeQrToken.objects.filter(is_active=True).order_by('-created_at').first()
            if not token:
                return Response({'error': 'QR فعالی برای غیرفعال‌کردن وجود ندارد'}, status=status.HTTP_400_BAD_REQUEST)
            token.is_active = False
            token.save(update_fields=['is_active', 'updated_at'])
            return Response(self._payload(token))

        # پیش‌فرض: تولید/چرخش QR جدید (دکمه‌ی «تولید QR جدید و غیرفعال‌کردن قبلی»)
        token = OfficeQrToken.objects.filter(is_active=True).order_by('-created_at').first()
        if token:
            token.rotate()
        else:
            token = OfficeQrToken.objects.create()
        return Response(self._payload(token))


class OfficeQrAttendanceView(APIView):
    """اسکن QR دقیقاً همان CheckInView/CheckOutView را اجرا می‌کند؛ مرخصی همان‌جا مسدود می‌شود."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from accounts.models import AttendanceAccessSettings
        toggle = AttendanceAccessSettings.get_current()
        if not toggle.office_attendance_enabled:
            return Response({'error': 'ثبت حضور و غیاب با QR فعلاً توسط مدیر غیرفعال شده است'}, status=status.HTTP_403_FORBIDDEN)
        raw = str(request.data.get('qr_token') or '').strip()
        parts = raw.split(':')
        token = parts[-1] if len(parts) == 2 and parts[0] == 'LSCHOOL-OFFICE' else raw
        if not OfficeQrToken.objects.filter(token=token, is_active=True).exists():
            return Response({'error': 'QR اداری نامعتبر یا غیرفعال است'}, status=status.HTTP_400_BAD_REQUEST)
        action = request.data.get('action')
        today = timezone.localtime(timezone.now()).date()
        leave = approved_daily_leave(request.user.id, today)
        if leave:
            return Response({
                'error': 'کارمند در مرخصی می‌باشد',
                'on_leave': True,
                'leave_shift': getattr(leave, 'leave_shift', 'full_day'),
                'leave_credited_hours': getattr(leave, 'credited_hours_label', ''),
            }, status=status.HTTP_400_BAD_REQUEST)
        request._attendance_method = 'qr'
        if action == 'check_in':
            response = CheckInView().post(request)
        elif action == 'check_out':
            response = CheckOutView().post(request)
        else:
            return Response({'error': 'عملیات ورود یا خروج معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
        return response


class AttendanceLogListCreateView(AdminEditOwnViewMixin, generics.ListCreateAPIView):
    """GET: مدیر یا دارنده‌ی دسترسی ویرایش «ساعت کاری» لیست کامل (با فیلتر user/تاریخ)، کارمند فقط لیست خودش. POST: همان‌ها (برای اصلاح دستی/افزودن رکورد فراموش‌شده)"""
    menu_key = 'working-hours'
    serializer_class = AttendanceLogSerializer
    permission_classes = [IsAuthenticated]

    def queryset_base(self):
        qs = AttendanceLog.objects.select_related('user')
        date_from = self.request.query_params.get('date_from')
        date_to = self.request.query_params.get('date_to')
        if date_from:
            qs = qs.filter(date__gte=date_from)
        if date_to:
            qs = qs.filter(date__lte=date_to)
        return qs

    def create(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند رکورد حضور دستی ثبت کند'}, status=status.HTTP_403_FORBIDDEN)
        data = request.data.copy()
        target_user_id = data.get('user')
        attendance_date = data.get('date') or timezone.localdate()
        if target_user_id and approved_daily_leave(target_user_id, attendance_date):
            return Response({'error': 'این کارمند در تاریخ انتخاب‌شده مرخصی دارد و ثبت ورود/خروج برای او مجاز نیست.', 'on_leave': True}, status=status.HTTP_400_BAD_REQUEST)
        data['edited_by_admin'] = True
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class AttendanceLogDetailView(AdminEditOwnViewMixin, generics.RetrieveUpdateDestroyAPIView):
    """مدیر یا دارنده‌ی دسترسی ویرایش «ساعت کاری» می‌تواند ساعت/تاریخ ورود-خروج ثبت‌شده را دستی اصلاح یا حذف کند"""
    menu_key = 'working-hours'
    serializer_class = AttendanceLogSerializer
    permission_classes = [IsAuthenticated]

    def queryset_base(self):
        return AttendanceLog.objects.select_related('user')

    def update(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند اصلاح کند'}, status=status.HTTP_403_FORBIDDEN)
        data = request.data.copy()
        data['edited_by_admin'] = True
        serializer = self.get_serializer(self.get_object(), data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        if not self.check_write_permission():
            return Response({'error': 'فقط مدیر می‌تواند حذف کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class AttendanceSummaryView(APIView):
    """
    GET: خلاصه‌ی ساعات کارکرد روزانه/هفتگی/ماهانه‌ی یک کارمند — مدیر با ?user=<id>، کارمند برای خودش.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        target_user = request.user
        if is_admin(request.user):
            user_id = request.query_params.get('user')
            if user_id:
                try:
                    target_user = User.objects.get(pk=user_id)
                except User.DoesNotExist:
                    return Response({'error': 'کارمند پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        elif request.query_params.get('user') and str(request.query_params.get('user')) != str(request.user.id):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)

        today = timezone.localtime(timezone.now()).date()
        today_jalali = __import__('jdatetime').date.fromgregorian(date=today)

        def hours_minutes(value):
            total_minutes = max(0, round(float(value or 0) * 60))
            return f'{total_minutes // 60} ساعت و {total_minutes % 60:02d} دقیقه'

        logs = AttendanceLog.objects.filter(user=target_user).order_by('-date')

        # امروز — برای کارمندان چند-ثبتی ممکن است چند رکورد در همین روز باشد؛ همه جمع می‌شوند.
        today_logs = [l for l in logs if l.date == today]
        today_hours = round(sum(float(l.worked_hours or 0) for l in today_logs), 2)

        # همین هفته‌ی شمسی (شنبه تا امروز)
        weekday = (today_jalali.weekday() + 1) % 7  # jdatetime: شنبه=0
        week_start = today - timezone.timedelta(days=(today_jalali.weekday()))
        week_hours = sum(l.worked_hours for l in logs if l.date >= week_start)

        # همین ماه شمسی
        month_hours = 0.0
        daily_breakdown = []
        for l in logs:
            jd = __import__('jdatetime').date.fromgregorian(date=l.date)
            if jd.year == today_jalali.year and jd.month == today_jalali.month:
                month_hours += l.worked_hours
                daily_breakdown.append({
                    'date_jalali': l.date_jalali, 'check_in': l.check_in_time_jalali,
                    'check_out': l.check_out_time_jalali, 'worked_hours': l.worked_hours,
                    'worked_hours_label': hours_minutes(l.worked_hours),
                })

        return Response({
            'user': target_user.id, 'user_full_name': target_user.get_full_name(),
            'today_hours': today_hours,
            'today_hours_label': hours_minutes(today_hours),
            'week_hours': round(week_hours, 2),
            'week_hours_label': hours_minutes(week_hours),
            'month_hours': round(month_hours, 2),
            'month_hours_label': hours_minutes(month_hours),
            'jalali_year': today_jalali.year, 'jalali_month': today_jalali.month,
            'daily_breakdown': sorted(daily_breakdown, key=lambda x: x['date_jalali']),
        })


class OfficialHolidayListCreateView(generics.ListCreateAPIView):
    serializer_class = OfficialHolidaySerializer
    permission_classes = [IsAuthenticated]

    def _can_manage(self, user):
        from accounts.menu_permissions import can_edit_menu
        return is_admin(user) or can_edit_menu(user, 'payroll')

    def get_queryset(self):
        return OfficialHoliday.objects.all() if self._can_manage(self.request.user) else OfficialHoliday.objects.none()

    def perform_create(self, serializer):
        if not self._can_manage(self.request.user):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied('دسترسی ثبت تعطیلی رسمی ندارید')
        serializer.save()


class OfficialHolidayDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = OfficialHolidaySerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        from accounts.menu_permissions import can_edit_menu
        can_manage = is_admin(self.request.user) or can_edit_menu(self.request.user, 'payroll')
        return OfficialHoliday.objects.all() if can_manage else OfficialHoliday.objects.none()


class HolidayWorkAssignmentListCreateView(generics.ListCreateAPIView):
    serializer_class = HolidayWorkAssignmentSerializer
    permission_classes = [IsAuthenticated]

    def _can_manage(self, user):
        from accounts.menu_permissions import can_edit_menu
        return is_admin(user) or can_edit_menu(user, 'payroll')

    def get_queryset(self):
        return HolidayWorkAssignment.objects.select_related('holiday', 'user').all() if self._can_manage(self.request.user) else HolidayWorkAssignment.objects.none()

    def perform_create(self, serializer):
        if not self._can_manage(self.request.user):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied('فقط مدیر می‌تواند کارکرد تعطیلی رسمی را ثبت کند')
        serializer.save()


class HolidayWorkAssignmentDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = HolidayWorkAssignmentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        from accounts.menu_permissions import can_edit_menu
        can_manage = is_admin(self.request.user) or can_edit_menu(self.request.user, 'payroll')
        return HolidayWorkAssignment.objects.select_related('holiday', 'user').all() if can_manage else HolidayWorkAssignment.objects.none()


from django.core.cache import cache
from .models import EmployeePerformanceSettings, EmployeePerformanceRecord
from .serializers import EmployeePerformanceSettingsSerializer, EmployeePerformanceRecordSerializer
from . import performance_engine as perf_engine


def _can_manage_performance(user):
    from accounts.menu_permissions import can_edit_menu
    return is_admin(user) or can_edit_menu(user, 'payroll')


def _parse_date(value):
    import datetime as _dt
    try:
        return _dt.date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


class EmployeePerformanceSettingsView(APIView):
    permission_classes = [IsAuthenticated]
    def get(self, request):
        return Response(EmployeePerformanceSettingsSerializer(EmployeePerformanceSettings.current()).data)
    def patch(self, request):
        if not _can_manage_performance(request.user):
            return Response({'error': 'فقط مدیر می‌تواند تنظیمات امتیازدهی را تغییر دهد'}, status=status.HTTP_403_FORBIDDEN)
        obj = EmployeePerformanceSettings.current()
        serializer = EmployeePerformanceSettingsSerializer(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        incoming = {name: serializer.validated_data.get(name, getattr(obj, name)) for name in (
            'attendance_weight', 'leave_weight', 'progress_weight', 'dropout_weight',
            'unregistered_debtor_weight', 'speed_weight', 'satisfaction_weight')}
        if sum(incoming.values()) <= 0:
            return Response({'error': 'جمع وزن‌ها باید بیشتر از صفر باشد'}, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        cache.delete_many([k for k in cache.get('performance_refresh_keys', [])])
        return Response(serializer.data)


class EmployeePerformanceRecordListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = EmployeePerformanceRecordSerializer
    def get_queryset(self):
        qs = EmployeePerformanceRecord.objects.select_related('user')
        if is_admin(self.request.user) or self.request.user.role in ('office', 'evaluator'):
            user_id = self.request.query_params.get('user')
            return qs.filter(user_id=user_id) if user_id else qs
        return qs.filter(user=self.request.user)
    def create(self, request, *args, **kwargs):
        """ثبت دستی امتیاز حذف شد: این مسیر فقط رضایت مدیر/توضیح را ثبت و دورهٔ خواسته‌شده را از روی داده‌ها محاسبه می‌کند."""
        if not _can_manage_performance(request.user):
            return Response({'error': 'فقط مدیر می‌تواند امتیاز عملکرد ثبت کند'}, status=status.HTTP_403_FORBIDDEN)
        user = User.objects.filter(pk=request.data.get('user'), role__in=perf_engine.STAFF_ROLES, is_active=True).first()
        if not user:
            return Response({'error': 'کارمند انتخاب‌شده معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
        ptype = request.data.get('period_type') or 'monthly'
        if ptype not in ('daily', 'weekly', 'monthly'):
            return Response({'error': 'نوع دوره نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        day = _parse_date(request.data.get('period_start')) or timezone.localdate()
        start, end = perf_engine.period_for(ptype, day)
        satisfaction = request.data.get('satisfaction_score')
        if satisfaction in ('', None):
            satisfaction = None
        else:
            try:
                satisfaction = float(satisfaction)
            except (TypeError, ValueError):
                return Response({'error': 'نمرهٔ رضایت باید عدد باشد'}, status=status.HTTP_400_BAD_REQUEST)
            if not 0 <= satisfaction <= 100:
                return Response({'error': 'نمرهٔ رضایت باید بین ۰ تا ۱۰۰ باشد'}, status=status.HTTP_400_BAD_REQUEST)
        record = perf_engine.refresh_record(user, ptype, start, end, force=True, by=request.user, satisfaction=satisfaction, notes=request.data.get('notes'))
        if record is None:
            return Response({'error': 'برای این دوره داده‌ای برای سنجش وجود ندارد (مثلاً روز تعطیل)'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(EmployeePerformanceRecordSerializer(record).data, status=status.HTTP_201_CREATED)


class EmployeePerformanceRecordDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = EmployeePerformanceRecordSerializer
    def get_queryset(self):
        qs = EmployeePerformanceRecord.objects.select_related('user')
        return qs if is_admin(self.request.user) or self.request.user.role in ('office', 'evaluator') else qs.filter(user=self.request.user)
    def update(self, request, *args, **kwargs):
        if not _can_manage_performance(request.user):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        obj = self.get_object()
        satisfaction = request.data.get('satisfaction_score')
        if satisfaction in ('', None):
            satisfaction = None
        else:
            try:
                satisfaction = float(satisfaction)
            except (TypeError, ValueError):
                return Response({'error': 'نمرهٔ رضایت باید عدد باشد'}, status=status.HTTP_400_BAD_REQUEST)
            if not 0 <= satisfaction <= 100:
                return Response({'error': 'نمرهٔ رضایت باید بین ۰ تا ۱۰۰ باشد'}, status=status.HTTP_400_BAD_REQUEST)
        record = perf_engine.refresh_record(obj.user, obj.period_type, obj.period_start, obj.period_end, force=True,
                                            by=request.user, satisfaction=satisfaction, notes=request.data.get('notes'))
        return Response(EmployeePerformanceRecordSerializer(record or obj).data)
    def destroy(self, request, *args, **kwargs):
        if not _can_manage_performance(request.user):
            return Response({'error': 'دسترسی حذف ندارید'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class EmployeePerformanceRecalculateView(APIView):
    """محاسبهٔ مجدد اجباری (حتی برای دورهٔ قفل‌شده) — فقط مدیر؛ مثلاً پس از اصلاح داده‌های مبنا."""
    permission_classes = [IsAuthenticated]
    def post(self, request):
        if not _can_manage_performance(request.user):
            return Response({'error': 'فقط مدیر می‌تواند محاسبه مجدد انجام دهد'}, status=status.HTTP_403_FORBIDDEN)
        users = User.objects.filter(pk=request.data['user']) if request.data.get('user') else perf_engine.staff_users()
        count = 0
        for user in users.filter(role__in=perf_engine.STAFF_ROLES, is_active=True):
            for record in EmployeePerformanceRecord.objects.filter(user=user, source='auto'):
                perf_engine.refresh_record(user, record.period_type, record.period_start, record.period_end, force=True, by=request.user)
                count += 1
            perf_engine.refresh_user(user)
        cache.delete_many(list(cache.get('performance_refresh_keys', [])))
        return Response({'recalculated': count})


def _refresh_cached(user):
    # کلید نسخه‌دار، محدودکنندهٔ قدیمیِ ۵دقیقه‌ای را پس از انتشار بی‌اثر می‌کند.
    key = f'performance_refresh_v2_{user.pk}'
    lock_key = f'{key}_lock'
    # قفل جدا از محدودکننده است تا محاسبهٔ طولانی باعث اجرای همزمان نشود.
    if not cache.add(lock_key, 1, 300):
        return
    try:
        if not cache.add(key, 1, 30):
            return
        perf_engine.refresh_user(user)
    except Exception:
        cache.delete(key)
        raise
    finally:
        cache.delete(lock_key)
    keys = set(cache.get('performance_refresh_keys', []))
    keys.add(key)
    cache.set('performance_refresh_keys', list(keys), 3600)


class EmployeePerformanceSummaryView(APIView):
    permission_classes = [IsAuthenticated]
    def get(self, request):
        manager_view = is_admin(request.user)
        users = list(perf_engine.staff_users()) if manager_view else [request.user]
        user_id = request.query_params.get('user')
        if user_id and manager_view:
            users = [u for u in users if str(u.pk) == str(user_id)] or users
        if request.user.role in perf_engine.STAFF_ROLES or manager_view:
            for user in users:
                if user.role in perf_engine.STAFF_ROLES:
                    try:
                        _refresh_cached(user)
                    except Exception:
                        import logging
                        logging.getLogger(__name__).exception('performance refresh failed for %s', user.pk)
        settings_obj = EmployeePerformanceSettings.current()
        qs = EmployeePerformanceRecord.objects.select_related('user').filter(user__in=users).order_by('-period_start', 'user_id')
        records = list(qs[:1500])
        ranking = []
        today = timezone.localdate()
        month_start, month_end = perf_engine.jalali_month_range(today)
        for user in users:
            monthly = [r for r in records if r.user_id == user.id and r.period_type == 'monthly']
            if not monthly:
                continue
            overall = perf_engine.overall_score(monthly)
            current = next((r for r in monthly if r.period_start == month_start), None) or sorted(monthly, key=lambda r: r.period_start)[-1]
            ranking.append({
                'user': user.id, 'name': user.get_full_name() or user.username, 'score': overall, 'overall_score': overall, 'rank': None,
                'months_counted': len(monthly), 'eligible': current.eligible_for_bonus, 'record_id': current.id,
                'current_month_score': current.total_score, 'bonus_percent': current.bonus_percent, 'bonus_amount': current.bonus_amount,
                'payslip_approved': current.approved_for_payslip, 'is_current_month': current.period_start == month_start,
                'coaching': current.coaching, 'status': 'strong' if overall >= 90 else ('ok' if overall >= 75 else 'weak'),
            })
        ranking.sort(key=lambda item: item['score'], reverse=True)
        for index, item in enumerate(ranking, 1):
            item['rank'] = index
        alerts = [{'user': r.user_id, 'name': r.user.get_full_name() or r.user.username, 'record_id': r.id,
                   'score': r.total_score, 'bonus_percent': r.bonus_percent, 'bonus_amount': r.bonus_amount,
                   'month': '/'.join(map(str, r.jalali_year_month))}
                  for r in records if r.period_type == 'monthly' and r.period_end < today and r.eligible_for_bonus
                  and r.bonus_amount and not r.approved_for_payslip and not r.bonus_rejected]
        return Response({
            'settings': EmployeePerformanceSettingsSerializer(settings_obj).data,
            'records': EmployeePerformanceRecordSerializer(records, many=True).data,
            'ranking': ranking,
            'bonus_alerts': alerts,
            'server_time': timezone.now().isoformat(),
            'today': today.isoformat(),
        })


class FollowupTodayQuotaView(APIView):
    """سهمیهٔ امروزِ پیگیری‌ها برای یک کارمند یا همهٔ کارمندان."""
    permission_classes = [IsAuthenticated]
    def get(self, request):
        from class_management.models import Term, get_current_term
        from . import quota
        if request.user.role not in ('admin', 'office', 'employee', 'evaluator'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        term_id = str(request.query_params.get('term_id') or '')
        today = timezone.localdate()
        term = Term.objects.filter(pk=term_id).first() if term_id.isdigit() else get_current_term(today)
        users = perf_engine.staff_users()
        if request.user.role == 'employee' or request.query_params.get('mine'):
            users = users.filter(pk=request.user.pk)
        elif str(request.query_params.get('employee_id') or '').isdigit():
            users = users.filter(pk=request.query_params['employee_id'])
        if term:  # ثبت‌نام‌های تازه پیش از محاسبهٔ سهمیه اعمال می‌شوند
            from leads.views import _refresh_registrations
            _refresh_registrations(term.pk)
        items = quota.today_quota(users, term, EmployeePerformanceSettings.current(), today) if term else {}
        return Response({'date_jalali': quota.jalali(today), 'items': items})


class EmployeePerformanceApplyPayslipView(APIView):
    permission_classes = [IsAuthenticated]
    def post(self, request, pk):
        if not is_admin(request.user):
            return Response({'error': 'فقط مدیر می‌تواند پاداش را تأیید یا رد کند'}, status=status.HTTP_403_FORBIDDEN)
        record = EmployeePerformanceRecord.objects.filter(pk=pk).select_related('user').first()
        if not record:
            return Response({'error': 'رکورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if record.period_type != 'monthly':
            return Response({'error': 'پاداش فقط بر اساس امتیاز ماهانه به فیش می‌رود'}, status=status.HTTP_400_BAD_REQUEST)
        approve = bool(request.data.get('approved', True))
        reject = not approve and bool(request.data.get('reject'))
        if (approve or reject) and record.period_end >= timezone.localdate():
            return Response({'error': 'ماه هنوز تمام نشده است؛ تأیید یا رد بعد از پایان ماه انجام می‌شود'}, status=status.HTTP_400_BAD_REQUEST)
        if (approve or reject) and not record.is_final:
            record = perf_engine.refresh_record(record.user, 'monthly', record.period_start, record.period_end) or record
        if approve and not record.eligible_for_bonus:
            return Response({'error': 'امتیاز این ماه به آستانهٔ پاداش نرسیده است'}, status=status.HTTP_400_BAD_REQUEST)
        record.approved_for_payslip = approve
        record.bonus_rejected = reject
        record.save(update_fields=['approved_for_payslip', 'bonus_rejected', 'updated_at'])
        if approve or reject:
            where = ' و در فیش حقوقی ثبت می‌شود' if approve and EmployeePerformanceSettings.current().include_in_payslip else ''
            perf_engine.notify([record.user], 'تأیید پاداش' if approve else 'پاداش تأیید نشد',
                               f'پاداش عملکرد شما ({record.bonus_amount:,} تومان) ' + (f'تأیید شد{where}.' if approve else 'توسط مدیر تأیید نشد.'))
        year, month = record.jalali_year_month
        year = int(request.data.get('jalali_year') or year)
        month = int(request.data.get('jalali_month') or month)
        if approve and EmployeePerformanceSettings.current().include_in_payslip:
            payroll, _ = MonthlyPayroll.objects.get_or_create(user=record.user, jalali_year=year, jalali_month=month)
            payroll.bonus_amount = record.bonus_amount
            payroll.performance_record = record
            payroll.save(update_fields=['bonus_amount', 'performance_record', 'updated_at'])
        elif not approve:
            for payroll in MonthlyPayroll.objects.filter(performance_record=record):
                payroll.bonus_amount = 0
                payroll.performance_record = None
                payroll.save(update_fields=['bonus_amount', 'performance_record', 'updated_at'])
        return Response(EmployeePerformanceRecordSerializer(record).data)


class YearEndSettlementView(APIView):
    """GET: محاسبه و تنظیمات (مدیر: هر کارمند؛ کارمند: خودش). POST: ذخیره و تأیید (فقط مدیر)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            year = int(request.query_params.get('year'))
            user_id = int(request.query_params.get('user') or request.user.pk)
        except (TypeError, ValueError):
            return Response({'error': 'ورودی نامعتبر است'}, status=400)
        if not is_admin(request.user):
            user_id = request.user.pk
        user = User.objects.filter(pk=user_id).first()
        if not user:
            return Response({'error': 'کارمند پیدا نشد'}, status=404)
        data = calculate(user, year)
        data['settlements'] = {s.kind: {
            'installments': s.installments, 'start_year': s.start_year, 'start_month': s.start_month,
            'deduct_prepaid': s.deduct_prepaid, 'approved': s.approved, 'amount': s.amount,
        } for s in YearEndSettlement.objects.filter(user=user, jalali_year=year)}
        return Response(data)

    def post(self, request):
        if not is_admin(request.user):
            return Response({'error': 'تأیید فقط با مدیر است'}, status=403)
        d = request.data
        try:
            year, count = int(d['year']), int(d['installments'])
            start_year, start_month = int(d['start_year']), int(d['start_month'])
            user = User.objects.get(pk=int(d['user']))
            kind = d['kind']
        except (KeyError, TypeError, ValueError, User.DoesNotExist):
            return Response({'error': 'ورودی نامعتبر است'}, status=400)
        if kind not in KIND_LABELS or not (1 <= count <= 12 and 1 <= start_month <= 12 and 1300 < start_year < 1600):
            return Response({'error': 'تعداد قسط یا ماه شروع نامعتبر است'}, status=400)
        approved, deduct = bool(d.get('approved')), bool(d.get('deduct_prepaid', True))
        amount = 0
        if approved:
            data = calculate(user, year)
            if 'error' in data:
                return Response({'error': data['error']}, status=400)
            amount = data[kind]
            if kind == 'severance' and deduct:
                amount = max(0, amount - data['severance_prepaid'])
        old = YearEndSettlement.objects.filter(user=user, jalali_year=year, kind=kind).first()
        # فیشی که کارمند تأیید کرده نباید تغییر کند
        touched = []
        if old and old.approved:
            touched += schedule(old.amount, old.installments, old.start_year, old.start_month)
        if approved:
            touched += schedule(amount, count, start_year, start_month)
        for item in touched:
            if MonthlyPayroll.objects.filter(user=user, jalali_year=item['year'], jalali_month=item['month'], acknowledged_at__isnull=False).exists():
                return Response({'error': f'فیش {item["year"]}/{item["month"]} را کارمند تأیید کرده و قابل تغییر نیست؛ ماه شروع دیگری انتخاب کنید.'}, status=400)
        YearEndSettlement.objects.update_or_create(user=user, jalali_year=year, kind=kind, defaults={
            'installments': count, 'start_year': start_year, 'start_month': start_month, 'deduct_prepaid': deduct,
            'approved': approved, 'amount': amount,
            'approved_by': request.user if approved else None, 'approved_at': timezone.now() if approved else None,
        })
        return Response({'ok': True, 'amount': amount})

