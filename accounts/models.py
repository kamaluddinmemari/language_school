from django.db import models
from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.utils import timezone
import jdatetime
from .validators import username_validator

persian_only_validator = RegexValidator(
    regex=r'^[\u0600-\u06FF\s\u200C]+$',
    message='این فیلد فقط باید با حروف فارسی نوشته شود (نه انگلیسی یا اعداد لاتین).'
)


from .archive import keep_as_archived_student


class User(AbstractUser):

    class Role(models.TextChoices):
        ADMIN = 'admin', 'مدیر'
        TEACHER = 'teacher', 'معلم'
        STUDENT = 'student', 'دانش‌آموز'
        EVALUATOR = 'evaluator', 'کارشناس آموزش'
        OFFICE = 'office', 'کارشناس اداری'
        EMPLOYEE = 'employee', 'کارمند'
        ARCHIVED = 'archived', 'پروندهٔ بایگانی‌شده (دانش‌آموز حذف‌شده)'

    class Gender(models.TextChoices):
        FEMALE = 'female', 'خانم'
        MALE = 'male', 'آقا'

    # نقش‌هایی که باید مثل استاد در لیست اساتید دیده بشن و بتونن کلاس بگیرن/تدریس کنن.
    # مدیر آموزش هم استاد محسوب می‌شه (اشتراکی، یک‌طرفه) — عکسش صادق نیست، یک استاد ساده مدیر آموزش نیست.
    TEACHER_LIKE_ROLES = ['teacher', 'evaluator']

    # نقش «اداری» طبق تصمیم کارفرما در همه‌جای سیستم دسترسی هم‌سطح مدیر دارد —
    # به‌جز بخش‌های حقوق‌ودستمزد و مرخصیِ خودِ کارمندان (که در اپ payroll جداگانه کنترل می‌شود:
    # هرکس فقط اطلاعات خودش را می‌بیند، بدون امکان ویرایش، مگر مدیر).
    ADMIN_LEVEL_ROLES = ['admin', 'office']

    # نقش‌هایی که سطح دسترسیِ هرکدام به منوهای پنل ادمین از طریق «تنظیمات دسترسی»
    # (accounts.menu_permissions) توسط مدیر قابل تعیین است — نقش «مدیر» همیشه دسترسی کامل
    # و غیرقابل‌محدودسازی دارد و در این فهرست نیست.
    MENU_CONFIGURABLE_ROLES = ['employee', 'office', 'evaluator']

    # override می‌کنیم چون AbstractUser پیش‌فرض یونیکد (شامل حروف فارسی) رو قبول می‌کنه؛
    # طبق تصمیم کارفرما، نام کاربری فقط باید حروف/اعداد/کاراکترهای انگلیسی باشد.
    username = models.CharField(max_length=150, unique=True, validators=[username_validator])

    role = models.CharField(max_length=10, choices=Role.choices, default=Role.STUDENT)
    is_teaching_active = models.BooleanField(default=True, help_text='غیرفعال‌سازی موقت استاد برای جلوگیری از پیشنهاد در کلاسبندی ترم‌ها؛ وضعیت ورود حساب را تغییر نمی‌دهد')
    first_name = models.CharField(max_length=150, validators=[persian_only_validator])
    last_name = models.CharField(max_length=150, validators=[persian_only_validator])
    father_name = models.CharField(max_length=150, blank=True, validators=[persian_only_validator])
    phone = models.CharField(max_length=11, help_text='یکتا بودن این فیلد الزامی نیست — چون معمولاً چند خواهر/برادر با یک شماره موبایلِ والدین ثبت‌نام می‌شوند')
    phone2 = models.CharField(max_length=11, blank=True)
    national_code = models.CharField(max_length=10, unique=True, null=True, blank=True)
    archived_national_code = models.CharField(max_length=10, blank=True, default='', help_text='فقط برای پروندهٔ بایگانی‌شده: کد ملی دانش‌آموز حذف‌شده (یکتا نیست تا ثبت مجدد همان فرد مشکل نسازد)')
    birth_date = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, choices=Gender.choices, blank=True, help_text='برای دانش‌آموزان، مبنای تخصیص کلاس دخترانه/پسرانه/مختلط')
    language_level = models.CharField(max_length=50, blank=True)
    teacher_level = models.CharField(max_length=50, blank=True)
    education_level = models.CharField(max_length=60, blank=True, default='', help_text='مقطع تحصیلی (برای استاد)')
    education_field = models.CharField(max_length=120, blank=True, default='', help_text='رشتهٔ تحصیلی (برای استاد)')
    address = models.TextField(blank=True, default='', help_text='نشانی محل سکونت (برای استاد)')
    sheba_number = models.CharField(max_length=26, blank=True, default='', help_text='شماره شبا؛ با یا بدون پیشوند IR')
    bank_name = models.CharField(max_length=80, blank=True, default='سرمایه', help_text='نام بانک استاد')
    avatar = models.ImageField(upload_to='avatars/', null=True, blank=True)
    wallet_balance = models.PositiveIntegerField(default=0, help_text='موجودی کیف پول دانش‌آموز (تومان) — از طریق «انتقال به کیف پول» یا واریز دستی مدیر شارژ می‌شود')
    needs_editing = models.BooleanField(
        default=False,
        help_text='برای دانش‌آموزی که فقط با اطلاعات حداقلی از «ثبت‌نام مستقیم» ساخته شده (بدون تاریخ تولد/آدرس و...)؛ '
                   'در «مدیریت دانش‌آموزان» علامت‌گذاری می‌شود تا مدیر یادش بماند اطلاعات را بعداً تکمیل کند.'
    )
    last_generated_password = models.CharField(
        max_length=32, blank=True,
        help_text='آخرین رمز عبوری که مدیر برای این کاربر تنظیم کرده (متن خام، فقط برای نمایش به مدیر در '
                   '«تنظیمات دسترسی»؛ تا وقتی خودِ کاربر رمزش را عوض نکرده معتبر است — با هر بازیابی خودکار '
                   'رمز توسط کاربر خالی می‌شود).'
    )

    def __str__(self):
        return f"{self.get_full_name()} ({self.role})"

    @property
    def average_rating(self):
        from django.db.models import Avg
        result = self.assigned_classes.filter(is_completed=True, satisfaction__isnull=False).aggregate(Avg('satisfaction'))
        return round(result['satisfaction__avg'] or 0, 1)


class AppearanceSettings(models.Model):
    """تنظیمات ظاهری مشترک سامانه؛ فقط یک رکورد برای کل پنل نگه‌داری می‌شود."""
    key = models.CharField(max_length=32, unique=True, default='default')
    settings = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='appearance_updates')

    @classmethod
    def get_current(cls):
        obj, _ = cls.objects.get_or_create(key='default')
        return obj

    def __str__(self):
        return 'تنظیمات ظاهر سامانه'


class AttendanceAccessSettings(models.Model):
    """
    سوییچ سراسریِ مدیر (از «تنظیمات دسترسی»): دکمه‌ی ثبت حضور و غیاب با QR در اپ موبایل
    برای کارمندان/کارشناسان اداری و برای استادها به‌صورت جداگانه قابل مخفی/غیرفعال‌کردن است.
    غیرفعال‌کردن هم دکمه را در اپ مخفی می‌کند (سمت فرانت) و هم واقعاً endpoint ثبت را در
    بک‌اند مسدود می‌کند (نه فقط ظاهری) — طبق همان قاعده‌ای که در OfficeQrAttendanceView و
    TeacherQrAttendanceView چک می‌شود.
    """
    key = models.CharField(max_length=32, unique=True, default='default')
    office_attendance_enabled = models.BooleanField(default=True, help_text='ثبت ورود/خروج با QR برای کارمندان و کارشناسان اداری در اپ')
    teacher_attendance_enabled = models.BooleanField(default=True, help_text='ثبت حضور با QR برای استادها در اپ')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='attendance_access_updates')

    @classmethod
    def get_current(cls):
        obj, _ = cls.objects.get_or_create(key='default')
        return obj

    def __str__(self):
        return 'تنظیمات دسترسی ثبت حضور و غیاب با QR'


class AppAccessSettings(models.Model):
    """
    کلید خاموش/روشن سراسریِ مدیر برای کل اپ موبایل — جداگانه برای هرکدام از سه سطح:
    اپ استاد (teacher/evaluator)، اپ دانش‌آموز (student)، اپ اداری (office/employee).
    غیرفعال‌کردن هرکدام، هم جلوی ورود (لاگین) کاربران آن سطح را در همان لحظه می‌گیرد
    (در TrackedTokenObtainPairSerializer چک می‌شود) و هم کاربرانی که از قبل لاگین بودند،
    با باز کردن مجدد اپ (صفحه‌ی خانه) بیرون انداخته می‌شوند. نقش مدیر هرگز مسدود نمی‌شود.
    """
    key = models.CharField(max_length=32, unique=True, default='default')
    teacher_app_enabled = models.BooleanField(default=True, help_text='اپ استاد (teacher و evaluator)')
    student_app_enabled = models.BooleanField(default=True, help_text='اپ دانش‌آموز')
    office_app_enabled = models.BooleanField(default=True, help_text='اپ اداری (office و employee)')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='app_access_updates')

    @classmethod
    def get_current(cls):
        obj, _ = cls.objects.get_or_create(key='default')
        return obj

    @classmethod
    def is_role_enabled(cls, role):
        obj = cls.get_current()
        if role == 'admin':
            return True
        if role in ('teacher', 'evaluator'):
            return obj.teacher_app_enabled
        if role == 'student':
            return obj.student_app_enabled
        if role in ('office', 'employee'):
            return obj.office_app_enabled
        return True

    def __str__(self):
        return 'تنظیمات فعال/غیرفعال‌بودن اپ (استاد/دانش‌آموز/اداری)'


class MobileMenuVisibility(models.Model):
    """
    تیک قابل‌مشاهده/غیرقابل‌مشاهده برای تک‌تکِ دکمه‌های منوی صفحه‌ی خانه‌ی اپ موبایل —
    جداگانه برای اپ اداری/استاد/دانش‌آموز. فقط ظاهری است (مخفی‌کردن دکمه)، مثل سوییچ‌های
    QR بالا endpoint را در بک‌اند نمی‌بندد. کلیدها به فرم "group:route" هستند
    (مثلاً "office:office-debtors")، در accounts/mobile_menus.py تعریف شده‌اند.
    """
    key = models.CharField(max_length=32, unique=True, default='default')
    hidden_keys = models.JSONField(default=list, blank=True, help_text='لیست کلیدهای دکمه‌هایی که باید مخفی شوند')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='mobile_menu_visibility_updates')

    @classmethod
    def get_current(cls):
        obj, _ = cls.objects.get_or_create(key='default')
        return obj

    def __str__(self):
        return 'تنظیمات نمایش منوهای اپ موبایل'


class PriceSetting(models.Model):
    one_hour_price = models.PositiveIntegerField(default=400000)
    one_half_hour_price = models.PositiveIntegerField(default=550000)
    # خواسته: قیمت خصوصی چند نفره — سهم هرنفر وقتی کلاس خصوصی دقیقاً ۲ نفره یا ۳نفر‌به‌بالا باشد
    # (با کلاس خصوصی تک‌نفره‌ی معمولی که همان one_hour_price/one_half_hour_price بالا را دارد فرق می‌کند)
    two_person_one_hour_price = models.PositiveIntegerField(default=400000, help_text='سهم هرنفر — کلاس خصوصی دقیقاً ۲نفره، یک‌ساعته')
    two_person_one_half_hour_price = models.PositiveIntegerField(default=550000, help_text='سهم هرنفر — کلاس خصوصی دقیقاً ۲نفره، یک‌ونیم‌ساعته')
    three_plus_person_one_hour_price = models.PositiveIntegerField(default=400000, help_text='سهم هرنفر — کلاس خصوصی ۳نفر و بیشتر، یک‌ساعته')
    three_plus_person_one_half_hour_price = models.PositiveIntegerField(default=550000, help_text='سهم هرنفر — کلاس خصوصی ۳نفر و بیشتر، یک‌ونیم‌ساعته')
    teacher_share_percent = models.PositiveIntegerField(default=70)
    school_share_percent = models.PositiveIntegerField(default=30)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    def __str__(self):
        return f"تنظیمات قیمت (آپدیت: {self.updated_at})"


class ClassRequest(models.Model):

    class Status(models.TextChoices):
        PENDING = 'pending', 'در انتظار تایید'
        REFERRED = 'referred', 'ارجاع‌شده به استاد'
        CONFIRMED = 'confirmed', 'تایید نهایی - منتظر برگزاری'
        COMPLETED = 'completed', 'مختومه'
        REJECTED = 'rejected', 'رد شده'
        CANCELLED = 'cancelled', 'کنسل شده'

    class PaymentStatus(models.TextChoices):
        UNPAID = 'unpaid', 'پرداخت نشده'
        PAID = 'paid', 'پرداخت شده'
        PENDING = 'pending', 'در انتظار تایید'

    class PaymentMethod(models.TextChoices):
        CASH = 'cash', 'نقدی'
        CARD_TO_CARD = 'card_to_card', 'کارت به کارت'
        POS = 'pos', 'پوز'

    class SessionDuration(models.TextChoices):
        ONE_HOUR = '1', 'یک ساعت'
        ONE_HALF = '1.5', 'یک و نیم ساعت'

    class ClassType(models.TextChoices):
        PRIVATE = 'private', 'خصوصی'
        MAKEUP = 'makeup', 'جبرانی'
        OTHER = 'other', 'سایر'

    # حذف دانش‌آموز سوابق خصوصی/جبرانی را پاک نمی‌کند؛ به پروندهٔ بایگانی‌شده منتقل می‌شوند (accounts/archive.py)
    student = models.ForeignKey(User, on_delete=keep_as_archived_student, related_name='requests', limit_choices_to={'role': 'student'})
    teacher = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_classes', limit_choices_to={'role__in': User.TEACHER_LIKE_ROLES})
    assigned_teachers = models.ManyToManyField(User, blank=True, related_name='referred_classes', limit_choices_to={'role__in': User.TEACHER_LIKE_ROLES})
    accepted_teachers = models.ManyToManyField(User, blank=True, related_name='accepted_classes', limit_choices_to={'role__in': User.TEACHER_LIKE_ROLES})
    class_type = models.CharField(max_length=10, choices=ClassType.choices, default=ClassType.PRIVATE)
    custom_class_type = models.CharField(max_length=100, blank=True)
    # خواسته: کلاس خصوصی چند نفره — چند ClassRequest که با هم ثبت شده‌اند (هرکدام برای یک نفر)
    # با یک کلید مشترک به هم مرتبط می‌شوند تا در لیست کلاس‌ها به‌صورت یک ردیف با چند اسم نشان داده شوند.
    group_key = models.CharField(max_length=40, blank=True, db_index=True, help_text='برای کلاس خصوصی چند نفره — همه‌ی اعضای یک کلاس مشترک، این مقدار را یکسان دارند')
    # خواسته: تعداد کل نفراتِ همین کلاس خصوصی چند نفره (شامل خودش) — برای انتخاب سهم قیمتِ درست
    # (۱=تک‌نفره‌ی معمولی، ۲=دونفره، ۳به‌بالا=گروهی) از سمت فرانت‌اند فرستاده می‌شود، چون در لحظه‌ی
    # ثبتِ اولین نفرِ گروه، بقیه‌ی اعضا هنوز در دیتابیس ساخته نشده‌اند و شمارش مستقیم امکان‌پذیر نیست.
    group_size = models.PositiveSmallIntegerField(default=1)
    is_online = models.BooleanField(default=False, help_text='کلاس آنلاین است — دقیقاً همان شرایط کلاس‌های آنلاین ترمیک را دارد؛ بعد از تایید نهایی، لینک به اپ استاد و دانش‌آموز نمایش داده می‌شود')
    meeting_link = models.URLField(max_length=500, blank=True)
    language_level = models.CharField(max_length=50)
    proposed_time = models.CharField(max_length=100, blank=True)
    suggested_teacher_name = models.CharField(max_length=150, blank=True)
    class_date = models.DateTimeField(null=True, blank=True)
    class_date_approved = models.BooleanField(default=False)
    # خواسته: برای کلاس‌های «تایید نهایی شده» دو دکمه‌ی یک‌بارمصرف — هماهنگی با استاد و با
    # دانش‌آموز درباره‌ی زمان برگزاری؛ تا وقتی False است برچسب قرمز نشان داده می‌شود.
    teacher_coordinated = models.BooleanField(default=False)
    student_coordinated = models.BooleanField(default=False)
    # وضعیت پایدار فلوچارت فرایند کلاس از تخصیص استاد تا اتمام جلسات
    workflow_stage = models.PositiveSmallIntegerField(default=1)
    # آخرین زمان ارجاع نهایی کلاس به استاد؛ برای مرتب‌سازی تب تأیید نهایی
    teacher_assigned_at = models.DateTimeField(null=True, blank=True)
    teacher_proposed_at = models.DateTimeField(null=True, blank=True)
    student_time_confirmed = models.BooleanField(default=False)
    student_time_rejected = models.BooleanField(default=False)
    stage1_notes = models.TextField(blank=True)
    stage2_notes = models.TextField(blank=True)
    stage3_notes = models.TextField(blank=True)
    stage4_notes = models.TextField(blank=True)
    # خواسته: دکمه‌ی «تغییر اولویت» (بردن به بالای صفِ خودش) و دکمه‌ی «انتقال به انتهای صف»
    # (پایین‌تر از همه، حتی پرداخت‌نشده‌ها) برای درخواست‌های در انتظار.
    manual_priority = models.IntegerField(null=True, blank=True)
    force_last = models.BooleanField(default=False)
    # خواسته: دکمه‌ای که وقتی با فرد تماس گرفته شد ولی پاسخگو نبود، زده می‌شود — برچسب زرد.
    contact_no_answer = models.BooleanField(default=False)
    # درخواست خصوصی/جبرانیِ فوری — برای اولویت صف و نمایش متمایز.
    is_urgent = models.BooleanField(default=False, db_index=True)
    session_duration = models.CharField(max_length=5, choices=SessionDuration.choices, default=SessionDuration.ONE_HALF)
    session_count = models.PositiveIntegerField(default=1)
    total_price = models.PositiveIntegerField(default=0)
    teacher_share = models.PositiveIntegerField(default=0)
    school_share = models.PositiveIntegerField(default=0)
    teacher_payment_status = models.BooleanField(default=False)
    teacher_payment_date = models.DateTimeField(null=True, blank=True)
    teacher_payment_amount = models.PositiveIntegerField(default=0)
    receipt = models.ImageField(upload_to='receipts/', null=True, blank=True)
    amount = models.PositiveIntegerField(default=0)
    payment_status = models.CharField(max_length=10, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID)
    # خواسته: وقتی هزینه‌ی کلاس خصوصی/جبرانی پرداخت‌شده ثبت می‌شود — نوع پرداخت، شماره‌ی
    # پیگیری/مرجع، و لحظه‌ی دقیق پرداخت هم ثبت شود.
    payment_method = models.CharField(max_length=20, choices=PaymentMethod.choices, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    payment_confirmed_at = models.DateTimeField(null=True, blank=True)
    # ثبت حسابداری استرداد وجه؛ پرداخت اصلی حفظ می‌شود و استرداد جداگانه بایگانی می‌شود.
    is_refunded = models.BooleanField(default=False)
    refund_amount = models.PositiveIntegerField(default=0)
    refund_date = models.DateTimeField(null=True, blank=True)
    refund_reference = models.CharField(max_length=100, blank=True)
    refund_note = models.TextField(blank=True)
    refund_recorded_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='recorded_class_refunds')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    notes = models.TextField(blank=True)
    # خواسته: وقتی این درخواست خودکار از نتیجه‌ی «تعیین سطح» (نیاز به خصوصی/جبرانی) ساخته شده،
    # برای نمایش برچسب «ورود اطلاعات از تعیین سطح» در لیست درخواست‌های کلاس.
    source_level_test = models.ForeignKey(
        'level_tests.LevelTest', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='auto_created_class_requests',
    )
    # هشدار دائمیِ کلاس خصوصیِ ساخته‌شده از گزارش رعایت‌نشدن توالی سطوح؛
    # جزئیات به‌صورت JSON ذخیره می‌شود تا پس از پرداخت/تغییر وضعیت هم کامل بماند.
    sequence_warning = models.BooleanField(default=False, db_index=True)
    sequence_warning_details = models.JSONField(default=dict, blank=True)
    is_completed = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True, blank=True)
    satisfaction = models.IntegerField(null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    satisfaction_text = models.TextField(blank=True)
    satisfaction_approved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def created_at_jalali(self):
        """تاریخ و ساعت ثبت به شمسی، برای نمایش در پنل/اپ"""
        if not self.created_at:
            return None
        local_dt = timezone.localtime(self.created_at)
        return jdatetime.datetime.fromgregorian(datetime=local_dt).strftime('%Y/%m/%d - %H:%M')

    @property
    def completed_at_jalali(self):
        """تاریخ و ساعت اتمام کلاس به شمسی"""
        if not self.completed_at:
            return None
        local_dt = timezone.localtime(self.completed_at)
        return jdatetime.datetime.fromgregorian(datetime=local_dt).strftime('%Y/%m/%d - %H:%M')

    @property
    def class_date_jalali(self):
        """تاریخ و ساعت برگزاری کلاس به شمسی"""
        if not self.class_date:
            return None
        local_dt = timezone.localtime(self.class_date)
        return jdatetime.datetime.fromgregorian(datetime=local_dt).strftime('%Y/%m/%d - %H:%M')
    @property
    def teacher_proposed_at_jalali(self):
        if not self.teacher_proposed_at:
            return None
        local_dt = timezone.localtime(self.teacher_proposed_at)
        return jdatetime.datetime.fromgregorian(datetime=local_dt).strftime('%Y/%m/%d - %H:%M')

    # خواسته: در کلاس‌های چند جلسه‌ای، وقتی جلسه‌ای (از جلسه‌ی ۲ به بعد) کنسل می‌شود،
    # سهم استاد/مدرسه باید فقط بر اساسِ جلساتِ باقی‌مانده (نه تعداد اولیه) حساب شود؛
    # قیمتِ هر جلسه ثابت است (total_price اولیه تقسیم بر تعداد اولیه‌ی جلسات)، پس این
    # محاسبه صرفاً نسبت به همان مبلغِ اولیه‌ی «از ابتدا ست‌شده» کم می‌شود، بدون این‌که
    # session_count/total_price/teacher_share/school_share (که مبنای همان کلاس با تمام
    # جلسات از ابتدا هستند) تغییر کنند — تا بشود اختلاف را با آن مقدار اولیه مقایسه کرد.
    @property
    def cancelled_session_count(self):
        prefetched = getattr(self, '_prefetched_objects_cache', {}).get('sessions')
        if prefetched is not None:  # در لیست‌ها جلسات یک‌جا خوانده شده‌اند؛ کوئری اضافه نزن
            return sum(1 for session in prefetched if session.is_cancelled)
        return self.sessions.filter(is_cancelled=True).count()

    @property
    def active_session_count(self):
        return max(self.session_count - self.cancelled_session_count, 0)

    @property
    def price_per_session(self):
        return int(self.total_price / self.session_count) if self.session_count else 0

    @property
    def effective_total_price(self):
        if not self.session_count:
            return self.total_price
        return int(self.total_price * self.active_session_count / self.session_count)

    @property
    def effective_teacher_share(self):
        if not self.session_count:
            return self.teacher_share
        return int(self.teacher_share * self.active_session_count / self.session_count)

    @property
    def effective_school_share(self):
        if not self.session_count:
            return self.school_share
        return int(self.school_share * self.active_session_count / self.session_count)

    @property
    def teacher_share_difference_from_original(self):
        """چقدر سهم استاد نسبت به کلاسی که از ابتدا با همین تعداد جلسه (بدون کنسلی) ست شده بود کمتر شده"""
        return self.teacher_share - self.effective_teacher_share

    @property
    def total_price_difference_from_original(self):
        return self.total_price - self.effective_total_price

    @property
    def payment_confirmed_at_jalali(self):
        """تاریخ و ساعت پرداخت به شمسی"""
        if not self.payment_confirmed_at:
            return None
        local_dt = timezone.localtime(self.payment_confirmed_at)
        return jdatetime.datetime.fromgregorian(datetime=local_dt).strftime('%Y/%m/%d - %H:%M')

    @property
    def refund_date_jalali(self):
        if not self.refund_date:
            return None
        local_dt = timezone.localtime(self.refund_date)
        return jdatetime.datetime.fromgregorian(datetime=local_dt).strftime('%Y/%m/%d - %H:%M')

    def save(self, *args, **kwargs):
        if self.class_type in ['makeup', 'other']:
            self.total_price = 0
            self.teacher_share = 0
            self.school_share = 0
        else:
            # فقط ستون‌های قدیمی را در fallback بخوان؛ این باعث می‌شود ثبت کلاس
            # خصوصی در زمان ناقص‌بودن تنظیمات قیمت یا قبل از اجرای migration جدید
            # با خطای داخلی HTML متوقف نشود.
            try:
                price_setting = PriceSetting.objects.latest('updated_at')
            except Exception:
                try:
                    price_setting = PriceSetting.objects.values(
                        'one_hour_price', 'one_half_hour_price',
                        'teacher_share_percent', 'school_share_percent',
                    ).latest('updated_at')
                except Exception:
                    price_setting = None
            def setting_value(name, default):
                if isinstance(price_setting, dict):
                    return price_setting.get(name, default)
                return getattr(price_setting, name, default) if price_setting else default
            # خواسته: قیمت خصوصی چند نفره — سهم هرنفر بسته به تعداد کل نفراتِ همین کلاس مشترک
            # (۲نفره یا ۳نفر‌به‌بالا) با کلاس خصوصی تک‌نفره‌ی معمولی فرق دارد.
            group_size = self.group_size or 1
            if group_size >= 3:
                one_hour_field, one_half_field = 'three_plus_person_one_hour_price', 'three_plus_person_one_half_hour_price'
                default_one_hour, default_one_half = 400000, 550000
            elif group_size == 2:
                one_hour_field, one_half_field = 'two_person_one_hour_price', 'two_person_one_half_hour_price'
                default_one_hour, default_one_half = 400000, 550000
            else:
                one_hour_field, one_half_field = 'one_hour_price', 'one_half_hour_price'
                default_one_hour, default_one_half = 400000, 550000
            if self.session_duration == '1':
                price_per_session = setting_value(one_hour_field, default_one_hour)
            else:
                price_per_session = setting_value(one_half_field, default_one_half)
            teacher_percent = setting_value('teacher_share_percent', 70)
            school_percent = setting_value('school_share_percent', 30)
            self.total_price = price_per_session * self.session_count
            self.teacher_share = int(self.total_price * teacher_percent / 100)
            self.school_share = int(self.total_price * school_percent / 100)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.student} - {self.language_level} ({self.status})"


class OTPCode(models.Model):

    class Purpose(models.TextChoices):
        RESET_PASSWORD = 'reset', 'فراموشی رمز'

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='otp_codes')
    code = models.CharField(max_length=6)
    purpose = models.CharField(max_length=10, choices=Purpose.choices, default=Purpose.RESET_PASSWORD)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user} - {self.code} ({self.purpose})"


class MenuPermission(models.Model):
    """
    تنظیمات دسترسی — دسترسی هر منوی پنل ادمین برای نقش‌های «کارمند»، «کارشناس اداری»،
    و «کارشناس آموزش» توسط مدیر از صفحه‌ی «تنظیمات دسترسی» قابل تعیین است. نقش «مدیر»
    همیشه به همه‌چیز دسترسی کامل دارد و اینجا مدیریت نمی‌شود.
    فقط رکوردهایی که مدیر صراحتاً override کرده اینجا ذخیره می‌شوند؛ برای بقیه‌ی
    ترکیب‌های (نقش، منو) که رکوردی ندارند، از accounts.menu_permissions.DEFAULT_PERMISSIONS
    استفاده می‌شود (تا رفتار فعلیِ سیستم بدون نیاز به تنظیم دستیِ همه‌چیز حفظ شود).
    """
    role = models.CharField(max_length=15, choices=[(r, r) for r in User.MENU_CONFIGURABLE_ROLES])
    menu_key = models.CharField(max_length=40)
    enabled = models.BooleanField(default=False, help_text='دیدن این منو (نمایش لینک + امکان باز کردن صفحه)')
    can_edit = models.BooleanField(default=False, help_text='انجام کارهای این صفحه (ثبت/ویرایش/حذف) — نه فقط دیدن')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['role', 'menu_key'], name='unique_role_menu_permission'),
        ]

    def __str__(self):
        return f"{self.role} / {self.menu_key} = {self.enabled}"


class DailyActivity(models.Model):
    """
    خواسته: مدت زمان حضور در سایت هر کاربر، در هر روز — با پینگ دوره‌ای از فرانت‌اند
    (هر یک دقیقه، فقط وقتی تب باز و در حال دیدن است) به‌روزرسانی می‌شود.
    """
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='daily_activities')
    date = models.DateField()
    total_seconds = models.PositiveIntegerField(default=0)
    last_ping_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'date'], name='unique_user_daily_activity'),
        ]

    def __str__(self):
        return f"{self.user} — {self.date} — {self.total_seconds}s"


class FormArchive(models.Model):
    """بایگانی مشترک فرم‌های تعهد و استرداد، همراه با تصویر فرم امضاشده."""

    class DocumentType(models.TextChoices):
        DISCIPLINARY = 'disciplinary', 'تعهد انضباطی'
        REFUND = 'refund', 'استرداد'
        CERTIFICATE = 'certificate', 'گواهی اشتغال به تحصیل'
        EMPLOYEE_CERTIFICATE = 'employee_certificate', 'گواهی اشتغال به کار کارکنان'
        LATE = 'late', 'فرم تأخیر'
        EARLY_LEAVE = 'early_leave', 'فرم تعجیل'

    document_type = models.CharField(max_length=20, choices=DocumentType.choices)
    number = models.CharField(max_length=32)
    data = models.JSONField(default=dict, blank=True)
    signed_image = models.ImageField(upload_to='form_archives/%Y/%m/', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='form_archives')

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(fields=['document_type', 'number'], name='uniq_form_archive_type_number'),
        ]

    def __str__(self):
        return f'{self.get_document_type_display()} شماره {self.number}'

    def delete(self, *args, **kwargs):
        if self.signed_image:
            self.signed_image.delete(save=False)
        return super().delete(*args, **kwargs)


class UserHotkeySetting(models.Model):
    """کلیدهای میانبر صفحه‌کلید هر کاربر + روشن/خاموش بودن هشدار کوتاه هنگام استفاده.
    روی سرور ذخیره می‌شود تا همیشگی بماند و در همهٔ سیستم‌ها/مرورگرهای همان کاربر یکسان باشد."""
    user = models.OneToOneField('accounts.User', on_delete=models.CASCADE, related_name='hotkey_setting')
    hotkeys = models.JSONField(default=list, blank=True)
    toast_enabled = models.BooleanField(default=True)
    sound_enabled = models.BooleanField(default=True)
    daily_task_settings = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'میانبرهای {self.user_id}'


class IdentityContent(models.Model):
    """متن‌های ویرایش‌شدهٔ «شناسنامهٔ برنامه» (فقط یک رکورد). meta/sections خالی یعنی متن پیش‌فرضِ داخل برنامه؛
    descriptions توضیح دستی مدل/View/فایل‌ها با کلیدهایی مثل model:app.Name، view:app.Name، file:مسیر."""
    meta = models.JSONField(default=dict, blank=True)
    sections = models.JSONField(null=True, blank=True)
    descriptions = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    def __str__(self):
        return 'محتوای شناسنامه'


class SettlementRecord(models.Model):
    """فرم تسویه‌حساب کتبی پایان قرارداد (استاد/کارمند) و بایگانی نسخهٔ امضاشده."""

    class Kind(models.TextChoices):
        EMPLOYEE = 'employee', 'کارمند (اداری)'
        TEACHER = 'teacher', 'استاد (مدرس)'

    kind = models.CharField(max_length=10, choices=Kind.choices)
    number = models.CharField(max_length=40, unique=True)
    settle_date_jalali = models.CharField(max_length=10)
    user = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    person_name = models.CharField(max_length=200)
    father_name = models.CharField(max_length=150, blank=True, default='')
    national_code = models.CharField(max_length=20, blank=True, default='')
    contract_id_ref = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    contract_number = models.CharField(max_length=40, blank=True, default='')
    data = models.JSONField(blank=True, default=dict)
    signed_file = models.FileField(upload_to='settlements/%Y/%m/', null=True, blank=True)
    signed_uploaded_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.number} — {self.person_name}'
