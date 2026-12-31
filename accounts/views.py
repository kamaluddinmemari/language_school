from rest_framework import generics, status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from django.utils import timezone
from django.core.exceptions import MultipleObjectsReturned
from django.db import IntegrityError, transaction
from datetime import timedelta, datetime, date
import random
import re
import json

try:
    import openpyxl
except ImportError:
    openpyxl = None
try:
    import xlrd  # فقط برای خواندن فرمت قدیمی .xls (پیش از Excel 2007) — openpyxl فقط .xlsx می‌خواند
except ImportError:
    xlrd = None
from .models import User, OTPCode, PriceSetting, AppearanceSettings, MenuPermission, AttendanceAccessSettings, AppAccessSettings, MobileMenuVisibility, DailyActivity
from .menu_permissions import MENU_ITEMS, MENU_KEYS, CONFIGURABLE_ROLES, EDIT_ENFORCED_MENUS, VIEW_ENFORCED_ONLY_MENUS, get_effective_permissions, get_all_effective_permissions, can_edit_menu, can_view_menu
import string
from .serializers import (
    RegisterSerializer,
    ForgotPasswordSerializer,
    ResetPasswordSerializer,
    UserProfileSerializer,
    TeacherSerializer,
    OfficeStaffSerializer,
    PriceSettingSerializer,
    StudentSerializer,
    UserRoleSerializer,
    AppearanceSettingsSerializer,
    AttendanceAccessSettingsSerializer,
    AppAccessSettingsSerializer,
    MobileMenuVisibilitySerializer
)


class RegisterView(generics.CreateAPIView):
    queryset = User.objects.all()
    permission_classes = [AllowAny]
    serializer_class = RegisterSerializer


class ForgotPasswordView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        if serializer.is_valid():
            phone = serializer.validated_data['phone']
            try:
                user = User.objects.get(phone=phone)
            except User.DoesNotExist:
                return Response(
                    {'error': 'کاربری با این شماره پیدا نشد'},
                    status=status.HTTP_404_NOT_FOUND
                )
            except MultipleObjectsReturned:
                return Response(
                    {'error': 'چند حساب کاربری با این شماره موبایل ثبت شده (مثلاً چند خواهر/برادر با شماره‌ی مشترک) — برای بازیابی رمز عبور، لطفاً با نام کاربری وارد شوید یا با آموزشگاه تماس بگیرید'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            code = str(random.randint(100000, 999999))
            expires_at = timezone.now() + timedelta(minutes=5)
            OTPCode.objects.create(
                user=user,
                code=code,
                expires_at=expires_at
            )
            print(f'کد OTP برای {phone}: {code}')
            return Response(
                {'message': 'کد تایید ارسال شد'},
                status=status.HTTP_200_OK
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class ResetPasswordView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)
        if serializer.is_valid():
            phone = serializer.validated_data['phone']
            code = serializer.validated_data['code']
            new_password = serializer.validated_data['new_password']
            try:
                user = User.objects.get(phone=phone)
                otp = OTPCode.objects.filter(
                    user=user,
                    code=code,
                    is_used=False,
                    expires_at__gt=timezone.now()
                ).latest('created_at')
            except (User.DoesNotExist, OTPCode.DoesNotExist):
                return Response(
                    {'error': 'کد نامعتبر یا منقضی شده'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            except MultipleObjectsReturned:
                return Response(
                    {'error': 'چند حساب کاربری با این شماره موبایل ثبت شده — برای بازیابی رمز عبور، لطفاً با نام کاربری وارد شوید یا با آموزشگاه تماس بگیرید'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            user.set_password(new_password)
            user.last_generated_password = ''  # از این پس رمز واقعی را فقط خودِ کاربر می‌داند
            user.save()
            otp.is_used = True
            otp.save()
            return Response(
                {'message': 'رمز عبور با موفقیت تغییر کرد'},
                status=status.HTTP_200_OK
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class UserProfileView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = UserProfileSerializer

    def get_object(self):
        return self.request.user


class TeacherListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = TeacherSerializer

    def get_queryset(self):
        # انتخاب استاد در پنل کلاس‌های خصوصی باید مستقل از روشن/خاموش بودن
        # منوی «مدیریت استادها» قابل استفاده باشد.
        if self.request.user.role not in ('admin', 'evaluator'):
            return User.objects.none()
        teachers = User.objects.filter(role__in=User.TEACHER_LIKE_ROLES)
        # فهرست‌های انتخابی فقط استادان فعال را نشان دهند؛ مدیریت با پارامتر جداگانه همه را می‌بیند.
        if self.request.query_params.get('include_inactive') != '1':
            teachers = teachers.filter(is_teaching_active=True)
        return teachers.order_by('first_name', 'last_name')

    def create(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, 'teachers'):
            return Response({'error': 'فقط مدیر می‌تونه استاد اضافه کنه'}, status=status.HTTP_403_FORBIDDEN)
        return super().create(request, *args, **kwargs)


class TeacherDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = TeacherSerializer

    def get_queryset(self):
        return User.objects.filter(role__in=User.TEACHER_LIKE_ROLES)

    def check_admin(self, request):
        if not can_edit_menu(request.user, 'teachers'):
            return Response({'error': 'فقط مدیر دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)
        return None

    def update(self, request, *args, **kwargs):
        denied = self.check_admin(request)
        if denied:
            return denied
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        denied = self.check_admin(request)
        if denied:
            return denied
        return super().destroy(request, *args, **kwargs)


class TeacherActivationView(APIView):
    """فعال/غیرفعال‌سازی موقت امکان انتخاب استاد در کلاسبندی ترم‌ها."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, 'teachers'):
            return Response({'error': 'فقط مدیر دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)
        value = request.data.get('is_teaching_active')
        if not isinstance(value, bool):
            return Response({'error': 'is_teaching_active باید true یا false باشد'}, status=status.HTTP_400_BAD_REQUEST)
        teacher = User.objects.filter(pk=pk, role__in=User.TEACHER_LIKE_ROLES).first()
        if teacher is None:
            return Response({'error': 'استاد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        teacher.is_teaching_active = value
        teacher.save(update_fields=['is_teaching_active'])
        return Response({'id': teacher.id, 'is_teaching_active': teacher.is_teaching_active})


class OfficeStaffListCreateView(generics.ListCreateAPIView):
    """
    لیست/ثبت کارمندان اداری و کارمندان — فقط مدیر. (تغییر نقش بین «کارشناس اداری» و «کارمند»
    از دراپ‌داون «تغییر نقش» انجام می‌شود؛ هر دو نقش همچنان در همین لیست می‌مانند.)
    دسترسی‌ها و منوهای اختصاصی این نقش هنوز مشخص نشده؛ فعلاً فقط CRUD پایه (مثل استاد).
    """
    permission_classes = [IsAuthenticated]
    serializer_class = OfficeStaffSerializer

    def get_queryset(self):
        if self.request.user.role != 'admin':
            return User.objects.none()
        return User.objects.filter(role__in=['office', 'employee'])

    def create(self, request, *args, **kwargs):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر می‌تواند کارمند اداری اضافه کند'}, status=status.HTTP_403_FORBIDDEN)
        return super().create(request, *args, **kwargs)


class OfficeStaffDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = OfficeStaffSerializer

    def get_queryset(self):
        if self.request.user.role != 'admin':
            return User.objects.none()
        return User.objects.filter(role__in=['office', 'employee'])

    def check_admin(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)
        return None

    def update(self, request, *args, **kwargs):
        denied = self.check_admin(request)
        if denied:
            return denied
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        denied = self.check_admin(request)
        if denied:
            return denied
        return super().destroy(request, *args, **kwargs)


class AppearanceSettingsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(AppearanceSettingsSerializer(AppearanceSettings.get_current()).data)

    def patch(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر می‌تواند تنظیمات ظاهر را تغییر دهد'}, status=status.HTTP_403_FORBIDDEN)
        obj = AppearanceSettings.get_current()
        serializer = AppearanceSettingsSerializer(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save(updated_by=request.user)
        return Response(AppearanceSettingsSerializer(obj).data)


class AttendanceAccessSettingsView(APIView):
    """
    GET: هر کاربر لاگین‌شده (اپ موبایل کارمند/کارشناس اداری/استاد) می‌خواند تا تصمیم بگیرد
    دکمه‌ی ثبت حضور و غیاب با QR را نشان بدهد یا نه.
    PATCH: فقط مدیر، از صفحه‌ی «تنظیمات دسترسی».
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(AttendanceAccessSettingsSerializer(AttendanceAccessSettings.get_current()).data)

    def patch(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر می‌تواند این تنظیمات را تغییر دهد'}, status=status.HTTP_403_FORBIDDEN)
        obj = AttendanceAccessSettings.get_current()
        serializer = AttendanceAccessSettingsSerializer(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save(updated_by=request.user)
        return Response(AttendanceAccessSettingsSerializer(obj).data)


class AppAccessSettingsView(APIView):
    """
    GET: هر کاربر لاگین‌شده می‌خواند — اپ موبایل هنگام باز شدن صفحه‌ی خانه چک می‌کند که آیا
    نقش خودش هنوز فعال است یا نه (برای بیرون‌انداختن کاربرانی که از قبل لاگین بودند).
    PATCH: فقط مدیر، از صفحه‌ی «تنظیمات دسترسی» — کلید خاموش/روشن کل اپ استاد/دانش‌آموز/اداری.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(AppAccessSettingsSerializer(AppAccessSettings.get_current()).data)

    def patch(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر می‌تواند این تنظیمات را تغییر دهد'}, status=status.HTTP_403_FORBIDDEN)
        obj = AppAccessSettings.get_current()
        serializer = AppAccessSettingsSerializer(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save(updated_by=request.user)
        return Response(AppAccessSettingsSerializer(obj).data)


class MobileMenuVisibilityView(APIView):
    """
    GET: هر کاربر لاگین‌شده — اپ موبایل هنگام باز شدن صفحه‌ی خانه می‌خواند تا بداند کدام
    دکمه‌ها را برای نقش خودش مخفی کند (فقط ظاهری، endpoint را نمی‌بندد).
    PATCH: فقط مدیر، از صفحه‌ی «تنظیمات دسترسی» — کل لیست hidden_keys جایگزین می‌شود.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .mobile_menus import MOBILE_MENU_GROUPS
        data = MobileMenuVisibilitySerializer(MobileMenuVisibility.get_current()).data
        data['catalog'] = MOBILE_MENU_GROUPS
        return Response(data)

    def patch(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر می‌تواند این تنظیمات را تغییر دهد'}, status=status.HTTP_403_FORBIDDEN)
        obj = MobileMenuVisibility.get_current()
        serializer = MobileMenuVisibilitySerializer(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save(updated_by=request.user)
        return Response(MobileMenuVisibilitySerializer(obj).data)


class ActivityPingView(APIView):
    """
    خواسته: مدت زمان حضور در سایت هر کاربر، در هر روز — فرانت‌اند هر یک دقیقه (فقط وقتی
    تب باز و در حال دیدن است) اینجا پینگ می‌زند و ما فقط فاصله‌ی معقول (حداکثر ۹۰ ثانیه)
    را به مجموع اضافه می‌کنیم تا اگر تب مدتی بسته/غیرفعال بوده، آن وقفه حساب نشود.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        today = timezone.localdate()
        now = timezone.now()
        obj, created = DailyActivity.objects.get_or_create(
            user=request.user, date=today, defaults={'last_ping_at': now}
        )
        if not created:
            gap = (now - obj.last_ping_at).total_seconds()
            if 0 < gap <= 90:
                obj.total_seconds += int(gap)
            obj.last_ping_at = now
            obj.save()
        return Response({'total_seconds': obj.total_seconds, 'date': str(today)})


class ActivityTodayView(APIView):
    """مدت زمان حضورِ همین کاربر در سایت، امروز (برای نمایش بالای صفحه)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        today = timezone.localdate()
        obj = DailyActivity.objects.filter(user=request.user, date=today).first()
        return Response({'total_seconds': obj.total_seconds if obj else 0, 'date': str(today)})


class PriceSettingView(APIView):
    """
    تنظیمات قیمت فعلی. هر کاربر لاگین‌شده (مثلاً اپ دانش‌آموز برای پیش‌نمایش قیمت)
    می‌تواند بخواند؛ فقط مدیر می‌تواند تغییر دهد.
    """
    permission_classes = [IsAuthenticated]

    def get_current(self):
        price_setting = PriceSetting.objects.order_by('-updated_at').first()
        if not price_setting:
            price_setting = PriceSetting.objects.create()
        return price_setting

    def get(self, request):
        from class_management.models import PaymentSettings
        from class_management.serializers import PaymentSettingsSerializer
        serializer = PriceSettingSerializer(self.get_current())
        data = dict(serializer.data)
        data['payment_settings'] = PaymentSettingsSerializer(PaymentSettings.get_solo()).data
        return Response(data)

    def patch(self, request):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر می‌تونه قیمت رو تغییر بده'}, status=status.HTTP_403_FORBIDDEN)
        price_setting = self.get_current()
        serializer = PriceSettingSerializer(price_setting, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save(updated_by=request.user)
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class StudentListView(generics.ListCreateAPIView):
    """لیست + افزودن دانش‌آموز جدید (هم آن‌هایی که از کانتر ثبت شدند هم از طریق اپ) — فقط برای مدیر"""
    permission_classes = [IsAuthenticated]
    serializer_class = StudentSerializer

    def get_queryset(self):
        if not can_view_menu(self.request.user, 'students'):
            return User.objects.none()
        return User.objects.filter(role='student').order_by('-id')

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.request.method == 'GET':
            context['recent_registered_ids'] = self._recent_registered_ids()
            context['student_class_info'] = self._student_class_info()
        return context

    @staticmethod
    def _student_class_info():
        """آخرین کلاس (جدیدترین ترم، سپس جدیدترین ثبت‌نام) هر دانش‌آموز؛ اسم‌های خاکستریِ قطعی‌نشده حساب نمی‌شوند."""
        from class_management.models import ClassSlotEnrollment
        rows = (
            ClassSlotEnrollment.objects
            .exclude(is_carryover=True, carryover_confirmed=False)
            .select_related('class_slot', 'class_slot__term')
            .order_by('class_slot__term__year', 'class_slot__term__term_number', 'created_at', 'id')
        )
        info = {}
        for enrollment in rows.iterator():  # ردیف‌های جدیدتر روی قبلی می‌نشینند
            slot = enrollment.class_slot
            info[enrollment.student_id] = {
                'level': (slot.assigned_level or '').strip(),
                'teacher': (slot.teacher_name or '').strip(),
                'day': (slot.day_type_display or '').strip() if slot.day_type else '',
                'time': (slot.time_slot or '').strip(),
                'class_number': slot.number,
                'term': slot.term.title if slot.term_id else '',
            }
        return info

    @staticmethod
    def _recent_registered_ids():
        """
        شناسه‌ی دانش‌آموزانی که در «دو ترم اخیر» ثبت‌نام دارند. دو ترم اخیر = دو ترمِ آخرِ شروع‌شده (تاریخ شروع ≤ امروز)؛
        ثبت‌نام در ترم‌های بعدتر (پیش‌ثبت‌نام) هم ثبت‌نام حساب می‌شود. اسم‌های خاکستریِ منتقل‌شده (ثبت‌نام قطعی‌نشده) حساب نمی‌شوند.
        """
        from django.utils import timezone as dj_tz
        from class_management.models import ClassSlotEnrollment, Term
        terms = list(Term.objects.order_by('year', 'term_number', 'id'))
        today = dj_tz.localdate()
        from class_management.models import get_current_term
        current = get_current_term(today)
        started = [t for t in terms if t.start_date and current and t.start_date <= current.start_date] or terms
        if not started:
            return set()
        recent_start = started[-2] if len(started) >= 2 else started[0]
        position = {t.id: i for i, t in enumerate(terms)}
        cutoff = position[recent_start.id]
        term_ids = [t.id for t in terms if position[t.id] >= cutoff]
        return set(
            ClassSlotEnrollment.objects.filter(class_slot__term_id__in=term_ids)
            .exclude(is_carryover=True, carryover_confirmed=False)
            .values_list('student_id', flat=True).distinct()
        )

    def create(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, 'students'):
            return Response({'error': 'فقط مدیر می‌تونه دانش‌آموز اضافه کنه'}, status=status.HTTP_403_FORBIDDEN)
        return super().create(request, *args, **kwargs)


def _excel_value(row, aliases):
    for alias in aliases:
        value = row.get(alias)
        if value not in (None, ''):
            return str(value).strip()
    return ''


def _normalize_excel_header(value):
    text = str(value or '').strip().lower().replace('ي', 'ی').replace('ك', 'ک').replace('_', '').replace('-', '')
    return re.sub(r'\s+', '', text)


def _parse_excel_date(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)) and 1 < value < 90000:
        # فایل‌های .xls قدیمی (xlrd) تاریخ را به‌صورت عدد سریال اکسل برمی‌گردانند، نه datetime
        try:
            base = datetime(1899, 12, 30)  # مبدأ تاریخ سریال اکسل (سیستم رایج‌تر 1900)
            return (base + timedelta(days=float(value))).date().isoformat()
        except (OverflowError, ValueError):
            pass
    raw = str(value or '').strip()
    if not raw:
        return ''
    for fmt in ('%Y-%m-%d', '%Y/%m/%d'):
        try: return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError: pass
    return raw


# لیست کامل مترادف‌های هر ستون — برای تطبیق خودکار با هر مدل جدول/چیدمانی از اکسل که کارمند
# آپلود کند (اسم دقیق ستون‌ها مهم نیست، فقط باید یکی از این عبارات را در خودش داشته باشد).
STUDENT_FIELD_ALIASES = {
    'first_name': ['نام', 'نامکوچک', 'اسم', 'firstname', 'first_name', 'fname', 'name'],
    'last_name': ['نامخانوادگی', 'نامفامیل', 'فامیل', 'فامیلی', 'lastname', 'last_name', 'surname', 'familyname'],
    'father_name': ['نامپدر', 'نامولی', 'fathername', 'father_name', 'parentname'],
    'national_code': ['کدملی', 'شمارهملی', 'کدملی۱۰رقمی', 'nationalcode', 'national_code', 'nationalid', 'idnumber'],
    'phone': ['موبایل', 'شمارهموبایل', 'شمارهتماس', 'شمارهتلفن', 'تلفنهمراه', 'تلفن', 'همراه', 'phone', 'mobile', 'cell', 'cellphone', 'phonenumber', 'mobilenumber', 'contact'],
    'phone2': ['موبایلدوم', 'تلفندوم', 'تماسدوم', 'شمارهدوم', 'phone2', 'mobile2', 'secondphone', 'altphone', 'alternatephone'],
    'birth_date': ['تاریختولد', 'تولد', 'birthdate', 'birth_date', 'dob', 'dateofbirth'],
    'gender': ['جنسیت', 'gender', 'sex'],
    'language_level': ['سطح', 'سطحزبان', 'سطحفعلی', 'languagelevel', 'language_level', 'level', 'currentlevel'],
}


STUDENT_FIELD_LABELS = {
    'first_name': 'نام',
    'last_name': 'نام خانوادگی',
    'father_name': 'نام پدر',
    'national_code': 'کد ملی',
    'phone': 'موبایل',
    'phone2': 'موبایل دوم',
    'birth_date': 'تاریخ تولد',
    'gender': 'جنسیت',
    'language_level': 'سطح زبان',
}


def _auto_map_headers(headers):
    """
    برای هر ستون خام اکسل (هر ترتیب/اسمی)، بهترین فیلد متناظر را پیدا می‌کند —
    اول تطابق دقیق روی مترادف‌ها، بعد (اگر پیدا نشد) تطابق زیررشته‌ای (شامل‌بودن).
    خروجی: dict از {field_key: column_index یا None}
    """
    positions = {}
    used_columns = set()
    for key, aliases in STUDENT_FIELD_ALIASES.items():
        found = None
        for idx, header in enumerate(headers):
            if idx in used_columns:
                continue
            if header in aliases:
                found = idx
                break
        if found is None:
            for idx, header in enumerate(headers):
                if idx in used_columns or not header:
                    continue
                if any(alias in header or header in alias for alias in aliases):
                    found = idx
                    break
        if found is not None:
            used_columns.add(found)
        positions[key] = found
    return positions


def _find_header_row(rows, max_scan=5):
    """
    ردیف عنوان‌ها همیشه ردیف اول نیست (گاهی یک ردیف عنوان کلی یا خالی قبلش هست) — بین
    ۵ ردیف اول، ردیفی که بیشترین تطابق با مترادف‌های شناخته‌شده دارد را به‌عنوان هدر انتخاب می‌کند.
    """
    best_row_index, best_score = 0, -1
    for i, raw_row in enumerate(rows[:max_scan]):
        headers = [_normalize_excel_header(x) for x in raw_row]
        mapping = _auto_map_headers(headers)
        score = sum(1 for v in mapping.values() if v is not None)
        if score > best_score:
            best_score, best_row_index = score, i
    return best_row_index


def _load_excel_rows(uploaded_file):
    """
    فایل آپلودشده را چه .xlsx (فرمت جدید، zip-based) چه .xls (فرمت قدیمی ۹۷-۲۰۰۳) باشد،
    به یک لیست ساده از سطرها (هر سطر = tuple مقادیر) تبدیل می‌کند. تشخیص فرمت از روی
    محتوای واقعیِ فایل انجام می‌شود (نه فقط پسوند اسم فایل) چون کاربر ممکن است پسوند را
    اشتباه گذاشته باشد.
    """
    name = (getattr(uploaded_file, 'name', '') or '').lower()
    uploaded_file.seek(0)
    header_bytes = uploaded_file.read(8)
    uploaded_file.seek(0)
    is_legacy_xls = header_bytes[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'  # امضای فایل OLE (فرمت قدیمی xls)
    is_zip_xlsx = header_bytes[:2] == b'PK'  # امضای zip (فرمت جدید xlsx)

    if is_legacy_xls or (name.endswith('.xls') and not is_zip_xlsx):
        if xlrd is None:
            raise RuntimeError('این فایل با فرمت قدیمی Excel (.xls) است و کتابخانه‌ی xlrd روی سرور نصب نیست؛ pip install xlrd را اجرا کنید یا فایل را با فرمت xlsx ذخیره کنید')
        book = xlrd.open_workbook(file_contents=uploaded_file.read())
        sheet = book.sheet_by_index(0)
        return [tuple(sheet.row_values(r)) for r in range(sheet.nrows)]

    if openpyxl is None:
        raise RuntimeError('کتابخانه خواندن Excel روی سرور نصب نیست؛ openpyxl را نصب کنید')
    try:
        workbook = openpyxl.load_workbook(uploaded_file, read_only=True, data_only=True)
    except Exception:
        raise RuntimeError('این فایل به‌عنوان Excel معتبر (xlsx یا xls) خوانده نشد. لطفاً مطمئن شوید فایل خراب نیست و با فرمت Excel واقعی (نه مثلاً CSV با پسوند تغییریافته) ذخیره شده است.')
    sheet = workbook.active
    return list(sheet.iter_rows(values_only=True))


def _normalize_excel_column_range(value):
    """پذیرش هم ستون قدیمی تکی و هم بازه‌ی {start, end} با اندیس صفرمبنا."""
    if value in (None, '', 'null'):
        return None
    if isinstance(value, dict):
        start, end = value.get('start'), value.get('end')
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        start, end = value
    else:
        start = end = value
    if start in (None, '', 'null') and end in (None, '', 'null'):
        return None
    if start in (None, '', 'null') or end in (None, '', 'null'):
        raise ValueError('برای هر بازهٔ ستون، ستون شروع و پایان را هر دو انتخاب کنید.')
    try:
        start, end = int(start), int(end)
    except (TypeError, ValueError):
        raise ValueError('شمارهٔ ستون معتبر نیست.')
    if start < 0 or end < start or end > 701:
        raise ValueError('بازهٔ ستون باید از A تا ZZ و ستون پایان نباید قبل از شروع باشد.')
    return start, end


def _normalize_excluded_row_ranges(ranges):
    """پاک‌سازی چند بازه‌ی سطر فیزیکی که نباید وارد شوند."""
    if ranges in (None, '', 'null'):
        return []
    if isinstance(ranges, str):
        try:
            ranges = json.loads(ranges)
        except (TypeError, ValueError):
            raise ValueError('فهرست بازه‌های سطرهای حذف‌شونده معتبر نیست.')
    if not isinstance(ranges, (list, tuple)):
        raise ValueError('بازه‌های سطرهای حذف‌شونده باید به‌صورت فهرست ارسال شوند.')
    normalized = []
    for row_range in ranges:
        if isinstance(row_range, dict):
            start, end = row_range.get('start'), row_range.get('end')
        elif isinstance(row_range, (list, tuple)) and len(row_range) == 2:
            start, end = row_range
        else:
            raise ValueError('ساختار یکی از بازه‌های سطرهای حذف‌شونده معتبر نیست.')
        if start in (None, '', 'null') and end in (None, '', 'null'):
            continue
        if start in (None, '', 'null') or end in (None, '', 'null'):
            raise ValueError('برای هر بازهٔ حذف، سطر شروع و پایان را هر دو وارد کنید.')
        try:
            start, end = int(start), int(end)
        except (TypeError, ValueError):
            raise ValueError('شمارهٔ سطرهای حذف‌شونده معتبر نیست.')
        if start < 1 or end < start:
            raise ValueError('بازهٔ حذف سطر نامعتبر است؛ پایان باید برابر یا بعد از شروع باشد.')
        normalized.append((start, end))
    return sorted(normalized)


def _cell_text(value):
    """مقدار خانهٔ اکسل را به متن تبدیل می‌کند؛ عدد صحیح اعشاری (مثل 1234567890.0 در xls) بدون «.0» برمی‌گردد."""
    if value is None:
        return ''
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _read_student_excel(uploaded_file, manual_mapping=None, start_row=None, end_row=None, excluded_row_ranges=None):
    """
    manual_mapping (اختیاری): dict از {field_key: (start_column, end_column)} که از پنل می‌آید.
    بازهٔ ستون هر فیلد از A تا ZZ است؛ بازهٔ چندستونی برای فیلدهای متنی با فاصله ترکیب می‌شود.
    """
    rows = _load_excel_rows(uploaded_file)
    excluded_row_ranges = _normalize_excluded_row_ranges(excluded_row_ranges)
    if not rows:
        return {
            'rows': [], 'headers': [], 'positions': {}, 'header_row_index': 0,
            'first_data_row': 1, 'last_data_row': 1, 'selected_range': {'start': 1, 'end': 1},
            'excluded_row_ranges': excluded_row_ranges, 'excluded_row_count': 0,
        }
    header_row_index = _find_header_row(rows)
    raw_headers = list(rows[header_row_index])
    headers = [_normalize_excel_header(x) for x in raw_headers]
    positions = _auto_map_headers(headers)
    if manual_mapping is not None:
        for key, idx in manual_mapping.items():
            if key in positions:
                positions[key] = _normalize_excel_column_range(idx)
    positions = {key: _normalize_excel_column_range(value) for key, value in positions.items()}
    first_data_row = header_row_index + 2
    nonempty_rows = [index + 1 for index, values in enumerate(rows) if values is not None and any(value not in (None, '') for value in values)]
    last_data_row = max(nonempty_rows, default=header_row_index + 1)
    if last_data_row < first_data_row:
        return {
            'rows': [], 'headers': [str(h or '').strip() for h in raw_headers],
            'positions': positions, 'header_row_index': header_row_index,
            'first_data_row': first_data_row, 'last_data_row': first_data_row,
            'selected_range': {'start': first_data_row, 'end': first_data_row},
            'excluded_row_ranges': excluded_row_ranges, 'excluded_row_count': 0,
        }
    requested_start = int(start_row) if start_row not in (None, '') else first_data_row
    requested_end = int(end_row) if end_row not in (None, '') else last_data_row
    if requested_start < 1 or requested_end < requested_start:
        raise ValueError('بازهٔ سطرهای انتخاب‌شده معتبر نیست؛ سطر پایان باید از سطر شروع کوچک‌تر نباشد.')
    selected_start = max(requested_start, first_data_row)
    selected_end = min(requested_end, last_data_row)
    if selected_start > last_data_row:
        raise ValueError(f'فایل تا سطر {last_data_row} داده دارد؛ سطر شروع انتخابی بیرون از محدودهٔ فایل است.')
    if selected_end < selected_start:
        raise ValueError('بازهٔ انتخاب‌شده پس از سطر عنوان فایل، داده‌ای برای ورود ندارد.')
    output = []
    excluded_row_count = 0
    for row_number in range(selected_start, selected_end + 1):
        values = rows[row_number - 1]
        if values is None or all(v in (None, '') for v in values):
            continue  # ردیف کاملاً خالی را نادیده می‌گیرد (مثلاً انتهای فایل)
        if any(start <= row_number <= end for start, end in excluded_row_ranges):
            excluded_row_count += 1
            continue
        raw = {}
        for key, column_range in positions.items():
            if column_range is None:
                raw[key] = ''
                continue
            start_column, end_column = column_range
            selected_values = [
                values[index] for index in range(start_column, min(end_column + 1, len(values)))
                if values[index] not in (None, '') and _cell_text(values[index])
            ]
            if key == 'birth_date':
                raw[key] = selected_values[0] if selected_values else ''
            else:
                raw[key] = ' '.join(_cell_text(value) for value in selected_values)
        item = {key: (_parse_excel_date(value) if key == 'birth_date' else _cell_text(value)) for key, value in raw.items()}
        item['_row_number'] = row_number
        output.append(item)
    return {
        'rows': output,
        'headers': [str(h or '').strip() for h in raw_headers],
        'positions': positions,
        'header_row_index': header_row_index,
        'first_data_row': first_data_row,
        'last_data_row': last_data_row,
        'selected_range': {'start': selected_start, 'end': selected_end},
        'excluded_row_ranges': excluded_row_ranges,
        'excluded_row_count': excluded_row_count,
    }


def _student_import_preview(items):
    digit_translation = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
    gender_map = {'مؤنث': 'female', 'مونث': 'female', 'مذکر': 'male', 'خانم': 'female', 'زن': 'female', 'دختر': 'female', 'female': 'female', 'آقا': 'male', 'مرد': 'male', 'پسر': 'male', 'male': 'male'}
    result = []
    for item in items:
        item = dict(item)
        errors = []
        # اگر کد ملی از چند ستون (مثلاً U تا V) ترکیب شده، هر عدد جدا بررسی می‌شود تا به هم نچسبند
        national_groups = re.findall(r'\d+', str(item.get('national_code') or '').translate(digit_translation))
        national = next((g for g in national_groups if len(g) == 10), None) or next((g for g in national_groups if 8 <= len(g) <= 9), None) or (national_groups[0] if national_groups else '')
        if 8 <= len(national) <= 9:
            national = national.zfill(10)  # صفر ابتدای کد ملی هنگام ذخیره عددی در اکسل از بین می‌رود
        # اگر چند ستون موبایل ترکیب شده باشد (مثلاً S:T)، هر عدد جدا بررسی می‌شود؛ نه اینکه به هم بچسبند
        phone_groups = re.findall(r'\d+', str(item.get('phone') or '').translate(digit_translation))
        phone_groups = [('0' + g) if (len(g) == 10 and g.startswith('9')) else g for g in phone_groups]
        mobile_like = [g for g in phone_groups if re.fullmatch(r'09\d{9}', g)]
        ordered = mobile_like + [g for g in phone_groups if g not in mobile_like]
        phone = ordered[0] if ordered else ''
        phone2_existing = re.sub(r'\D', '', str(item.get('phone2') or '').translate(digit_translation))
        phone2 = phone2_existing or (ordered[1] if len(ordered) > 1 else '')
        item['national_code'] = national
        item['phone'] = phone
        item['phone2'] = phone2
        item['gender'] = gender_map.get(str(item.get('gender') or '').strip().lower(), str(item.get('gender') or '').strip())
        if not item.get('first_name') or not item.get('last_name'): errors.append('نام و نام خانوادگی الزامی است')
        if not national and not phone: errors.append('کد ملی یا شماره موبایل الزامی است')
        if national and len(national) != 10: errors.append('کد ملی باید ۱۰ رقم باشد')
        if phone and len(phone) not in (10, 11): errors.append('شماره موبایل معتبر نیست')
        if item['gender'] and item['gender'] not in ('female', 'male'): errors.append('جنسیت باید خانم/آقا یا female/male باشد')
        if national:
            duplicate = User.objects.filter(role='student', national_code=national).first()
        else:
            duplicate = User.objects.filter(role='student', first_name=item.get('first_name'), last_name=item.get('last_name'), phone=phone).first()
        item['existing_student_id'] = duplicate.id if duplicate else None
        item['status'] = 'duplicate' if duplicate else ('error' if errors else 'new')
        item['errors'] = errors
        result.append(item)
    return result


class StudentExcelImportView(APIView):
    permission_classes = [IsAuthenticated]

    def _allowed(self, request):
        return request.user.role in ('admin', 'office')

    def post(self, request):
        if not self._allowed(request):
            return Response({'error': 'فقط مدیر یا کارمند اداری می‌تواند ورود Excel را انجام دهد'}, status=status.HTTP_403_FORBIDDEN)
        mode = request.data.get('mode', 'preview')
        try:
            if mode == 'preview':
                uploaded = request.FILES.get('file')
                if not uploaded:
                    return Response({'error': 'فایل Excel را انتخاب کنید'}, status=400)
                manual_mapping = None
                raw_mapping = request.data.get('mapping')
                if raw_mapping not in (None, ''):
                    parsed_mapping = json.loads(raw_mapping) if isinstance(raw_mapping, str) else raw_mapping
                    if not isinstance(parsed_mapping, dict):
                        return Response({'error': 'تطبیق ستون‌های فایل معتبر نیست'}, status=400)
                    manual_mapping = {key: _normalize_excel_column_range(value) for key, value in parsed_mapping.items()}
                excluded_row_ranges = _normalize_excluded_row_ranges(request.data.get('excluded_row_ranges'))
                raw_start_row = request.data.get('start_row')
                raw_end_row = request.data.get('end_row')
                try:
                    start_row = int(raw_start_row) if raw_start_row not in (None, '') else None
                    end_row = int(raw_end_row) if raw_end_row not in (None, '') else None
                except (TypeError, ValueError):
                    return Response({'error': 'شمارهٔ سطر شروع و پایان معتبر نیست'}, status=400)
                parsed_file = _read_student_excel(uploaded, manual_mapping, start_row, end_row, excluded_row_ranges)
                if manual_mapping is not None and manual_mapping.get('first_name') is not None and manual_mapping.get('last_name', 'not-mapped') is None:
                    for item in parsed_file['rows']:
                        name_parts = ' '.join(str(item.get('first_name') or '').split()).split()
                        item['first_name'] = name_parts[0] if name_parts else ''
                        item['last_name'] = ' '.join(name_parts[1:])
                items = _student_import_preview(parsed_file['rows'])
                column_ranges = {
                    key: ({'start': value[0], 'end': value[1]} if value is not None else None)
                    for key, value in parsed_file['positions'].items()
                }
                return Response({
                    'rows': items,
                    'total': len(items),
                    'new_count': sum(x['status'] == 'new' for x in items),
                    'duplicate_count': sum(x['status'] == 'duplicate' for x in items),
                    'error_count': sum(x['status'] == 'error' for x in items),
                    'headers': parsed_file['headers'],
                    'positions': column_ranges,
                    'header_row_index': parsed_file['header_row_index'],
                    'first_data_row': parsed_file['first_data_row'],
                    'last_data_row': parsed_file['last_data_row'],
                    'selected_range': parsed_file['selected_range'],
                    'excluded_row_ranges': [
                        {'start': start, 'end': end} for start, end in parsed_file['excluded_row_ranges']
                    ],
                    'excluded_row_count': parsed_file['excluded_row_count'],
                    'field_labels': STUDENT_FIELD_LABELS,
                })
            if mode != 'commit': return Response({'error': 'حالت واردکردن معتبر نیست'}, status=400)
            rows = request.data.get('rows') or []
            if isinstance(rows, str):
                rows = json.loads(rows)
            committed = []; skipped = []; errors = []
            with transaction.atomic():
                for item in rows:
                    item = dict(item); status_value = item.get('status')
                    if status_value != 'new': skipped.append({'row_number': item.get('_row_number'), 'reason': 'تکراری یا دارای خطا'}); continue
                    national = str(item.get('national_code') or '').strip() or None
                    if national and User.objects.filter(national_code=national).exists(): skipped.append({'row_number': item.get('_row_number'), 'reason': 'کد ملی قبلاً ثبت شده'}); continue
                    username_base = national or str(item.get('phone') or '').strip() or f"student_{item.get('_row_number')}"
                    username = username_base; suffix = 1
                    while User.objects.filter(username=username).exists(): username = f'{username_base}_{suffix}'; suffix += 1
                    try:
                        user = User(username=username, first_name=item.get('first_name', '').strip(), last_name=item.get('last_name', '').strip(), father_name=item.get('father_name', '').strip(), national_code=national, phone=item.get('phone', '').strip(), phone2=item.get('phone2', '').strip(), birth_date=item.get('birth_date') or None, gender=item.get('gender', ''), language_level=item.get('language_level', '').strip(), role=User.Role.STUDENT, needs_editing=False)
                        user.set_unusable_password(); user.save()
                        committed.append({'row_number': item.get('_row_number'), 'student_id': user.id, 'name': user.get_full_name()})
                    except Exception as exc:
                        errors.append({'row_number': item.get('_row_number'), 'reason': str(exc)})
            return Response({'message': f'{len(committed)} دانش‌آموز با موفقیت اضافه شد', 'committed': committed, 'skipped': skipped, 'errors': errors})
        except Exception as exc:
            return Response({'error': str(exc)}, status=400)


class StudentDetailView(generics.RetrieveUpdateDestroyAPIView):
    """ویرایش/حذف مشخصات یک دانش‌آموز (نام، نام‌خانوادگی، موبایل، کد ملی، سطح) — فقط برای مدیر"""
    permission_classes = [IsAuthenticated]
    serializer_class = StudentSerializer

    def get_queryset(self):
        return User.objects.filter(role='student')

    def update(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, 'students'):
            return Response({'error': 'فقط مدیر می‌تونه ویرایش کنه'}, status=status.HTTP_403_FORBIDDEN)
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, 'students'):
            return Response({'error': 'فقط مدیر می‌تونه حذف کنه'}, status=status.HTTP_403_FORBIDDEN)
        # هشدار پیش از حذف: دانش‌آموزِ دارای ثبت‌نام فعال/خصوصی/بدهکار/ثبت‌نام‌نشده/تعیین سطح؛ با تأیید (?confirm_disciplinary=1) حذف می‌شود
        from class_management.disciplinary import student_delete_blockers
        confirmed = str(request.query_params.get('confirm_disciplinary', '')).lower() in ('1', 'true', 'yes')
        if not confirmed:
            student = self.get_object()
            reasons = student_delete_blockers(student)
            if reasons:
                name = f'{student.first_name} {student.last_name}'.strip() or student.username
                return Response({
                    'code': 'disciplinary_warning',
                    'error': f'«{name}» به این دلایل نباید حذف شود:\n- ' + '\n- '.join(reasons) + '\nبا حذف، ثبت‌نام‌های ترم‌های تمام‌شده و نتایج تعیین سطح این فرد پاک می‌شوند؛ ثبت‌نام ترم جاری، بدهکاران، ثبت‌نام‌نشده‌ها و کلاس‌های خصوصی/جبرانی حفظ می‌شود.',
                    'confirm_prompt': 'با وجود این هشدار، دانش‌آموز حذف شود؟',
                    'reasons': reasons,
                }, status=status.HTTP_409_CONFLICT)
        return super().destroy(request, *args, **kwargs)


def _withdrawal_history(student_id):
    from class_management.models import ClassSlotEnrollment, EnrollmentRefund, TermWithdrawal
    from leads.no_answer import jalali
    heads = {'refund': 'فرد هزینهٔ ترم را استرداد کرده است', 'wallet': 'فرد ریزشی است؛ هزینهٔ ترم به کیف پول منتقل شده است'}
    result, seen = [], set()

    def add(term, reason, at, detail):
        seen.add(term.pk)
        result.append({'term_number': term.term_number, 'term_title': term.title, 'date': jalali(at),
                       'label': heads.get(reason, 'فرد از ترم انصراف داده است'), 'detail': detail})

    for w in TermWithdrawal.objects.filter(student_id=student_id).select_related('term'):
        add(w.term, w.reason, w.created_at, w.reason_text)
    # استردادهای قدیمی‌تر هم دیده شوند (مگر اینکه در همان ترم دوباره ثبت‌نام شده باشد)
    for r in EnrollmentRefund.objects.filter(student_id=student_id, class_slot__isnull=False).select_related(
            'class_slot__term').order_by('-created_at'):
        term = r.class_slot.term
        if term.pk not in seen and not ClassSlotEnrollment.objects.filter(student_id=student_id, class_slot__term=term).exists():
            add(term, 'refund', r.created_at, f'{r.amount:,} تومان')
    return result


class StudentStatusCheckView(APIView):
    """
    GET ?q= : «وضعیت دانش‌آموز» — با نام، نام‌خانوادگی، کد ملی یا شماره همراه جستجو می‌کند و برای هر فرد
    «تأیید» (سبز) یا «رد» (قرمز) همراه دلیل برمی‌گرداند: بدهکار از قبل، جزو ثبت‌نام‌نشده‌ها، دو تعهدنامهٔ انضباطی یا بیشتر.
    فقط جستجو می‌کند و چیزی را تغییر نمی‌دهد.
    """
    permission_classes = [IsAuthenticated]
    MAX_RESULTS = 20

    @staticmethod
    def _variants(token):
        fa = token.replace('ي', 'ی').replace('ك', 'ک')
        return {token, fa, fa.replace('ی', 'ي').replace('ک', 'ك')}

    def get(self, request):
        if request.user.role not in {'admin', 'office', 'employee', 'evaluator'}:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from django.db.models import Q
        from class_management.disciplinary import load_reason_data, person_reasons, pseudo_person
        from leads.models import Debtor, UnregisteredStudent
        raw = ' '.join(str(request.query_params.get('q', '')).translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')).split())
        if len(raw) < 2:
            return Response({'query': raw, 'results': []})
        compact = raw.replace(' ', '')
        is_number = compact.isdigit()

        def text_q(prefix_first, prefix_last):
            cond = Q()
            for token in raw.split(' '):
                token_q = Q()
                for variant in self._variants(token):
                    token_q |= Q(**{f'{prefix_first}__icontains': variant}) | Q(**{f'{prefix_last}__icontains': variant})
                cond &= token_q
            return cond

        people = {}

        def key_of(first, last, code, phone):
            code = _form_archive_digits(code)
            if code:
                return 'c' + code
            name = _form_archive_label(f'{first} {last}')
            phone = _form_archive_phone(phone)
            return f'n{name}|{phone}'

        def same_identity(person, item):
            if _form_archive_label(f'{person.first_name} {person.last_name}') != _form_archive_label(f'{item.first_name} {item.last_name}'):
                return False
            person_code = _form_archive_digits(getattr(person, 'national_code', ''))
            item_code = _form_archive_digits(item.national_code)
            if person_code and item_code:
                return person_code == item_code
            person_phones = {_form_archive_phone(getattr(person, field, '')) for field in ('phone', 'phone2')}
            person_phones.discard('')
            item_phone = _form_archive_phone(item.phone)
            if person_phones and item_phone:
                return item_phone in person_phones
            return not person_code and not item_code and not person_phones and not item_phone

        def attach_unregistered_record(entry, item):
            if item.status != UnregisteredStudent.Status.TRACKING:
                return
            records = entry.setdefault('unregistered_records', [])
            if not any(record.id == item.id for record in records):
                records.append(item)
            entry['sources'].add('unregistered')

        def add(person, source):
            key = key_of(person.first_name, person.last_name, person.national_code, person.phone)
            entry = people.get(key)
            if entry is None:
                people[key] = {'person': person, 'sources': {source}, 'unregistered_records': []}
            else:
                entry['sources'].add(source)
                if getattr(person, 'id', None) and not getattr(entry['person'], 'id', None):
                    entry['person'] = person

        if is_number:
            students = User.objects.filter(role='student').filter(Q(national_code__contains=compact) | Q(phone__contains=compact) | Q(phone2__contains=compact))
            debtors = Debtor.objects.filter(phone__contains=compact)
            unregistered = UnregisteredStudent.objects.filter(Q(national_code__contains=compact) | Q(phone__contains=compact)).select_related('term')
        else:
            students = User.objects.filter(role='student').filter(text_q('first_name', 'last_name'))
            debtors = Debtor.objects.filter(text_q('first_name', 'last_name'))
            unregistered = UnregisteredStudent.objects.filter(text_q('first_name', 'last_name')).select_related('term')
        student_names = set()
        for student in students.order_by('last_name', 'first_name')[:self.MAX_RESULTS]:
            add(student, 'student')
            student_names.add(_form_archive_label(f'{student.first_name} {student.last_name}'))
        # ردیف‌های بدهکار/ثبت‌نام‌نشده‌ای که همان دانش‌آموزِ پیداشده‌اند دوباره جدا نشان داده نمی‌شوند (دلیلشان در همان فرد می‌آید)
        for debtor in debtors[:self.MAX_RESULTS]:
            if _form_archive_label(f'{debtor.first_name} {debtor.last_name}') in student_names:
                continue
            add(pseudo_person(debtor.first_name, debtor.last_name, '', debtor.phone, getattr(debtor, 'student_id', None)), 'debtor')
        for item in unregistered[:self.MAX_RESULTS]:
            item_key = key_of(item.first_name, item.last_name, item.national_code, item.phone)
            matching_entry = people.get(item_key)
            if matching_entry is None:
                matching_entry = next((entry for entry in people.values() if same_identity(entry['person'], item)), None)
            if matching_entry is not None:
                attach_unregistered_record(matching_entry, item)
                continue
            if _form_archive_label(f'{item.first_name} {item.last_name}') in student_names:
                continue
            add(pseudo_person(item.first_name, item.last_name, item.national_code, item.phone), 'unregistered')
            attach_unregistered_record(people[item_key], item)

        # وضعیت ترم جاری با تقویم تعیین می‌شود؛ ترم بعد نیز تا پیش از شروع تقویمی‌اش
        # همیشه نمایش داده می‌شود، حتی اگر پیش‌ثبت‌نام هنوز آغاز نشده یا فرد ثبت‌نام نکرده باشد.
        from class_management.models import ClassSlotEnrollment, Term
        today = timezone.localdate()
        term = Term.objects.filter(start_date__isnull=False, start_date__lte=today).order_by('-start_date', '-id').first()
        previous_term = None
        if term:
            chronological_terms = list(Term.objects.order_by('start_date', 'id'))
            chronological_ids = [item.id for item in chronological_terms]
            if term.id in chronological_ids and chronological_ids.index(term.id) > 0:
                previous_term = chronological_terms[chronological_ids.index(term.id) - 1]
        next_term = None
        if term:
            next_term = Term.objects.filter(start_date__gt=term.start_date).order_by('start_date', 'id').first()
        classes_by_student = {}
        enrollment_state_by_student = {}
        next_classes_by_student = {}
        student_ids = [getattr(e['person'], 'id', None) for e in people.values() if getattr(e['person'], 'role', None) == 'student']
        previous_missed_exam_by_student = {}
        missed_exam_history_by_student = {}
        missed_exam_top15_by_student = {}
        if student_ids:
            from django.db.models import Q as _Q
            from class_management.models import MissedExamFollowup
            # سوابق همهٔ ترم‌ها، با تطبیق شناسه و کد ملی برای ردیف‌های دستیِ بدون اتصال مستقیم.
            code_to_student = {}
            for entry_item in people.values():
                person_item = entry_item['person']
                code = str(getattr(person_item, 'national_code', '') or '').strip()
                if getattr(person_item, 'role', None) == 'student' and code:
                    code_to_student[code] = person_item.id
            history_by_key = {}
            missed_rows = MissedExamFollowup.objects.filter(
                _Q(student_id__in=student_ids) | _Q(national_code__in=list(code_to_student))
            ).select_related('term').order_by('term__start_date', 'term_id', 'id')
            for missed_row in missed_rows:
                owner_id = missed_row.student_id if missed_row.student_id in student_ids else code_to_student.get(str(missed_row.national_code or '').strip())
                if not owner_id:
                    continue
                key = (owner_id, missed_row.term_id)
                grouped = history_by_key.setdefault(key, {'term_id': missed_row.term_id, 'term_title': missed_row.term.title if missed_row.term_id else '', 'exam_types': []})
                exams = missed_row.exam_types or ([missed_row.exam_type] if missed_row.exam_type else [])
                grouped['exam_types'].extend(exams)
            exam_labels = dict(MissedExamFollowup.EXAM_TYPES)
            for (owner_id, term_id), grouped in history_by_key.items():
                exams = list(dict.fromkeys(grouped['exam_types']))
                if not exams:
                    continue
                labels = [exam_labels.get(exam, exam) for exam in exams]
                history_item = {**grouped, 'exam_types': exams, 'exam_labels': labels, 'exam_label': '، '.join(labels)}
                missed_exam_history_by_student.setdefault(owner_id, []).append(history_item)
                if previous_term and term_id == previous_term.id:
                    previous_missed_exam_by_student[owner_id] = history_item
            # رتبه‌بندی سراسری تعداد آزمون‌های ثبت‌شده به‌عنوان انجام‌نشده؛ فقط ۱۵ رتبهٔ اول به وضعیت دانش‌آموز افزوده می‌شوند.
            from django.core.cache import cache
            missed_exam_top15_by_student = cache.get('student-status:missed-top15')
            if missed_exam_top15_by_student is None:
                student_id_by_code = {
                    str(code or '').strip(): sid
                    for sid, code in User.objects.filter(role='student').values_list('id', 'national_code')
                    if str(code or '').strip()
                }
                totals = {}
                for missed_row in MissedExamFollowup.objects.values('student_id', 'national_code', 'exam_types', 'exam_type', 'term_id').iterator():
                    owner_id = missed_row['student_id'] or student_id_by_code.get(str(missed_row['national_code'] or '').strip())
                    if not owner_id:
                        continue
                    exams = missed_row['exam_types'] or ([missed_row['exam_type']] if missed_row['exam_type'] else [])
                    aggregate = totals.setdefault(owner_id, {'missed_exams': set(), 'terms': set()})
                    term_id = missed_row['term_id']
                    aggregate['missed_exams'].update((term_id, exam) for exam in exams)
                    if not exams:
                        aggregate['missed_exams'].add((term_id, '__unknown__'))
                    aggregate['terms'].add(term_id)
                top_students = sorted(totals.items(), key=lambda item: (-len(item[1]['missed_exams']), -len(item[1]['terms']), item[0]))[:15]
                missed_exam_top15_by_student = {
                    student_id: {'rank': rank, 'missed_exam_count': len(values['missed_exams']), 'term_count': len(values['terms'])}
                    for rank, (student_id, values) in enumerate(top_students, start=1)
                }
                cache.set('student-status:missed-top15', missed_exam_top15_by_student, 120)
        ever_enrolled_student_ids = set(ClassSlotEnrollment.objects.filter(student_id__in=student_ids).values_list('student_id', flat=True).distinct()) if student_ids else set()
        if term and student_ids:
            enrollments = ClassSlotEnrollment.objects.filter(
                class_slot__term=term, student_id__in=student_ids,
            ).select_related('class_slot').order_by('class_slot__number')
            for enrollment in enrollments:
                slot = enrollment.class_slot
                classes_by_student.setdefault(enrollment.student_id, []).append({
                    'class_number': slot.number, 'level': slot.assigned_level or '', 'day': slot.day_type_display,
                    'time': slot.time_slot or '', 'teacher': slot.teacher_name or '',
                })
                # انتقالِ خودکار از ترم قبل تا وقتی قطعی نشود، ثبت‌نام‌شده محسوب نمی‌شود.
                pending_carryover = bool(
                    enrollment.is_carryover and enrollment.payment_verified and not enrollment.carryover_confirmed
                )
                previous_state = enrollment_state_by_student.get(enrollment.student_id)
                if previous_state == 'registered' or not pending_carryover:
                    enrollment_state_by_student[enrollment.student_id] = 'registered'
                else:
                    enrollment_state_by_student[enrollment.student_id] = 'pending_carryover'
        if next_term and student_ids:
            next_enrollments = ClassSlotEnrollment.objects.filter(
                class_slot__term=next_term, student_id__in=student_ids,
            ).filter(Q(is_carryover=False) | Q(carryover_confirmed=True)).select_related('class_slot').order_by('class_slot__number')
            for enrollment in next_enrollments:
                slot = enrollment.class_slot
                next_classes_by_student.setdefault(enrollment.student_id, []).append({
                    'class_number': slot.number, 'level': slot.assigned_level or '', 'day': slot.day_type_display,
                    'time': slot.time_slot or '', 'teacher': slot.teacher_name or '',
                })
        # کلاس‌های خصوصی/جبرانی در جریان و ورکشاپ/خصوصی‌گروهی فعال؛ اتصال با شناسهٔ دانش‌آموز است تا همنام‌ها اشتباه نشوند.
        ongoing_classes_by_student = {}
        if student_ids:
            from .models import ClassRequest
            active_requests = ClassRequest.objects.filter(
                student_id__in=student_ids,
                class_type__in=[ClassRequest.ClassType.PRIVATE, ClassRequest.ClassType.MAKEUP],
                status__in=[ClassRequest.Status.PENDING, ClassRequest.Status.REFERRED, ClassRequest.Status.CONFIRMED],
                is_completed=False,
            ).select_related('teacher').order_by('class_type', 'class_date', 'id')
            type_labels = {ClassRequest.ClassType.PRIVATE: 'کلاس خصوصی', ClassRequest.ClassType.MAKEUP: 'کلاس جبرانی'}
            for class_request in active_requests:
                ongoing_classes_by_student.setdefault(class_request.student_id, []).append({
                    'kind': class_request.class_type,
                    'label': type_labels.get(class_request.class_type, 'کلاس'),
                    'level': class_request.language_level or '',
                    'class_date': class_request.class_date_jalali or '',
                    'session_duration': class_request.get_session_duration_display(),
                    'session_count': class_request.session_count,
                    'status': class_request.get_status_display(),
                    'payment_status': class_request.get_payment_status_display(),
                    'teacher': f'{class_request.teacher.first_name} {class_request.teacher.last_name}'.strip() if class_request.teacher_id else '',
                })
            from group_classes.models import GroupSessionParticipant
            active_participants = GroupSessionParticipant.objects.filter(
                student_id__in=student_ids,
                group_session__session_type__in=['workshop', 'private_group'],
                group_session__status__in=['open', 'assigning', 'confirmed'],
                group_session__is_completed=False,
            ).select_related('group_session__teacher').order_by('group_session__class_date', 'id')
            for participant in active_participants:
                session = participant.group_session
                ongoing_classes_by_student.setdefault(participant.student_id, []).append({
                    'kind': session.session_type,
                    'label': 'ورکشاپ' if session.session_type == 'workshop' else 'کلاس خصوصی گروهی',
                    'title': session.title or '',
                    'level': session.language_level or '',
                    'class_date': session.class_date_jalali or '',
                    'session_duration': session.get_session_duration_display(),
                    'session_count': session.session_count,
                    'status': session.get_status_display(),
                    'payment_status': participant.get_payment_status_display(),
                    'price': session.get_price_per_person(),
                    'teacher': f'{session.teacher.first_name} {session.teacher.last_name}'.strip() if session.teacher_id else '',
                })
        # تعیین سطحِ الزامی (عدم توالی ترم) که هنوز انجام نشده: یا وقتش نرسیده یا گذشته یا وقت نگرفته
        from level_tests.models import LevelTest
        pending_mandatory = list(LevelTest.objects.filter(sequence_warning=True, status=LevelTest.Status.PENDING).order_by('-id')[:500])

        def mandatory_level_test_for(person):
            person_name = _form_archive_label(f'{person.first_name} {person.last_name}')
            person_code = _form_archive_digits(getattr(person, 'national_code', ''))
            person_phone = _form_archive_phone(getattr(person, 'phone', ''))
            person_id = getattr(person, 'id', None) if getattr(person, 'role', None) == 'student' else None
            for test in pending_mandatory:
                test_code = _form_archive_digits(test.national_code)
                test_phone = _form_archive_phone(test.phone)
                if (person_id and test.student_id == person_id) or (person_code and test_code and person_code == test_code) \
                        or (person_phone and test_phone and person_phone == test_phone and _form_archive_label(f'{test.first_name} {test.last_name}') == person_name):
                    return test
            return None

        def level_test_warning(person):
            test = mandatory_level_test_for(person)
            if not test:
                return None
            now = timezone.now()
            if not test.test_date:
                state, text = 'no_time', 'تعیین سطح الزامی دارد و هنوز وقتی برایش ثبت نشده است'
            elif test.test_date > now:
                state, text = 'upcoming', f'تعیین سطح الزامی دارد — وقت: {test.test_date_jalali} (هنوز نرسیده است)'
            else:
                state, text = 'missed', f'تعیین سطح الزامی دارد — وقت مقرر ({test.test_date_jalali}) گذشته و مراجعه نکرده است'
            return {'state': state, 'text': text, 'test_id': test.id}

        # ---- توالی سطوح: سطحِ ترمِ اخیر باید «سطح بعدیِ» آخرین سطحِ ترمِ قبلی (یا همان سطح، برای تکرار) باشد ----
        # مگر اینکه با تعیین سطحِ تکمیل‌شده در آن سطح قرار گرفته باشد. فقط وقتی هر دو سطح در یک رده سنیِ تعریف‌شده‌اند بررسی می‌شود.
        level_sequence_warnings = {}
        if student_ids:
            try:
                from level_tests.models import StandardLevel, LevelTest as _LT
                std_groups, std_info = {}, {}
                for lv in StandardLevel.objects.all().order_by('age_group', 'order', 'code'):
                    std_groups.setdefault(lv.age_group, []).append(lv.code)
                    std_info[lv.code.lower()] = (lv.age_group, lv.is_terminal)
                history = {}
                hist_qs = ClassSlotEnrollment.objects.filter(
                    student_id__in=student_ids, payment_verified=True, class_slot__term__isnull=False,
                ).filter(Q(is_carryover=False) | Q(carryover_confirmed=True)).select_related('class_slot__term')
                for en in hist_qs:
                    t = en.class_slot.term
                    lvl = (en.class_slot.assigned_level or '').strip()
                    if lvl:
                        history.setdefault(en.student_id, {}).setdefault((t.year, t.term_number, t.id), (t.title, []))[1].append(lvl)
                tested = {}
                for tst in _LT.objects.filter(status=_LT.Status.COMPLETED, student_id__in=student_ids).exclude(level=''):
                    tested.setdefault(tst.student_id, set()).add(tst.level.strip().lower())
                for sid, by_term in history.items():
                    ordered = [by_term[k] for k in sorted(by_term)]
                    if len(ordered) < 2:
                        continue
                    (prev_title, prev_levels), (cur_title, cur_levels) = ordered[-2], ordered[-1]
                    ok, first_bad = False, None
                    for cur in cur_levels:
                        cl = cur.lower()
                        if cl in tested.get(sid, set()):
                            ok = True; break
                        for prv in prev_levels:
                            pl = prv.lower()
                            if pl == cl:
                                ok = True; break
                            pg, pterm = std_info.get(pl, (None, False))
                            cg, _ = std_info.get(cl, (None, False))
                            if not pg or not cg or pg != cg or pterm:
                                ok = True; break  # قابل‌قضاوت نیست (رده متفاوت/سطح نامعلوم/سطح پایانی) → هشدار نده
                            seq = [c.lower() for c in std_groups[pg]]
                            pi = seq.index(pl)
                            if pi + 1 < len(seq) and seq[pi + 1] == cl:
                                ok = True; break
                            if first_bad is None:
                                expected = std_groups[pg][pi + 1] if pi + 1 < len(seq) else ''
                                first_bad = (prv, expected, cur)
                        if ok:
                            break
                    if not ok and first_bad:
                        prv, expected, cur = first_bad
                        level_sequence_warnings[sid] = {
                            'previous_level': prv, 'expected_level': expected, 'current_level': cur,
                            'previous_term': prev_title, 'current_term': cur_title,
                            'text': (f'توالی سطوح رعایت نشده است! آخرین سطح این فرد در «{prev_title}»: {prv} بوده، پس در «{cur_title}» '
                                     f'باید در سطح {expected or "—"} باشد (یا همان {prv} را تکرار کند) ولی در سطح {cur} قرار گرفته است.'),
                        }
            except Exception:
                import logging
                logging.getLogger(__name__).exception('level sequence check failed')

        # «آخرین سطح» هر فرد: سطحِ نزدیک‌ترین منبع بین آخرین ثبت‌نام در کلاس و آخرین تعیین‌سطحِ تکمیل‌شده (مثل منطق پیشنهاد سطح)
        last_level_by_student = {}
        try:
            from level_tests.models import LevelTest as _LastLT
            if student_ids:
                _enr = {}
                for _e in ClassSlotEnrollment.objects.filter(student_id__in=student_ids).select_related('class_slot').order_by('created_at', 'id'):
                    if _e.class_slot_id and _e.class_slot.assigned_level:
                        _enr[_e.student_id] = (_e.created_at, _e.class_slot.assigned_level)
                _tst = {}
                for _t in _LastLT.objects.filter(student_id__in=student_ids, status=_LastLT.Status.COMPLETED).order_by('updated_at', 'id'):
                    if _t.level:
                        _tst[_t.student_id] = (_t.updated_at, _t.level)
                from leads.models import StudentLevelChange
                _manual = {}
                for _c in StudentLevelChange.objects.filter(student_id__in=student_ids).order_by('changed_at', 'id'):
                    _manual[_c.student_id] = (_c.changed_at, _c.level)
                for _sid in student_ids:
                    _events = [x for x in (_enr.get(_sid), _tst.get(_sid), _manual.get(_sid)) if x]
                    _pick = max(_events, key=lambda x: x[0]) if _events else None
                    if _pick:
                        last_level_by_student[_sid] = _pick[1]
        except Exception:
            import logging
            logging.getLogger(__name__).exception('last level lookup failed')

        weak_by_student = {}
        try:
            from class_management.models import WeakStudent
            ids = [getattr(e['person'], 'id', None) for e in people.values() if getattr(e['person'], 'role', None) == 'student']
            for w in WeakStudent.objects.filter(student_id__in=[i for i in ids if i], status=WeakStudent.Status.ACTIVE).select_related('term'):
                weak_by_student[w.student_id] = {'term_title': w.term.title if w.term_id else '', 'level': w.level, 'start_score': w.start_score, 'target_score': w.target_score}
        except Exception:  # خطای این بخش نباید جست‌وجو را خراب کند
            import logging
            logging.getLogger(__name__).exception('weak student lookup failed')

        last_registration = {}
        try:
            from class_management.models import ClassSlotEnrollment
            import jdatetime
            ids = [e['person'].id for e in people.values() if getattr(e['person'], 'role', None) == 'student']
            rows = (ClassSlotEnrollment.objects.filter(student_id__in=ids, payment_verified=True)
                    .exclude(is_carryover=True, carryover_confirmed=False)
                    .select_related('class_slot__term').order_by('class_slot__term__start_date', 'created_at', 'id'))
            for row in rows:  # آخرین ردیف هر دانش‌آموز می‌ماند
                registration_term = row.class_slot.term
                earlier = last_registration.get(row.student_id)
                previous_level = ''
                if earlier:
                    same_term = registration_term and earlier.get('term_id') == registration_term.id
                    previous_level = earlier.get('previous_level', '') if same_term else earlier.get('level', '')
                when = timezone.localtime(row.carryover_confirmed_at or row.created_at)
                last_registration[row.student_id] = {
                    'term_title': registration_term.title if registration_term else '',
                    'term_id': registration_term.id if registration_term else None,
                    'level': row.class_slot.assigned_level or '',
                    'previous_level': previous_level,
                    'date_jalali': jdatetime.date.fromgregorian(date=when.date()).strftime('%Y/%m/%d'),
                }
            # ترم‌هایی که بعد از آخرین ثبت‌نام تا ترم جاری بدون ثبت‌نام قطعی گذشته‌اند.
            # سطح مورد انتظار با همان توالی رسمی تعریف‌شده برای انتقال/ادامهٔ سطح محاسبه می‌شود.
            if term and last_registration:
                from class_management.views import _next_level_for_carryover
                all_terms = list(Term.objects.filter(start_date__isnull=False).order_by('start_date', 'id'))
                term_by_id = {item.id: item for item in all_terms}
                for registration in last_registration.values():
                    registered_term = term_by_id.get(registration.get('term_id'))
                    if not registered_term or registered_term.start_date >= term.start_date:
                        continue
                    missing_terms = [
                        item for item in all_terms
                        if registered_term.start_date < item.start_date < term.start_date
                    ]
                    # ترم جاری غیبت حساب نمی‌شود؛ سطح مورد انتظار یک پله به‌ازای هر غیبت به‌اضافهٔ ترم جاری است
                    expected_level = registration.get('level') or ''
                    expected_level_note = ''
                    for _ in range(len(missing_terms) + 1):
                        expected_level, expected_level_note = _next_level_for_carryover(expected_level)
                        if not expected_level:
                            break
                    registration['missing_terms'] = len(missing_terms)
                    registration['missing_term_titles'] = [item.title for item in missing_terms]
                    registration['expected_level'] = expected_level
                    registration['expected_level_note'] = expected_level_note
        except Exception:
            import logging
            logging.getLogger(__name__).exception('last registration lookup failed')

        try:
            self._add_absence_classes(people, last_registration, term)
        except Exception:  # خطای این بخش نباید جست‌وجو را خراب کند
            import logging
            logging.getLogger(__name__).exception('absence class lookup failed')

        try:
            self._add_new_books(last_registration, term)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('new book lookup failed')

        results = []
        reason_data = load_reason_data() if people else None
        can_register = can_edit_menu(request.user, 'followups')
        for entry in list(people.values())[:self.MAX_RESULTS]:
            person = entry['person']
            reasons, disciplinary_count = person_reasons(person, preloaded=reason_data)
            is_student = getattr(person, 'role', None) == 'student'
            student_id = getattr(person, 'id', None)
            results.append({
                'student_id': student_id if is_student else None,
                'previous_term_missed_exam': previous_missed_exam_by_student.get(student_id) if is_student else None,
                'missed_exam_history': missed_exam_history_by_student.get(student_id, []) if is_student else [],
                'missed_exam_top15': missed_exam_top15_by_student.get(student_id) if is_student else None,
                'weak_student': weak_by_student.get(student_id) if is_student else None,
                'last_registration': last_registration.get(student_id) if is_student else None,
                'withdrawals': _withdrawal_history(student_id) if is_student else [],
                'has_ever_enrolled': student_id in ever_enrolled_student_ids if is_student else False,
                'can_register_unregistered': can_register,
                'unregistered_records': [
                    {'id': item.id, 'term_id': item.term_id, 'term_title': item.term.title if item.term else '', 'level': item.class_level, 'gender': item.gender or ''}
                    for item in entry.get('unregistered_records', [])
                ],
                'term_title': term.title if term else '',
                'term_id': term.id if term else None,
                'classes': classes_by_student.get(student_id, []) if is_student else [],
                'ongoing_classes': ongoing_classes_by_student.get(student_id, []) if is_student else [],
                'next_term_title': next_term.title if next_term and is_student else '',
                'next_classes': next_classes_by_student.get(student_id, []) if is_student else [],
                'enrollment_state': enrollment_state_by_student.get(student_id, 'none') if is_student else 'none',
                'enrollment_pending_label': 'هنوز ثبت‌نام نکرده' if enrollment_state_by_student.get(student_id) == 'pending_carryover' else '',
                'last_level': (last_level_by_student.get(student_id) if is_student else '')
                              or next((r.class_level for r in entry.get('unregistered_records', []) if r.class_level), '')
                              or (getattr(person, 'language_level', '') or ''),
                'name': f'{person.first_name} {person.last_name}'.strip(),
                'national_code': person.national_code or '',
                'phone': person.phone or '',
                'is_student': 'student' in entry['sources'],
                'disciplinary_count': disciplinary_count,
                'disciplinary_warning': disciplinary_count >= 2,
                'level_test_warning': level_test_warning(person),
                'level_sequence_warning': level_sequence_warnings.get(student_id) if is_student else None,
                'approved': not reasons,
                'verdict': 'approved' if not reasons else 'rejected',
                'reasons': [r['text'] for r in reasons],
            })
        results.sort(key=lambda r: (r['approved'], r['name']))
        return Response({'query': raw, 'results': results})


    def _add_new_books(self, last_registration, term):
        """کتاب‌هایی که با سطح بعدی (یا سطحی که الان باید باشد) نسبت به آخرین سطح ثبت‌نام عوض می‌شوند."""
        from class_management.views import _next_level_for_carryover
        from library.forecast import books_by_level, is_story, normalize_level
        from library.models import Book
        from library.story_books import apply_teen_stories

        if not last_registration:
            return
        books = {normalize_level(level): list(titles) for level, titles in books_by_level().items()}
        catalog_books = list(Book.objects.all())
        stock_by_title = {book.title: book.current_stock for book in catalog_books}

        # داستان‌های نوجوان از جدول library/story_books.py و موجودی از کتاب هم‌نامِ کتابخانه؛
        # هیچ رکورد یا تنظیمی در کتابخانه تغییر نمی‌کند.
        stock_by_title.update(apply_teen_stories(books, catalog_books, is_story))

        def changed(old, new, when):
            key_old, key_new = normalize_level(old), normalize_level(new)
            if not key_old or not key_new or key_old == key_new:
                return None
            titles = [t for t in books.get(key_new, []) if t not in books.get(key_old, [])]
            return {
                'level': new,
                'books': titles,
                'book_stocks': {title: stock_by_title.get(title) for title in titles},
                'when': when,
            } if titles else None

        for registration in last_registration.values():
            level = registration.get('level') or ''
            missing = registration.get('missing_terms')
            following = _next_level_for_carryover(level)[0] if level else ''
            found = []
            if missing is None:  # آخرین ثبت‌نام در ترم جاری است
                if term and registration.get('term_id') == term.id:
                    found.append(changed(registration.get('previous_level'), level, 'همین ترم'))
                found.append(changed(level, following, 'ترم بعد'))
            elif not missing:
                recorded = registration.get('recorded_level') or ''
                found.append(changed(level, recorded or following, 'سطح جدید' if recorded else 'این ترم'))
            else:
                # بعد از غیبت، هم کتابِ یک سطح بعد از آخرین سطح خوانده‌شده را نشان بده،
                # هم کتابِ سطحی که دانش‌آموز اکنون باید در آن باشد (یا سطح تعیین‌شدهٔ جدید).
                found.append(changed(level, following, 'یک سطح بالاتر'))
                current_level = registration.get('recorded_level') or registration.get('expected_level') or ''
                if normalize_level(current_level) != normalize_level(following):
                    when = 'سطح جدید ثبت‌شده' if registration.get('recorded_level') else 'سطحی که الان باید باشد'
                    found.append(changed(level, current_level, when))
            registration['new_books'] = [item for item in found if item]

    def _add_absence_classes(self, people, last_registration, term):
        """برای غایبان: الزام تعیین سطح (دو ترم یا بیشتر) و کلاس‌های همین ترم برای سطح آخر و سطح فعلی."""
        from django.db.models import Q
        from class_management.models import ClassSlot, ClassSlotEnrollment, Term
        from class_management.views import _next_level_for_carryover, _normalize_level
        from leads.models import StudentLevelChange
        from leads.views import _gender_from_enrolled_slot, _slot_gender_ok
        from level_tests.models import LevelTest

        if not term:
            return
        slots = None
        for entry in people.values():
            person = entry['person']
            if getattr(person, 'role', None) != 'student':
                continue
            registration = last_registration.get(person.id)
            if not registration or registration.get('missing_terms') is None:
                continue
            registered_term = Term.objects.filter(pk=registration.get('term_id')).first()
            if not registered_term:
                continue
            # تعیین سطح/تغییر سطحی که بعد از آخرین ترمِ خوانده‌شده ثبت شده باشد
            since = registered_term.end_date or registered_term.start_date
            identity = Q(student_id=person.id)
            code = str(getattr(person, 'national_code', '') or '').strip()
            if code:
                identity |= Q(national_code=code)
            tests = []
            for test in LevelTest.objects.filter(identity, status=LevelTest.Status.COMPLETED).exclude(level=''):
                when = test.test_date or test.updated_at
                if timezone.localtime(when).date() > since:
                    tests.append((when, test.level))
            changes = [(c.changed_at, c.level) for c in StudentLevelChange.objects.filter(student_id=person.id)
                       if timezone.localtime(c.changed_at).date() > since]
            events = tests + changes
            recorded = max(events, key=lambda x: x[0])[1] if events else ''
            registration['placement_taken'] = bool(tests)
            registration['placement_required'] = registration['missing_terms'] >= 2 and not tests
            registration['recorded_level'] = recorded
            if not registration['missing_terms']:  # ترم قبل ثبت‌نام داشته: فقط سطح ترم جاری
                continue

            if recorded:
                wanted = [(f'کلاس‌های سطح جدید ({recorded})', recorded)]
            else:
                last_level = registration.get('level') or ''
                expected = registration.get('expected_level') or ''
                # آخرین سطح را خوانده است؛ پیشنهاد از یک سطح بالاتر شروع می‌شود (سطح پایانی «بالاتر» ندارد)
                passed = _normalize_level(last_level)
                following = _next_level_for_carryover(last_level)[0] if last_level else ''
                following = '' if _normalize_level(following) == passed else following
                expected = '' if _normalize_level(expected) == passed else expected
                wanted = [(f'کلاس‌های یک سطح بالاتر از آخرین سطح ({following or "—"})', following)]
                if _normalize_level(expected) != _normalize_level(following):
                    wanted.append((f'کلاس‌های سطحی که الان باید باشد ({expected or "—"})', expected))

            if slots is None:
                slots = list(ClassSlot.objects.filter(term=term).order_by('number', 'day_type', 'time_slot'))
            gender = getattr(person, 'gender', '')
            if not gender:
                row = ClassSlotEnrollment.objects.filter(student_id=person.id).select_related('class_slot').order_by('-created_at').first()
                gender = _gender_from_enrolled_slot(row.class_slot) if row else ''
            registration['class_groups'] = [{
                'title': title,
                'classes': [{
                    'id': slot.id, 'number': slot.number, 'level': slot.assigned_level or '', 'day': slot.day_type_display,
                    'time': slot.time_slot or '', 'teacher': slot.teacher_name or '', 'gender': slot.get_gender_display(),
                    'seats_left': slot.real_seats_left,
                } for slot in slots
                    if level and _normalize_level(slot.assigned_level) == _normalize_level(level) and _slot_gender_ok(slot, gender)],
            } for title, level in wanted]
            # هیچ کلاس مناسبی برای هیچ‌کدام از دو سطح نیست → باید تعیین سطح شود (حتی با یک ترم غیبت)
            registration['no_suitable_class'] = not recorded and not any(g['classes'] for g in registration['class_groups'])


class StudentDeleteCheckView(APIView):
    """POST {ids:[...]}: پیش‌بررسی حذف گروهی — فهرست دانش‌آموزانی که دلیل هشدار دارند (بدون حذف چیزی)."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'students'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from class_management.disciplinary import student_delete_blockers
        ids = [int(i) for i in (request.data.get('ids') or []) if str(i).isdigit()]
        flagged = []
        for student in User.objects.filter(role='student', pk__in=ids):
            reasons = student_delete_blockers(student)
            if reasons:
                flagged.append({'id': student.id, 'name': f'{student.first_name} {student.last_name}'.strip() or student.username, 'reasons': reasons})
        return Response({'flagged': flagged, 'checked': len(ids)})


class UserRoleView(APIView):
    """تغییر نقش هر کاربری (مثلاً ارتقای کاربری که از اپ ثبت‌نام کرده) — فقط برای مدیر"""
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر می‌تواند نقش را تغییر دهد'}, status=status.HTTP_403_FORBIDDEN)
        try:
            user = User.objects.get(pk=pk)
        except User.DoesNotExist:
            return Response({'error': 'کاربر پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

        new_role = request.data.get('role')
        if new_role not in [User.Role.ADMIN, User.Role.TEACHER, User.Role.STUDENT, User.Role.EVALUATOR, User.Role.OFFICE, User.Role.EMPLOYEE]:
            return Response({'error': 'نقش نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)

        user.role = new_role
        user.save()
        return Response(UserRoleSerializer(user).data)


class PeopleSearchView(APIView):
    """
    جستجوی سراسری افراد بر اساس کد ملی، نام، یا نام‌خانوادگی، برای پرکردن خودکار فرم‌ها با اطلاعات
    قبلاً ثبت‌شده (دانش‌آموزان، لیست انتظار ورودی جدید، زبان‌آموزان ثبت‌نام‌نشده، بدهکاران) —
    تا کاربر مجبور به تایپ دوباره‌ی اطلاعات یک نفر که قبلاً جایی ثبت شده نباشد.
    فقط برای مدیر/مسئول آموزش (کسانی که این فرم‌ها را پر می‌کنند).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role not in ('admin', 'evaluator'):
            return Response([])
        q = request.query_params.get('q', '').strip()
        if len(q) < 2:
            return Response([])

        from django.db.models import Q
        results = []
        seen = set()

        def add(first_name, last_name, father_name, national_code, phone, phone2, source, birth_date=None, gender='', student_id=None):
            key = (national_code or '', phone or '', first_name, last_name)
            if key in seen:
                return
            seen.add(key)
            results.append({
                'first_name': first_name, 'last_name': last_name, 'father_name': father_name or '',
                'national_code': national_code or '', 'phone': phone or '', 'phone2': phone2 or '',
                'birth_date': birth_date.isoformat() if birth_date else '', 'gender': gender or '',
                'source': source, 'student_id': student_id,
            })

        students = User.objects.filter(role='student').filter(
            Q(national_code__icontains=q) | Q(last_name__icontains=q) | Q(first_name__icontains=q)
        )[:8]
        for s in students:
            add(s.first_name, s.last_name, s.father_name, s.national_code, s.phone, s.phone2, 'دانش‌آموز', s.birth_date, s.gender, s.id)

        try:
            from leads.models import NewLead, UnregisteredStudent, Debtor, DiscountedPerson
            for lead in NewLead.objects.filter(Q(national_code__icontains=q) | Q(last_name__icontains=q) | Q(first_name__icontains=q))[:8]:
                add(lead.first_name, lead.last_name, lead.father_name, lead.national_code, lead.phone, '', 'لیست انتظار', lead.birth_date)
            for us in UnregisteredStudent.objects.filter(Q(national_code__icontains=q) | Q(last_name__icontains=q) | Q(first_name__icontains=q))[:8]:
                add(us.first_name, us.last_name, '', us.national_code, us.phone, '', 'ثبت‌نام‌نشده')
            for d in Debtor.objects.filter(Q(last_name__icontains=q) | Q(first_name__icontains=q))[:8]:
                add(d.first_name, d.last_name, '', '', d.phone, '', 'بدهکار')
            for dp in DiscountedPerson.objects.filter(Q(national_code__icontains=q) | Q(last_name__icontains=q) | Q(first_name__icontains=q))[:8]:
                add(dp.first_name, dp.last_name, '', dp.national_code, '', '', 'دارای تخفیف')
        except ImportError:
            pass

        return Response(results[:10])


class StudentQuickSearchView(APIView):
    """
    جستجوی مخصوص «ثبت دانش‌آموز در کلاس فیزیکی» — فقط بین دانش‌آموزهای واقعاً
    ثبت‌نام‌شده (نه لیست انتظار/بدهکار و...)، و برخلاف PeopleSearchView، اینجا
    آیدی واقعی کاربر (student.id) هم برمی‌گرده چون لازمه مستقیم برای enroll استفاده بشه.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role not in ('admin', 'evaluator', 'office'):
            return Response([])
        q = request.query_params.get('q', '').strip()
        if len(q) < 2:
            return Response([])

        from django.db.models import Q
        name_parts = q.split()
        name_query = Q(first_name__icontains=q) | Q(last_name__icontains=q)
        if len(name_parts) > 1:
            name_query |= Q(first_name__icontains=name_parts[0], last_name__icontains=' '.join(name_parts[1:]))
        students = User.objects.filter(role='student').filter(
            Q(national_code__icontains=q) | Q(phone__icontains=q) | name_query
        ).order_by('last_name', 'first_name', 'id')[:10]
        status_map = {}
        term_id = request.query_params.get('term_id')
        if request.query_params.get('with_status') == '1' and term_id:
            # سبز = ثبت‌نام‌شده در ترم، زرد = سر کلاس ولی شهریه/بدهی معوق، قرمز = ثبت‌نام فعالی ندارد
            from class_management.models import ClassSlotEnrollment, Term
            from leads.models import UnregisteredStudent, Debtor
            term = Term.objects.filter(pk=term_id).first()
            ids = [s.id for s in students]
            enrolled = set(ClassSlotEnrollment.objects.filter(class_slot__term_id=term_id, student_id__in=ids).values_list('student_id', flat=True))
            unreg = UnregisteredStudent.objects.exclude(status='registered')
            debt = Debtor.objects.exclude(status='settled')
            if term:
                earlier = Term.objects.filter(Q(year__lt=term.year) | Q(year=term.year, term_number__lt=term.term_number))
                unreg = unreg.filter(Q(term_id=term.pk) | Q(term__in=earlier))
                debt = debt.filter(Q(term_id=term.pk) | Q(term__in=earlier))
            for s in students:
                person = Q(first_name=s.first_name, last_name=s.last_name)
                if s.national_code:
                    person |= Q(national_code=s.national_code)
                if s.phone:
                    person |= Q(phone=s.phone)
                dperson = Q(first_name=s.first_name, last_name=s.last_name) | Q(student_id=s.id)
                if s.phone:
                    dperson |= Q(phone=s.phone)
                if unreg.filter(person).exists() or debt.filter(dperson).exists():
                    status_map[s.id] = 'owing'
                elif s.id in enrolled:
                    status_map[s.id] = 'enrolled'
                else:
                    status_map[s.id] = 'none'
        return Response([{
            'id': s.id,
            'first_name': s.first_name,
            'last_name': s.last_name,
            'father_name': s.father_name or '',
            'national_code': s.national_code or '',
            'phone': s.phone or '',
            'gender': s.gender or '',
            'language_level': s.language_level or '',
            'enroll_status': status_map.get(s.id, ''),
        } for s in students])


class MenuPermissionSettingsView(APIView):
    """
    تنظیمات دسترسی — فقط مدیر می‌تواند ببیند/ویرایش کند که هرکدام از نقش‌های کارمند/
    کارشناس اداری/کارشناس آموزش به کدام منوهای پنل ادمین دسترسی دارند.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر به تنظیمات دسترسی دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)
        return Response({
            'menu_items': [
                {'key': key, 'label': label, 'edit_enforced': key in EDIT_ENFORCED_MENUS, 'view_enforced': key in EDIT_ENFORCED_MENUS or key in VIEW_ENFORCED_ONLY_MENUS}
                for key, label, _ in MENU_ITEMS
            ],
            'roles': [{'value': value, 'label': label} for value, label in User.Role.choices if value in CONFIGURABLE_ROLES],
            'permissions': get_all_effective_permissions(),
        })

    def put(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر می‌تواند تنظیمات دسترسی را تغییر دهد'}, status=status.HTTP_403_FORBIDDEN)
        permissions = request.data.get('permissions') or {}
        if not isinstance(permissions, dict):
            return Response({'error': 'قالب داده نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        for role, menu_map in permissions.items():
            if role not in CONFIGURABLE_ROLES or not isinstance(menu_map, dict):
                continue
            for menu_key, entry in menu_map.items():
                if menu_key not in MENU_KEYS or not isinstance(entry, dict):
                    continue
                view_val = bool(entry.get('view'))
                edit_val = bool(entry.get('edit')) and view_val  # ویرایش بدون نمایش بی‌معنیه
                MenuPermission.objects.update_or_create(
                    role=role, menu_key=menu_key, defaults={'enabled': view_val, 'can_edit': edit_val},
                )
        return Response({'permissions': get_all_effective_permissions()})


class MyMenuPermissionsView(APIView):
    """دسترسی خودِ کاربر لاگین‌شده به منوهای پنل ادمین — برای ساخت داینامیک منو در فرانت‌اند."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        role = request.user.role
        if role not in CONFIGURABLE_ROLES:
            # مدیر (و نقش‌های غیرمرتبط با پنل ادمین) همیشه به همه‌ی منوها دسترسی کامل دارند
            return Response({key: {'view': True, 'edit': True} for key, _, _ in MENU_ITEMS})
        return Response(get_effective_permissions(role))


def _generate_username():
    return 'user' + ''.join(random.choices(string.digits, k=5))


def _generate_password():
    upper = 'ABCDEFGHJKLMNPQRSTUVWXYZ'  # بدون حروف شبیه‌به‌هم مثل I/O
    lower = 'abcdefghijkmnpqrstuvwxyz'
    digits = '23456789'
    chars = [random.choice(upper), random.choice(lower), random.choice(digits)]
    chars += random.choices(upper + lower + digits, k=7)
    random.shuffle(chars)
    return ''.join(chars)


def _staff_credentials_payload(user):
    return {
        'id': user.id,
        'full_name': f'{user.first_name} {user.last_name}'.strip() or user.username,
        'role': user.role,
        'role_label': user.get_role_display(),
        'username': user.username,
        'last_login': user.last_login.isoformat() if user.last_login else None,
        'last_generated_password': user.last_generated_password or None,
    }


class StaffCredentialsListView(APIView):
    """
    یوزر/پسورد ورود کارمند/کارشناس اداری/کارشناس آموزش — همه‌جا در «تنظیمات دسترسی».
    فقط مدیر می‌بیند و تغییر می‌دهد.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)
        users = User.objects.filter(role__in=CONFIGURABLE_ROLES).order_by('first_name', 'last_name')
        return Response([_staff_credentials_payload(u) for u in users])


class StaffCredentialsDetailView(APIView):
    """PATCH: تنظیم دستیِ نام‌کاربری، یا تولید تصادفیِ یوزر/پسورد جدید — فقط مدیر."""
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)
        try:
            user = User.objects.get(pk=pk, role__in=CONFIGURABLE_ROLES)
        except User.DoesNotExist:
            return Response({'error': 'کاربر یافت نشد'}, status=status.HTTP_404_NOT_FOUND)

        if request.data.get('generate_random'):
            new_username = _generate_username()
            while User.objects.filter(username=new_username).exclude(pk=user.pk).exists():
                new_username = _generate_username()
            new_password = _generate_password()
            user.username = new_username
            user.set_password(new_password)
            user.last_generated_password = new_password
            user.save()
            return Response(_staff_credentials_payload(user))

        new_username = (request.data.get('username') or '').strip()
        if new_username:
            if User.objects.filter(username=new_username).exclude(pk=user.pk).exists():
                return Response({'error': 'این نام‌کاربری قبلاً استفاده شده است'}, status=status.HTTP_400_BAD_REQUEST)
            user.username = new_username
            user.save()
        return Response(_staff_credentials_payload(user))


FORM_ARCHIVE_ROLES = {'admin', 'office', 'employee', 'evaluator'}
FORM_ARCHIVE_TYPES = {'disciplinary', 'refund', 'certificate', 'employee_certificate', 'late', 'early_leave'}


def _form_archive_payload(request, archive):
    return {
        'id': archive.id,
        'document_type': archive.document_type,
        'number': archive.number,
        'data': archive.data or {},
        'signed_image_url': request.build_absolute_uri(f'/api/form-archives/{archive.id}/image/') if archive.signed_image else '',
        'created_at': archive.created_at.isoformat(),
    }


def _form_archive_digits(value):
    digits = str(value or '').translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
    return re.sub(r'\D', '', digits)


def _form_archive_phone(value):
    phone = _form_archive_digits(value)
    if phone.startswith('0098'):
        return '0' + phone[4:]
    if phone.startswith('98') and len(phone) == 12:
        return '0' + phone[2:]
    return phone


def _form_archive_same_person(left, right):
    left = left if isinstance(left, dict) else {}
    right = right if isinstance(right, dict) else {}
    left_code = _form_archive_digits(left.get('national_code'))
    right_code = _form_archive_digits(right.get('national_code'))
    if left_code and right_code:
        return left_code == right_code
    left_phone = _form_archive_phone(left.get('phone'))
    right_phone = _form_archive_phone(right.get('phone'))
    if left_phone and right_phone:
        return left_phone == right_phone

    def full_name(data):
        name = f"{data.get('first_name') or ''} {data.get('last_name') or ''}"
        name = name.replace('ي', 'ی').replace('ك', 'ک').casefold()
        return re.sub(r'\s+', ' ', name).strip()

    left_name = full_name(left)
    return bool(left_name and left_name == full_name(right))


def _form_archive_label(value):
    label = str(value or '').translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
    label = label.replace('ي', 'ی').replace('ك', 'ک').casefold()
    return re.sub(r'\s+', ' ', label).strip()


def _form_archive_same_refund_period(left, right):
    left = left if isinstance(left, dict) else {}
    right = right if isinstance(right, dict) else {}
    return (
        _form_archive_same_person(left, right)
        and _form_archive_label(left.get('level')) == _form_archive_label(right.get('level'))
        and _form_archive_label(left.get('term')) == _form_archive_label(right.get('term'))
    )


def _remove_refunded_student_from_class(data):
    """
    با ثبت فرم استرداد، فرد به‌صورت خودکار از کلاس همان ترم حذف می‌شود (لیست کلاسی/حضور و غیاب).
    تشخیص فرد: student_id (اگر از جستجوی ثبت‌نام‌شده‌ها انتخاب شده باشد)، وگرنه کد ملی، موبایل، و در نهایت
    نام کامل (فقط اگر دقیقاً یک دانش‌آموز با آن نام باشد). تشخیص ترم: slot_id، وگرنه عنوان ترم در فرم.
    خروجی: فهرست کلاس‌هایی که فرد از آن‌ها حذف شد.
    """
    from django.contrib.auth import get_user_model
    from class_management.models import ClassSlotEnrollment, ClassSlot, Term
    data = data if isinstance(data, dict) else {}
    User = get_user_model()
    students = User.objects.filter(role='student')
    student = None
    try:
        student_id = int(data.get('student_id'))
    except (TypeError, ValueError):
        student_id = None
    if student_id:
        student = students.filter(pk=student_id).first()
    if not student:
        code = _form_archive_digits(data.get('national_code'))
        phone = _form_archive_phone(data.get('phone'))
        matches = []
        if code:
            matches = [u for u in students.filter(national_code__isnull=False).exclude(national_code='') if _form_archive_digits(u.national_code) == code]
        if len(matches) != 1 and phone:
            matches = [u for u in students.exclude(phone='') if _form_archive_phone(u.phone) == phone]
        if len(matches) != 1:
            name = _form_archive_label(f"{data.get('first_name') or ''} {data.get('last_name') or ''}")
            if name:
                matches = [u for u in students if _form_archive_label(f'{u.first_name} {u.last_name}') == name]
        if len(matches) == 1:
            student = matches[0]
    if not student:
        return []

    enrollments = ClassSlotEnrollment.objects.filter(student=student).select_related('class_slot')
    slot = None
    try:
        slot = ClassSlot.objects.filter(pk=int(data.get('slot_id'))).first()
    except (TypeError, ValueError):
        slot = None
    if slot:
        enrollments = enrollments.filter(class_slot__term_id=slot.term_id) if slot.term_id else enrollments.filter(class_slot_id=slot.id)
    else:
        label = _form_archive_label(data.get('term'))
        term = next((t for t in Term.objects.all() if _form_archive_label(t.title) == label), None) if label else None
        if not term:
            return []
        enrollments = enrollments.filter(class_slot__term=term)
    removed = []
    for enrollment in list(enrollments):
        removed.append({'slot_id': enrollment.class_slot_id, 'class_number': enrollment.class_slot.number, 'student_id': student.id})
        enrollment.delete()
    return removed


def _form_archive_image(request):
    if request.user.role not in FORM_ARCHIVE_ROLES:
        return None, Response({'error': 'فقط مدیر، کارکنان اداری یا مدیر آموزش می‌توانند تصویر فرم را بارگذاری کنند'}, status=status.HTTP_403_FORBIDDEN)
    image = request.FILES.get('image')
    if not image:
        return None, Response({'error': 'تصویر فرم را انتخاب یا با دوربین ثبت کنید'}, status=status.HTTP_400_BAD_REQUEST)
    if image.size > 15 * 1024 * 1024:
        return None, Response({'error': 'حجم تصویر نباید بیشتر از ۱۵ مگابایت باشد'}, status=status.HTTP_400_BAD_REQUEST)
    extension = image.name.rsplit('.', 1)[-1].lower() if '.' in image.name else ''
    if extension not in {'jpg', 'jpeg', 'png', 'webp'}:
        return None, Response({'error': 'فرمت مجاز تصویر JPG، PNG یا WebP است'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        from django.core.files.images import get_image_dimensions
        dimensions = get_image_dimensions(image)
        image.seek(0)
        if not dimensions or not dimensions[0] or not dimensions[1]:
            raise ValueError('invalid image')
    except Exception:
        return None, Response({'error': 'فایل انتخاب‌شده تصویر معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
    return image, None


class FormArchiveListCreateView(APIView):
    """بایگانی مشترک فرم‌های تعهد/استرداد برای پنل وب و اپ اداری."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get(self, request):
        if request.user.role not in FORM_ARCHIVE_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .models import FormArchive
        document_type = request.query_params.get('type')
        rows = FormArchive.objects.all()
        if document_type:
            if document_type not in FORM_ARCHIVE_TYPES:
                return Response({'error': 'نوع فرم نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            rows = rows.filter(document_type=document_type)
        return Response([_form_archive_payload(request, row) for row in rows])

    def post(self, request):
        if request.user.role not in FORM_ARCHIVE_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .models import FormArchive
        document_type = str(request.data.get('document_type') or '').strip()
        number = str(request.data.get('number') or '').strip()[:32]
        data = request.data.get('data') or {}
        if document_type not in FORM_ARCHIVE_TYPES:
            return Response({'error': 'نوع فرم نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        if not number:
            return Response({'error': 'شماره مدرک الزامی است'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(data, dict):
            return Response({'error': 'اطلاعات فرم نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                existing_rows = list(FormArchive.objects.select_for_update().filter(document_type=document_type))
                same_number = next((row for row in existing_rows if row.number == number), None)
                if same_number:
                    if not _form_archive_same_person(same_number.data, data):
                        return Response({'error': f'شمارهٔ {number} قبلاً برای فرد دیگری ثبت شده است.'}, status=status.HTTP_409_CONFLICT)
                    return Response(_form_archive_payload(request, same_number), status=status.HTTP_200_OK)

                duplicate_refund = next((
                    row for row in existing_rows
                    if document_type == 'refund' and _form_archive_same_refund_period(row.data, data)
                ), None)
                if duplicate_refund:
                    return Response({
                        'error': f"این فرد در همین سطح و ترم قبلاً فرم استرداد را با شمارهٔ {duplicate_refund.number} ثبت کرده است؛ ثبت مجدد مجاز نیست.",
                        'existing_number': duplicate_refund.number,
                        'existing_id': duplicate_refund.id,
                    }, status=status.HTTP_409_CONFLICT)

                archive = FormArchive.objects.create(
                    document_type=document_type,
                    number=number,
                    data=data,
                    created_by=request.user,
                )
        except IntegrityError:
            # قید یکتای (نوع فرم، شماره) آخرین سد در برابر درخواست‌های هم‌زمان است.
            archive = FormArchive.objects.filter(document_type=document_type, number=number).first()
            if archive and _form_archive_same_person(archive.data, data):
                return Response(_form_archive_payload(request, archive), status=status.HTTP_200_OK)
            if archive:
                return Response({'error': f'شمارهٔ {number} قبلاً برای فرد دیگری ثبت شده است.'}, status=status.HTTP_409_CONFLICT)
            raise
        payload = _form_archive_payload(request, archive)
        if document_type == 'refund':
            removed = _remove_refunded_student_from_class(data)
            payload['removed_from_classes'] = removed
        return Response(payload, status=status.HTTP_201_CREATED)


class FormArchivePrintTemplatesView(APIView):
    """الگوی چاپ فرم‌های مستقل تأخیر و تعجیل؛ هر فرم ۱۰×۱۵ سانتی‌متر است."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role not in FORM_ARCHIVE_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        common = {
            'size_cm': {'width': 10, 'height': 15},
            'fields': ['نام', 'نام خانوادگی', 'سطح', 'نام استاد'],
            'number_field': 'شماره فرم',
            'archive_fields': ['شماره بایگانی', 'تاریخ بایگانی', 'ساعت بایگانی', 'مهر و امضای تأیید'],
            'cut_marks': True,
        }
        return Response({
            'page': {'paper': 'A4', 'orientation': 'landscape', 'columns': 2, 'rows': 1, 'forms_per_page': 2},
            'templates': [
                {**common, 'document_type': 'late', 'title': 'فرم تأخیر',
                 'text': 'دانش‌آموز با اجازهٔ مسئول، اجازهٔ ورود به کلاس را دارد.'},
                {**common, 'document_type': 'early_leave', 'title': 'فرم تعجیل',
                 'text': 'دانش‌آموز با اجازهٔ مسئول، اجازهٔ خروج از کلاس در ساعت مشخص‌شده را دارد.'},
            ],
        })


class FormArchiveDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        if request.user.role not in FORM_ARCHIVE_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .models import FormArchive
        try:
            archive = FormArchive.objects.get(pk=pk)
        except FormArchive.DoesNotExist:
            return Response({'error': 'رکورد بایگانی پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if archive.document_type == 'disciplinary':
            selected_data = archive.data or {}
            national_code = str(selected_data.get('national_code') or '').strip()
            full_name = ' '.join(f"{selected_data.get('first_name') or ''} {selected_data.get('last_name') or ''}".replace('ي', 'ی').replace('ك', 'ک').split())
            related_rows = []
            if national_code or full_name:
                for candidate in FormArchive.objects.filter(document_type='disciplinary').iterator():
                    candidate_data = candidate.data or {}
                    candidate_code = str(candidate_data.get('national_code') or '').strip()
                    candidate_name = ' '.join(f"{candidate_data.get('first_name') or ''} {candidate_data.get('last_name') or ''}".replace('ي', 'ی').replace('ك', 'ک').split())
                    same_student = bool(national_code and candidate_code == national_code)
                    if national_code and not candidate_code and full_name and candidate_name == full_name:
                        same_student = True
                    if not national_code and full_name and candidate_name == full_name:
                        same_student = True
                    if same_student:
                        related_rows.append(candidate)
            if archive not in related_rows:
                related_rows.append(archive)
            deleted_ids = [candidate.id for candidate in related_rows]
            for candidate in related_rows:
                candidate.delete()
            return Response({'deleted_count': len(deleted_ids), 'deleted_ids': deleted_ids})
        archive.delete()
        return Response({'deleted_count': 1, 'deleted_ids': [archive.id]})


class FormArchiveImageView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request, pk):
        if request.user.role not in FORM_ARCHIVE_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .models import FormArchive
        try:
            archive = FormArchive.objects.get(pk=pk)
        except FormArchive.DoesNotExist:
            return Response({'error': 'رکورد بایگانی پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if not archive.signed_image:
            return Response({'error': 'برای این رکورد تصویری ثبت نشده است'}, status=status.HTTP_404_NOT_FOUND)
        from django.http import FileResponse
        import mimetypes
        content_type = mimetypes.guess_type(archive.signed_image.name)[0] or 'application/octet-stream'
        return FileResponse(archive.signed_image.open('rb'), content_type=content_type, as_attachment=False, filename=archive.signed_image.name.rsplit('/', 1)[-1])

    def delete(self, request, pk):
        if request.user.role not in FORM_ARCHIVE_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .models import FormArchive
        try:
            archive = FormArchive.objects.get(pk=pk)
        except FormArchive.DoesNotExist:
            return Response({'error': 'رکورد بایگانی پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if archive.signed_image:
            archive.signed_image.delete(save=False)
            archive.signed_image = None
            archive.save(update_fields=['signed_image'])
        return Response(_form_archive_payload(request, archive))

    def post(self, request, pk):
        if request.user.role not in FORM_ARCHIVE_ROLES:
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .models import FormArchive
        try:
            archive = FormArchive.objects.get(pk=pk)
        except FormArchive.DoesNotExist:
            return Response({'error': 'رکورد بایگانی پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        image, error = _form_archive_image(request)
        if error:
            return error
        old_name = archive.signed_image.name if archive.signed_image else ''
        archive.signed_image = image
        archive.save(update_fields=['signed_image'])
        if old_name:
            from django.core.files.storage import default_storage
            default_storage.delete(old_name)
        return Response(_form_archive_payload(request, archive))


class FormArchiveUploadByNumberView(APIView):
    """بارگذاری موبایلی تصویر دوربین برای رکورد دقیق با نوع و شماره مدرک."""
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        if request.user.role not in FORM_ARCHIVE_ROLES:
            return Response({'error': 'فقط مدیر، کارکنان اداری یا مدیر آموزش می‌توانند تصویر فرم را بارگذاری کنند'}, status=status.HTTP_403_FORBIDDEN)
        document_type = str(request.data.get('document_type') or '').strip()
        number = str(request.data.get('number') or '').strip()
        if document_type not in FORM_ARCHIVE_TYPES or not number:
            return Response({'error': 'نوع و شماره مدرک را وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)
        from .models import FormArchive
        try:
            archive = FormArchive.objects.get(document_type=document_type, number=number)
        except FormArchive.DoesNotExist:
            return Response({'error': 'رکوردی با این نوع و شماره در بایگانی پیدا نشد؛ ابتدا فرم را در پنل ثبت کنید'}, status=status.HTTP_404_NOT_FOUND)
        image, error = _form_archive_image(request)
        if error:
            return error
        old_name = archive.signed_image.name if archive.signed_image else ''
        archive.signed_image = image
        archive.save(update_fields=['signed_image'])
        if old_name:
            from django.core.files.storage import default_storage
            default_storage.delete(old_name)
        return Response(_form_archive_payload(request, archive))
