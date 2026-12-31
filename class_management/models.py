from django.db import models
from django.conf import settings
from django.utils import timezone
from decimal import Decimal, ROUND_CEILING
import jdatetime
from accounts.archive import keep_current_term_records
from level_tests.levels import get_all_level_choices
from level_tests.models import LevelTest


import re
import uuid


# تشخیص خودکار گروه سنی از روی خودِ کد سطح — چون هر سطح فقط متعلق به یک گروه سنی است:
# کودک: e1..e5 / i1..i5   |   نوجوان: preteen, teen1..teen15   |   بزرگسال: کدهای عددی ۱۰۱ تا ۶۰۶
# قبلاً گروه سنی از روی آخرین آزمون تعیین‌سطح دانش‌آموز حدس زده می‌شد که باعث خطای
# «شهریه‌ای تعریف نشده» می‌شد (چون ممکن بود آزمونی برای دانش‌آموز ثبت نشده باشد).
def infer_age_group_from_level(level):
    """
    گروه سنیِ یک سطح را برمی‌گرداند — مستقیم از جدول مرجع StandardLevel (اپ level_tests)،
    نه با حدسِ الگوی رشته. این یعنی هر سطحی که از بخش «تعریف سطوح استاندارد» اضافه بشه
    (even با شکل غیرمعمول)، همه‌جا بلافاصله و درست شناسایی می‌شه.
    """
    if not level:
        return ''
    from level_tests.models import StandardLevel
    lvl = str(level).strip()
    match = StandardLevel.objects.filter(code__iexact=lvl).first()
    return match.age_group if match else ''


def _jalali(dt):
    if not dt:
        return None
    local_dt = timezone.localtime(dt)
    return jdatetime.datetime.fromgregorian(datetime=local_dt).strftime('%Y/%m/%d - %H:%M')


MORNING_TIME_SLOTS = ['08:00-09:30', '09:45-11:15', '11:30-13:00']
EVENING_TIME_SLOTS = ['15:45-17:15', '17:30-19:00', '19:00-20:30']
EVENING_LATE_TIME_SLOTS = ['17:30-19:00', '19:00-20:30']  # برای زبان‌آموزان چرخشی — بعد از ۱۷:۳۰
# ساعت‌های واقعی روزهای زوج/فرد (سه روز در هفته) — بدون ۰۸:۰۰-۰۹:۳۰ که فقط برای پنجشنبه‌صبح است
THREE_DAY_TIME_SLOTS = ['09:45-11:15', '11:30-13:00', '15:45-17:15', '17:30-19:00', '19:00-20:30']
THURSDAY_MORNING_SLOT = '08:00-13:00'
THURSDAY_EVENING_SLOT = '13:00-17:30'
FRIDAY_SLOT = '08:30-13:15'  # منسوخ — فقط برای کلاس‌های قدیمی با day_type='friday' نگه داشته شده
# تایم‌های استاندارد جدید جمعه — مثل پنجشنبه، به صبح و عصر تفکیک شده‌اند
FRIDAY_MORNING_SLOT = '08:30-13:15'  # همان ساعتِ واقعیِ «جمعه» قدیمی — کلاس‌های واقعیِ موجود دقیقاً همین ساعت را دارند
FRIDAY_EVENING_SLOT = '13:15-18:00'  # ساعتِ جدید و مستقل جمعه عصر — بلافاصله بعد از پایان جمعه صبح

# بازه‌های مجاز برای ثبت ساب/غیبت/جبرانیِ کلاس‌های یک‌روزه.
# خودِ ClassSlot بازهٔ کلی روز را نگه می‌دارد، اما هر رویداد جلسه‌ای بازهٔ واقعی همان جلسه را ثبت می‌کند.
THURSDAY_MORNING_EVENT_SLOTS = ['08:00-13:00', '08:00-09:30', '09:45-11:15', '11:30-13:00']
THURSDAY_EVENING_EVENT_SLOTS = ['13:00-17:30', '13:00-14:15', '14:30-15:45', '16:00-17:30']
FRIDAY_EVENT_SLOTS = ['08:30-13:15']  # منسوخ — برای کلاس‌های قدیمی day_type='friday'
FRIDAY_MORNING_EVENT_SLOTS = ['08:30-13:15']
FRIDAY_EVENING_EVENT_SLOTS = ['13:15-18:00']

ALL_STANDARD_TIME_SLOTS = MORNING_TIME_SLOTS + EVENING_TIME_SLOTS + [
    THURSDAY_MORNING_SLOT, THURSDAY_EVENING_SLOT, FRIDAY_SLOT, FRIDAY_MORNING_SLOT, FRIDAY_EVENING_SLOT,
]


class Term(models.Model):
    """
    ترم تحصیلی — هر سال شمسی معمولاً ۸ ترم دارد. با تعریف هر ترم (سال + شماره‌ترم ۱ تا ۸ +
    بازه‌ی تاریخ شروع/پایان)، کلاس‌های فیزیکی که با «ساخت کلاس فیزیکی» ساخته می‌شوند به همان
    ترم وصل می‌شوند — یعنی هر ترم مجموعه‌ی کامل و مستقل خودش از کلاس‌ها را دارد (خواسته‌ی
    «انتخاب ترم» در بخش مدیریت کلاس‌ها).
    """
    year = models.PositiveIntegerField(help_text='سال شمسی، مثلاً ۱۴۰۵')
    term_number = models.PositiveSmallIntegerField(help_text='شماره‌ی ترم، از ۱ تا ۸')
    start_date = models.DateField(help_text='تاریخ شروع ترم (میلادی ذخیره می‌شود؛ در پنل به‌صورت شمسی وارد/نمایش می‌شود)')
    end_date = models.DateField(help_text='تاریخ پایان ترم (میلادی ذخیره می‌شود؛ در پنل به‌صورت شمسی وارد/نمایش می‌شود)')
    pre_registration_start = models.DateField(
        null=True, blank=True,
        help_text='تاریخ شروع پیش‌ثبت‌نام این ترم؛ از همین تاریخ و به‌مدت یک هفته، این ترم «ترم جاری» حساب می‌شود (معیار اصلی انتخاب ترم)',
    )
    pre_registration_tuition = models.PositiveIntegerField(
        default=0, help_text='شهریهٔ هر نفر در بازهٔ پیش‌ثبت‌نام (تومان)',
    )
    regular_tuition = models.PositiveIntegerField(
        default=0, help_text='شهریهٔ هر نفر خارج از بازهٔ پیش‌ثبت‌نام (تومان)',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    missed_exam_archived_at = models.DateTimeField(null=True, blank=True, help_text='زمان انتقال خودکار فهرست آزمون‌نداده‌ها به بایگانی پس از ثبت نتیجهٔ تماس همهٔ ردیف‌ها')

    PRE_REGISTRATION_DAYS = 7

    class Meta:
        ordering = ['-year', 'term_number']
        constraints = [
            models.UniqueConstraint(fields=['year', 'term_number'], name='unique_term_per_year')
        ]

    @property
    def pre_registration_end(self):
        if not self.pre_registration_start:
            return None
        from datetime import timedelta
        return self.pre_registration_start + timedelta(days=self.PRE_REGISTRATION_DAYS - 1)

    @property
    def pre_registration_start_jalali(self):
        if not self.pre_registration_start:
            return None
        return jdatetime.date.fromgregorian(date=self.pre_registration_start).strftime('%Y/%m/%d')

    @property
    def pre_registration_end_jalali(self):
        end = self.pre_registration_end
        return jdatetime.date.fromgregorian(date=end).strftime('%Y/%m/%d') if end else None

    def in_pre_registration(self, today):
        return bool(self.pre_registration_start and self.pre_registration_start <= today <= self.pre_registration_end)

    def tuition_for_registration(self, registered_on=None):
        """Return the tariff configured for this term on the registration date."""
        registered_on = registered_on or timezone.localdate()
        return int(self.pre_registration_tuition or 0) if self.in_pre_registration(registered_on) else int(self.regular_tuition or 0)

    @property
    def start_date_jalali(self):
        if not self.start_date:
            return None
        return jdatetime.date.fromgregorian(date=self.start_date).strftime('%Y/%m/%d')

    @property
    def end_date_jalali(self):
        if not self.end_date:
            return None
        return jdatetime.date.fromgregorian(date=self.end_date).strftime('%Y/%m/%d')

    @property
    def title(self):
        return f"ترم {self.term_number} سال {self.year}"

    def __str__(self):
        return self.title


class GraduateSafirArchiveFolder(models.Model):
    """پوشه‌های تودرتوی آرشیو فارغ‌التحصیلان، به تفکیک ترم و نوع بایگانی."""
    FOLDER_TYPES = [('safir', 'فرم استاندارد سفیر'), ('not_eligible', 'عدم احراز شرایط')]
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='graduate_safir_archive_folders')
    folder_type = models.CharField(max_length=20, choices=FOLDER_TYPES, default='safir')
    name = models.CharField(max_length=120)
    parent = models.ForeignKey(
        'self', on_delete=models.CASCADE, null=True, blank=True, related_name='children',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name', 'id']
        constraints = [
            models.UniqueConstraint(fields=['term', 'folder_type', 'parent', 'name'], name='unique_graduate_archive_folder_name_by_type'),
        ]

    def __str__(self):
        return self.name


class GraduateSafirArchive(models.Model):
    """فایل تجمیعی هر پوشهٔ فرم سفیر؛ ردیف‌های تازه به همان پوشه و فایل افزوده می‌شوند."""
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='graduate_safir_archives')
    term_title = models.CharField(max_length=200, blank=True)
    filename = models.CharField(max_length=300)
    row_count = models.PositiveIntegerField(default=0)
    rows = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_to_center = models.BooleanField(default=False)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    folder = models.ForeignKey(
        GraduateSafirArchiveFolder, on_delete=models.SET_NULL, null=True, blank=True, related_name='archives',
    )

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return self.filename


class GraduatedStudentClassSelection(models.Model):
    """ثبت کلاس‌های انتخاب‌شده در نسخهٔ پیشین؛ برای سازگاری migration نگه‌داری می‌شود."""
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='graduated_student_class_selections')
    class_slot = models.ForeignKey('ClassSlot', on_delete=models.CASCADE, related_name='graduated_student_class_selections')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['term', 'class_slot'], name='unique_graduate_class_selection')
        ]


class GraduatedStudentInfo(models.Model):
    """اطلاعات فارغ‌التحصیلیِ واردشده در پنل؛ روی سرور و به تفکیک ترم نگه‌داری می‌شود."""
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='graduated_student_records')
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='graduated_student_records', limit_choices_to={'role': 'student'},
    )
    record_key = models.CharField(max_length=100)
    manual = models.BooleanField(default=False)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    full_name_en = models.CharField(max_length=200, blank=True)
    national_code = models.CharField(max_length=32, blank=True)
    phone = models.CharField(max_length=32, blank=True)
    level = models.CharField(max_length=80, blank=True)
    teacher = models.CharField(max_length=200, blank=True)
    email = models.EmailField(blank=True)
    gender = models.CharField(max_length=20, blank=True)
    age_group = models.CharField(max_length=20, blank=True)
    next_term = models.BooleanField(default=False)
    graduation_date = models.DateField(null=True, blank=True)
    previous_term_grade_1 = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    previous_term_grade_2 = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    previous_term_grade_3 = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    average_grade = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    sent_to_center = models.BooleanField(default=False)
    excluded = models.BooleanField(default=False)
    not_eligible = models.BooleanField(default=False)
    not_eligible_archived = models.BooleanField(default=False)
    not_eligible_folder = models.ForeignKey(
        GraduateSafirArchiveFolder, on_delete=models.SET_NULL, null=True, blank=True, related_name='not_eligible_records',
    )
    archive = models.ForeignKey(
        GraduateSafirArchive, on_delete=models.SET_NULL, null=True, blank=True, related_name='records',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['last_name', 'first_name', 'id']
        constraints = [
            models.UniqueConstraint(fields=['term', 'record_key'], name='unique_graduate_record_per_term_key'),
        ]

    def save(self, *args, **kwargs):
        grades = [value for value in (
            self.previous_term_grade_1, self.previous_term_grade_2, self.previous_term_grade_3,
        ) if value is not None]
        # با وجود یک یا دو نمره هم میانگینِ نمره‌های ثبت‌شده محاسبه می‌شود.
        # اگر هیچ نمره‌ای نباشد، average_grade مستقل (واردشده در فرم دستی) حفظ می‌شود.
        if grades:
            self.average_grade = (sum(grades) / len(grades)).to_integral_value(rounding=ROUND_CEILING)
        super().save(*args, **kwargs)


class TermSetting(models.Model):
    """تنظیم سراسری (تک‌ردیفی) ترم جاری.

    force_latest_term برای سازگاری با تنظیمات قدیمی نگهداری می‌شود؛ انتخاب پیش‌فرض ترم
    همیشه بر پایهٔ تاریخ شروع واقعی است و این گزینه آن را جلو نمی‌اندازد.
    """
    force_latest_term = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def get(cls):
        obj = cls.objects.first()
        return obj or cls.objects.create()


def get_latest_term_for_pre_registration(today=None):
    """ترم ویژهٔ تعیین‌سطح و مدیریت کلاس‌ها.

    از روز شروع پیش‌ثبت‌نامِ آخرین ترمی که واقعاً ایجاد شده، همان ترم در این دو بخش
    پیش‌فرض است؛ سایر بخش‌ها همچنان از get_current_term استفاده می‌کنند.
    """
    today = today or timezone.localdate()
    latest_defined = Term.objects.order_by('-created_at', '-id').first()
    if latest_defined and latest_defined.pre_registration_start and latest_defined.pre_registration_start <= today:
        return latest_defined
    return get_current_term(today)

def get_current_term(today=None):
    """
    ترم جاری عمومی: آخرین ترمی که تاریخ شروع واقعی آن رسیده است.
    برای تعیین‌سطح و ثبت کلاسِ نتیجهٔ آن، از get_latest_term_for_pre_registration استفاده می‌شود.
    """
    today = today or timezone.localdate()
    return Term.objects.filter(start_date__isnull=False, start_date__lte=today).order_by('-start_date', '-id').first() \
        or Term.objects.filter(start_date__isnull=False).order_by('start_date', 'id').first()


class TermHoliday(models.Model):
    """
    تاریخ تعطیلی رسمی در بازه‌ی یک ترم. با تعریف هر تعطیلی، هر جلسه‌ای که طبق چیدمان هفتگیِ
    کلاس (روز زوج/فرد یا یک‌روزه‌ی هفتگی) دقیقاً روی همین تاریخ بیفتد، خودکار از تقویم جلسات آن
    کلاس/ترم حذف می‌شود (session_dates_for_slot در attendance.py) و به‌جایش جلسه‌ی بعدیِ همان
    الگوی روز جایگزین می‌شود — همین منبع واحد در همه‌جا استفاده می‌شود: لیست کلاسی و حضور و غیاب
    ادمین، اپ استاد، اپ دانش‌آموز، حضور و غیاب آنلاین (QR) و جلسات ساب استادان.
    """
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='holidays')
    date = models.DateField(help_text='تاریخ تعطیلی رسمی (میلادی ذخیره می‌شود؛ در پنل شمسی وارد/نمایش می‌شود)')
    description = models.CharField(max_length=200, blank=True, help_text='توضیح تعطیلی، مثلاً «روز طبیعت» یا «تعطیل رسمی»')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date']
        constraints = [
            models.UniqueConstraint(fields=['term', 'date'], name='unique_holiday_per_term_date')
        ]

    @property
    def date_jalali(self):
        if not self.date:
            return None
        return jdatetime.date.fromgregorian(date=self.date).strftime('%Y/%m/%d')

    def __str__(self):
        return f"{self.term.title} — {self.date_jalali}" + (f" ({self.description})" if self.description else "")


class ClassSlot(models.Model):
    """
    یک کلاس، که مدیر یکی‌یکی وارد می‌کند — با روز/نوع برگزاری هفتگی، ساعت جاری (از لیست
    استاندارد)، ظرفیت، و توضیحات آزاد (مثلاً محدودیت جابجایی بین کلاس‌های خاص). وضعیت
    چرخشی/فقط‌صبح بودن دیگر خاصیت خودِ کلاس نیست — خاصیت هر «سطح» است و موقع تخصیص پرسیده
    می‌شود (بخش «افزودن سطح» در تخصیص). حذف/ویرایش هر کلاسی که دانش‌آموز ثبت‌نام‌شده ندارد در
    هر لحظه آزاد است؛ اگر کلاس دانش‌آموز ثبت‌نام‌شده داشته باشد (چه تاییدشده چه در انتظار تایید)،
    حذف/ویرایش رد می‌شود تا دانش‌آموز(ها) از کلاس حذف یا مسترد شوند (ببینید ClassSlotDetailView).
    """

    class DayType(models.TextChoices):
        EVEN = 'even', 'روز زوج (سه روز در هفته)'
        TWO_DAY = 'two_day', 'دو روز در هفته'
        ROTATING = 'rotating', 'چرخشی صبح/عصر'
        ODD = 'odd', 'روز فرد (سه روز در هفته)'
        THURSDAY_MORNING = 'thursday_morning', 'یک روز در هفته - پنجشنبه صبح'
        THURSDAY_EVENING = 'thursday_evening', 'یک روز در هفته - پنجشنبه عصر'
        FRIDAY = 'friday', 'یک روز در هفته - جمعه'  # منسوخ — فقط برای سازگاری با کلاس‌های قدیمی
        FRIDAY_MORNING = 'friday_morning', 'یک روز در هفته - جمعه صبح'
        FRIDAY_EVENING = 'friday_evening', 'یک روز در هفته - جمعه عصر'
        ONLINE = 'online', 'آنلاین'
        HYBRID = 'hybrid', 'ترکیبی (آنلاین و حضوری)'

    class ScheduleKind(models.TextChoices):
        STANDARD = 'standard', 'کلاس عادی'
        TWO_DAY = 'two_day', 'دو روز در هفته'
        HYBRID = 'hybrid', 'ترکیبی حضوری/مجازی'
        ROTATING = 'rotating', 'چرخشی صبح/عصر'

    class Gender(models.TextChoices):
        GIRLS = 'girls', 'دخترانه'
        BOYS = 'boys', 'پسرانه'
        MIXED = 'mixed', 'مختلط'

    number = models.PositiveIntegerField(help_text='شماره کلاس — همان شماره می‌تواند در چند ساعت/روز مختلف تکرار شود (مثلاً کلاس ۱ هم صبح هم عصر)')
    term = models.ForeignKey(
        Term, on_delete=models.SET_NULL, null=True, blank=True, related_name='class_slots',
        help_text='ترمی که این کلاس در آن ساخته شده — کلاس‌های قدیمی‌تر از قبل از این قابلیت می‌توانند خالی (بدون ترم) بمانند'
    )
    title = models.CharField(max_length=100, blank=True)
    day_type = models.CharField(max_length=20, choices=DayType.choices)
    time_slot = models.CharField(max_length=20, blank=True, help_text='ساعت جاری کلاس — ترجیحاً از لیست استاندارد')
    schedule_kind = models.CharField(max_length=20, choices=ScheduleKind.choices, default=ScheduleKind.STANDARD)
    schedule_days = models.JSONField(default=list, blank=True, help_text='روزهای انتخاب‌شده برای کلاس‌های دو روزه یا چرخشی')
    delivery_pattern = models.JSONField(default=list, blank=True, help_text='ترکیب جلسه‌ها؛ مثلاً دو جلسه آنلاین و یک جلسه حضوری')
    rotation_group = models.CharField(max_length=64, blank=True, help_text='کلید مشترک کلاس چرخشی صبح/عصر؛ دانش‌آموز و استاد یکسان می‌ماند')
    gender = models.CharField(max_length=10, choices=Gender.choices, default=Gender.MIXED, help_text='دخترانه/پسرانه/مختلط — برای جایگذاری صحیح دانش‌آموزان')
    is_online = models.BooleanField(default=False, help_text='کلاس آنلاین است — دقیقاً همان قواعد تشکیل/ثبت‌نام کلاس‌های ترمیک حضوری را دارد، فقط با لینک ورود آنلاین')
    meeting_link = models.URLField(max_length=500, blank=True, help_text='لینک کلاس آنلاین (مثلاً Google Meet/Zoom) — بعد از تایید ثبت‌نام، هم به استاد هم به دانش‌آموز در اپ نمایش داده می‌شود')
    notes = models.TextField(blank=True, help_text='توضیحات آزاد، مثلاً «این کلاس فقط بین کلاس ۱ و ۹ جابجا شود»')

    capacity = models.PositiveIntegerField(default=10)
    teacher_name = models.CharField(max_length=150, blank=True)
    teacher_confirmed = models.BooleanField(default=False, help_text='استاد این کلاس برای این ترم قطعی تأیید شده است')
    previous_teacher_name = models.CharField(max_length=150, blank=True, help_text='نام استاد کلاس متناظر در ترم قبل برای نمایش راهنما')
    carried_from_slot = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='next_term_copies', help_text='کلاس مبدأ هنگام انتقال به ترم بعد')
    merged_into = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='merged_sources', help_text='کلاس ادغام‌شده در مقصد؛ برای حفظ سوابق از فهرست فعال کنار گذاشته می‌شود')
    carry_students_from_source = models.BooleanField(default=True, help_text='آیا زبان‌آموزان کلاس مبدأ به این کلاس منتقل شوند')

    assigned_level = models.CharField(max_length=50, blank=True)
    current_count = models.PositiveIntegerField(default=0)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['number']
        constraints = [
            models.UniqueConstraint(
                fields=['number', 'day_type', 'time_slot', 'term', 'is_online'],
                name='unique_class_number_per_day_time_term_mode',
                condition=models.Q(merged_into__isnull=True),
                violation_error_message='این شماره کلاس دقیقاً در همین روز، ساعت، ترم و حالت (آنلاین/حضوری) از قبل وجود دارد',
            )
        ]

    def save(self, *args, **kwargs):
        new_teacher = ' '.join(str(self.teacher_name or '').split()).casefold()
        if self._state.adding:
            previous_teacher = ' '.join(str(self.previous_teacher_name or '').split()).casefold()
            if new_teacher:
                self.teacher_confirmed = not self.carried_from_slot_id or new_teacher != previous_teacher
            else:
                self.teacher_confirmed = False
        else:
            old_teacher = type(self).objects.filter(pk=self.pk).values_list('teacher_name', flat=True).first()
            old_teacher = ' '.join(str(old_teacher or '').split()).casefold()
            if new_teacher != old_teacher:
                self.teacher_confirmed = bool(new_teacher)
                update_fields = kwargs.get('update_fields')
                if update_fields is not None and 'teacher_confirmed' not in update_fields:
                    kwargs['update_fields'] = set(update_fields) | {'teacher_confirmed'}
        return super().save(*args, **kwargs)

    @property
    def day_type_display(self):
        return self.get_day_type_display()

    @property
    def schedule_days_display(self):
        return '، '.join(self.schedule_days or [])

    @property
    def delivery_pattern_display(self):
        return '، '.join(self.delivery_pattern or [])

    @property
    def is_three_day(self):
        return self.day_type in (self.DayType.EVEN, self.DayType.ODD)

    @property
    def capacity_status(self):
        """'empty' (سفید) | 'ok' (سبز، جا دارد) | 'full' | 'over' (قرمز، پر/بیش از ظرفیت)"""
        if self.current_count == 0:
            return 'empty'
        if self.current_count < self.capacity:
            return 'ok'
        if self.current_count == self.capacity:
            return 'full'
        return 'over'

    @property
    def seats_left(self):
        return self.capacity - self.current_count

    @property
    def surplus(self):
        return max(0, self.current_count - self.capacity)

    @property
    def real_enrolled_count(self):
        """
        تعداد واقعیِ دانش‌آموزهای تک‌به‌تک ثبت‌نام‌شده (از روی خودِ ردیف‌های ClassSlotEnrollment)
        — برخلاف current_count که فقط عدد انتزاعیِ «تخصیص خودکار» است. ثبت‌نام‌های خودِ دانش‌آموز
        از اپ که هنوز رسیدشان توسط مدیر تایید نشده (payment_verified=False) جزو این عدد حساب
        نمی‌شوند — یعنی تا تایید نشوند، اصلاً «توی کلاس» به‌حساب نمی‌آیند (خواسته‌ی ۱)
        """
        annotated = self.__dict__.get('real_enrolled_annot')  # در لیست‌ها یک‌جا با annotate محاسبه می‌شود
        if annotated is not None:
            return annotated
        return self.enrollments.filter(payment_verified=True).count()

    @property
    def real_capacity_status(self):
        """'empty' | 'ok' (سبز) | 'full' | 'over' (قرمز) — بر اساس ثبت‌نام واقعی، نه عدد تخصیص"""
        n = self.real_enrolled_count
        if n == 0:
            return 'empty'
        if n < self.capacity:
            return 'ok'
        if n == self.capacity:
            return 'full'
        return 'over'

    @property
    def real_seats_left(self):
        return self.capacity - self.real_enrolled_count

    @property
    def real_surplus(self):
        return max(0, self.real_enrolled_count - self.capacity)

    @property
    def updated_at_jalali(self):
        return _jalali(self.updated_at)

    def fixed_time_slot(self):
        """ساعت ثابت برای فرمت‌های تک‌روزه — این‌ها نیازی به انتخاب دستی ساعت ندارند"""
        return {
            self.DayType.THURSDAY_MORNING: THURSDAY_MORNING_SLOT,
            self.DayType.THURSDAY_EVENING: THURSDAY_EVENING_SLOT,
            self.DayType.FRIDAY: FRIDAY_SLOT,
            self.DayType.FRIDAY_MORNING: FRIDAY_MORNING_SLOT,
            self.DayType.FRIDAY_EVENING: FRIDAY_EVENING_SLOT,
        }.get(self.day_type)

    def time_category(self):
        """
        دسته‌ی ساعتی کلاس بر اساس ساعت فعلی‌اش (نه روزش) — برای تطبیق با نیاز سطح‌ها در تخصیص.
        فقط برای کلاس‌های زوج/فرد/آنلاین/ترکیبی معنی دارد (پنجشنبه/جمعه جدا و بر اساس day_type مدیریت می‌شوند).
        """
        if self.schedule_kind == self.ScheduleKind.ROTATING or self.day_type == self.DayType.ROTATING:
            return {'morning', 'evening_any', 'evening_late'}
        if not self.time_slot or '-' not in self.time_slot:
            return set()
        start = self.time_slot.split('-')[0]
        if start in ('17:30', '19:00'):
            return {'evening_late', 'evening_any'}
        if start == '15:45':
            return {'evening_any'}
        if start in ('08:00', '09:45', '11:30'):
            return {'morning'}
        return set()

    def save(self, *args, **kwargs):
        fixed = self.fixed_time_slot()
        if fixed:
            self.time_slot = fixed
        super().save(*args, **kwargs)

    def __str__(self):
        return f"کلاس {self.number} — {self.get_day_type_display()} ({self.time_slot or 'ساعت نامشخص'})"


class ClassSlotEnrollment(models.Model):
    """
    ثبت‌نام واقعیِ یک دانش‌آموز مشخص (با کد ملی) توی یک کلاس فیزیکی خاص — برخلاف
    current_count روی خودِ ClassSlot (که فقط یه عدد خامه، برای تخصیص انتزاعیِ سطح‌ها)،
    این مدل واقعاً کدام دانش‌آموز کجاست را نگه می‌دارد تا بشود لیست حضور و غیاب ساخت.
    """
    class PaymentMethod(models.TextChoices):
        POS = 'pos', 'دستگاه کارت‌خوان (پوز)'
        CASH = 'cash', 'نقدی'
        GATEWAY = 'gateway', 'درگاه پرداخت آنلاین'
        CARD_TO_CARD = 'card_to_card', 'کارت به کارت'
        WALLET = 'wallet', 'کیف پول'

    class_slot = models.ForeignKey(ClassSlot, on_delete=models.CASCADE, related_name='enrollments')
    # حذف دانش‌آموز ثبت‌نام ترم جاری را پاک نمی‌کند (accounts/archive.py)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=keep_current_term_records, related_name='class_slot_enrollments')
    payment_method = models.CharField(max_length=20, choices=PaymentMethod.choices)
    tuition_amount = models.PositiveIntegerField(default=0, help_text='مبلغ شهریه‌ی پرداختی (تومان)')
    discount_percent = models.PositiveIntegerField(default=0, help_text='درصد تخفیفی که موقع این ثبت‌نام اعمال شد (اگر داشته باشد)')
    pos_reference_code = models.CharField(max_length=50, blank=True, help_text='کد ساعت/شماره پیگیری دستگاه پوز — فقط وقتی پرداخت از طریق پوز باشد')
    receipt_image = models.ImageField(upload_to='enrollment_receipts/', null=True, blank=True, help_text='تصویر رسید کارت‌به‌کارت — فقط برای ثبت‌نامِ خودِ دانش‌آموز از طریق اپ')
    self_enrolled = models.BooleanField(default=False, help_text='True یعنی خودِ دانش‌آموز از طریق اپ ثبت‌نام کرده، نه مدیر')
    payment_verified = models.BooleanField(default=True, help_text='ثبت‌نام‌های دستیِ مدیر همیشه تاییدشده‌اند؛ ثبت‌نام خودِ دانش‌آموز (کارت‌به‌کارت) تا بررسی رسید توسط مدیر، False می‌ماند')
    is_carryover = models.BooleanField(default=False, help_text='ثبت‌نام این ردیف برای حضور‌وغیاب از ترم قبل منتقل شده است')
    carryover_confirmed = models.BooleanField(default=False, help_text='تمدید ثبت‌نامِ دانش‌آموز منتقل‌شده برای این ترم قطعی شده است')
    carried_from_term = models.ForeignKey(
        Term, on_delete=models.SET_NULL, null=True, blank=True, related_name='carried_class_enrollments',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    carryover_confirmed_at = models.DateTimeField(null=True, blank=True, help_text='زمان قطعی شدن ثبت‌نام دانش‌آموز منتقل‌شده؛ مبنای آمار جلسه‌ای')

    class Meta:
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['class_slot', 'student'], name='unique_student_per_class_slot')
        ]

    def save(self, *args, **kwargs):
        # فقط لحظهٔ «قطعی شدن» ثبت می‌شود؛ ذخیرهٔ دوبارهٔ رکوردهای قطعیِ قدیمی تاریخ امروز نمی‌گیرد
        if self.is_carryover and self.carryover_confirmed and not self.carryover_confirmed_at and (
                not self.pk or type(self).objects.filter(pk=self.pk, carryover_confirmed=False).exists()):
            self.carryover_confirmed_at = timezone.now()
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = list(kwargs['update_fields']) + ['carryover_confirmed_at']
        super().save(*args, **kwargs)

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)

    def __str__(self):
        return f"{self.student.get_full_name()} — کلاس {self.class_slot.number}"


class TermRetentionFollowUp(models.Model):
    """پیگیری ماندگاری دانش‌آموز بین دو ترم؛ مستقل از ثبت‌نام‌های خودِ کلاس‌ها."""

    class Status(models.TextChoices):
        NEEDS_FOLLOW_UP = 'needs_follow_up', 'نیازمند پیگیری'
        TEMPORARY_PAUSE = 'temporary_pause', 'وقفه موقت'
        DROPOUT_CONFIRMED = 'dropout_confirmed', 'ریزش تأییدشده'
        GRADUATED = 'graduated', 'پایان دوره / فارغ‌التحصیلی'
        TRANSFERRED = 'transferred', 'انتقال به مؤسسهٔ دیگر'
        NO_RESPONSE = 'no_response', 'عدم پاسخ'
        OTHER = 'other', 'سایر'

    class Reason(models.TextChoices):
        FINANCIAL = 'financial', 'هزینه / شهریه'
        SCHEDULE = 'schedule', 'زمان‌بندی کلاس'
        DISSATISFACTION = 'dissatisfaction', 'نارضایتی از دوره یا آموزش'
        RELOCATION = 'relocation', 'جابجایی / دوری مسیر'
        FAMILY = 'family', 'شرایط خانوادگی یا شخصی'
        COMPLETED = 'completed', 'پایان سطح یا دوره'
        OTHER = 'other', 'سایر'

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='term_retention_followups'
    )
    previous_term = models.ForeignKey(
        Term, on_delete=models.CASCADE, related_name='retention_followups_as_previous'
    )
    current_term = models.ForeignKey(
        Term, on_delete=models.CASCADE, related_name='retention_followups_as_current'
    )
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.NEEDS_FOLLOW_UP)
    reason = models.CharField(max_length=24, choices=Reason.choices, blank=True)
    notes = models.TextField(blank=True)
    next_follow_up_date = models.DateField(null=True, blank=True)
    last_contacted_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='updated_term_retention_followups'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        constraints = [
            models.UniqueConstraint(
                fields=['student', 'previous_term', 'current_term'],
                name='unique_student_term_retention_pair',
            ),
        ]

    def __str__(self):
        return f"{self.student.get_full_name()} — {self.previous_term} → {self.current_term}"


class DiscountedPerson(models.Model):
    """
    لیست «افراد دارای تخفیف» — با هر ثبت‌نامی که درصد تخفیف صفر نباشد، خودکار ساخته یا (اگر از
    قبل برای همان دانش‌آموز وجود داشت) به‌روزرسانی می‌شود.
    """
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='discount_records')
    discount_percent = models.PositiveIntegerField(default=0)
    class_slot = models.ForeignKey(ClassSlot, on_delete=models.SET_NULL, null=True, blank=True, related_name='discount_records')
    online_course = models.ForeignKey('OnlineCourse', on_delete=models.SET_NULL, null=True, blank=True, related_name='discount_records')
    approved_tuition = models.PositiveIntegerField(default=0, help_text='مبلغ نهایی شهریه بعد از تخفیف، در آخرین ثبت‌نامِ دارای تخفیف')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    @property
    def updated_at_jalali(self):
        return _jalali(self.updated_at)

    def __str__(self):
        return f"{self.student.get_full_name()} — {self.discount_percent}%"


class EnrollmentRefund(models.Model):
    """رکورد استرداد شهریه — با زدن دکمه‌ی «استرداد» روی یک دانش‌آموزِ ثبت‌نام‌شده ساخته می‌شود"""
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='refunds')
    class_slot = models.ForeignKey(ClassSlot, on_delete=models.SET_NULL, null=True, blank=True, related_name='refunds')
    online_course = models.ForeignKey('OnlineCourse', on_delete=models.SET_NULL, null=True, blank=True, related_name='refunds')
    amount = models.PositiveIntegerField(default=0)
    card_number = models.CharField(max_length=30)
    receiver_name = models.CharField(max_length=150)
    refunded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='refunds_processed')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)

    def __str__(self):
        return f"استرداد {self.amount} — {self.student.get_full_name()}"


class WalletTransaction(models.Model):
    """تاریخچه‌ی واریز/برداشت کیف پول دانش‌آموز — برای پیگیری و شفافیت مالی"""

    class Kind(models.TextChoices):
        CREDIT = 'credit', 'واریز به کیف پول'
        DEBIT = 'debit', 'برداشت از کیف پول'

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='wallet_transactions')
    kind = models.CharField(max_length=10, choices=Kind.choices)
    amount = models.PositiveIntegerField()
    reason = models.CharField(max_length=255, blank=True)
    class_slot = models.ForeignKey(ClassSlot, on_delete=models.SET_NULL, null=True, blank=True, related_name='wallet_transactions')
    online_course = models.ForeignKey('OnlineCourse', on_delete=models.SET_NULL, null=True, blank=True, related_name='wallet_transactions')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)


class LevelRenewalApproval(models.Model):
    """
    وقتی بیش از ۶۰ روز از آخرین ثبت‌نام/تعیین‌سطح دانش‌آموز گذشته، برای ادامه‌ی ثبت‌نام یا
    باید تعیین‌سطح مجدد بشه یا مدیر آموزش سطح فعلی رو بدون تعیین‌سطح تازه تایید کنه.
    """
    class Status(models.TextChoices):
        PENDING = 'pending', 'در انتظار بررسی'
        APPROVED = 'approved', 'تاییدشده'
        REJECTED = 'rejected', 'ردشده'

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='level_renewal_requests')
    level = models.CharField(max_length=20)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='level_renewals_requested')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='level_renewals_reviewed')
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)

    @property
    def reviewed_at_jalali(self):
        return _jalali(self.reviewed_at)

    def __str__(self):
        return f"{self.student.get_full_name()} — {self.level} — {self.get_status_display()}"


    def __str__(self):
        return f"{self.get_kind_display()} {self.amount} — {self.student.get_full_name()}"


class PaymentSettings(models.Model):
    """
    تنظیمات نمایش اطلاعات کارت‌به‌کارت — تک‌رکورد سراسری (singleton)، فقط توسط مدیر قابل تنظیم؛
    در همه‌ی مسیرهای پرداخت کارت‌به‌کارت (ثبت‌نام کلاس ترمیک، خرید دوره‌ی علمی، کلاس خصوصی،
    ورکشاپ/خصوصی‌گروهی) به دانش‌آموز نشان داده می‌شود تا بداند به کدام کارت و به نام چه کسی
    باید واریز کند.
    """
    card_number = models.CharField(max_length=20, blank=True, help_text='شماره کارت مقصد برای واریز کارت‌به‌کارت (بدون خط تیره)')
    card_holder_name = models.CharField(max_length=100, blank=True, help_text='نام و نام‌خانوادگیِ صاحب کارت')
    bank_name = models.CharField(max_length=50, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"تنظیمات کارت‌به‌کارت — {self.card_holder_name or 'تنظیم‌نشده'}"

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class ClassAttendance(models.Model):
    """
    حضور و غیاب یک دانش‌آموز در یک تاریخ مشخص — برای کلاس ترمیک (ClassSlot) یا دوره‌ی علمی
    (OnlineCourse). تاریخ جلسه از تقویم ترم تولید می‌شود و وضعیت، قابل ویرایش باقی می‌ماند.
    """
    class Status(models.TextChoices):
        PRESENT = 'present', 'حاضر'
        ABSENT = 'absent', 'غایب'
        LATE = 'late', 'تاخیر'

    class_slot = models.ForeignKey(ClassSlot, null=True, blank=True, on_delete=models.CASCADE, related_name='attendances')
    online_course = models.ForeignKey('OnlineCourse', null=True, blank=True, on_delete=models.CASCADE, related_name='attendances')
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=keep_current_term_records, related_name='class_attendances')
    # کلاس‌های یک‌روز در هفته هر روز ۳ جلسه دارند؛ شمارهٔ جلسه در همان روز (۱ تا ۳). سایر کلاس‌ها همیشه ۱.
    session_in_day = models.PositiveSmallIntegerField(default=1)
    date = models.DateField(default=timezone.now, help_text='تاریخ جلسه (میلادی ذخیره می‌شود؛ شمسی نمایش داده می‌شود)')
    # این فیلد برای سازگاری APIهای قدیمی باقی مانده و از روی status همگام می‌شود.
    is_present = models.BooleanField(default=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PRESENT)
    note = models.CharField(max_length=200, blank=True)
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date']
        constraints = [
            models.UniqueConstraint(fields=['class_slot', 'student', 'date', 'session_in_day'], name='unique_attendance_slot_per_day'),
            models.UniqueConstraint(fields=['online_course', 'student', 'date'], name='unique_attendance_course_per_day'),
        ]

    @property
    def date_jalali(self):
        return jdatetime.date.fromgregorian(date=self.date).strftime('%Y/%m/%d')

    def __str__(self):
        return f"{self.student.get_full_name()} — {self.date_jalali} — {self.get_status_display()}"


class OnlineCourse(models.Model):
    """
    «کلاس‌های علمی» / «سایر دوره‌ها» — دوره‌های آنلاینِ مستقل از سیستم ترم/کلاس فیزیکی و شماره‌ی
    کلاس. یک دانش‌آموز می‌تواند بدون هیچ محدودیتی (نه محدودیت یک‌کد‌ملی‌یک‌کلاس، نه وابستگی به
    ترم) هر تعداد از این دوره‌ها را که خواست بخرد. بر خلاف ClassSlot، استاد اینجا یکتا/بدون
    تداخل نیست — فقط هشدار تداخلِ زمانی داده می‌شود، نه مسدودسازی.
    """
    title = models.CharField(max_length=200, help_text='عنوان دوره، مثلاً «دوره فشرده مکالمه تابستانه»')
    price = models.PositiveIntegerField(default=0, help_text='قیمت کل دوره به تومان')
    session_count = models.PositiveIntegerField(default=1, help_text='تعداد جلسات دوره')
    capacity = models.PositiveIntegerField(default=20)
    teacher_name = models.CharField(max_length=100, blank=True)
    schedule_note = models.CharField(max_length=200, blank=True, help_text='زمان‌بندی آزاد، مثلاً «سه‌شنبه‌ها ۱۸:۰۰ تا ۱۹:۳۰» — فقط برای هشدار تداخل استاد و نمایش به دانش‌آموز استفاده می‌شود')
    session_date = models.DateField(null=True, blank=True, help_text='تاریخ برگزاری (میلادی ذخیره می‌شود؛ در پنل/اپ به‌صورت شمسی نمایش داده می‌شود) — برای دوره‌های تک‌جلسه یا تاریخ شروع دوره‌های چندجلسه‌ای')
    session_time = models.CharField(max_length=20, blank=True, help_text='ساعت برگزاری، مثلاً «18:00-19:30»')
    meeting_link = models.URLField(max_length=500, blank=True)
    is_active = models.BooleanField(default=True, help_text='غیرفعال یعنی دیگر توی کاتالوگ دانش‌آموز نشان داده نمی‌شود (ولی ثبت‌نام‌های قبلی می‌مانند)')
    internal_number = models.PositiveIntegerField(unique=True, editable=False, help_text='شماره‌ی داخلی خودکار — هیچ‌جا به کاربر نشان داده نمی‌شود، فقط برای یکتایی دیتابیس')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        if not self.internal_number:
            last = OnlineCourse.objects.order_by('-internal_number').first()
            self.internal_number = (last.internal_number + 1) if last else 1
        super().save(*args, **kwargs)

    @property
    def enrolled_count(self):
        return self.enrollments.filter(payment_verified=True).count()

    @property
    def seats_left(self):
        return max(0, self.capacity - self.enrolled_count)

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)

    @property
    def session_date_jalali(self):
        if not self.session_date:
            return None
        return jdatetime.date.fromgregorian(date=self.session_date).strftime('%Y/%m/%d')

    def __str__(self):
        return self.title


class OnlineCourseEnrollment(models.Model):
    """ثبت‌نام یک دانش‌آموز در یک «دوره‌ی آنلاین مستقل» — همان پروتکل تایید/رد و کارت‌به‌کارت کلاس‌های ترمیک را دارد"""

    class PaymentMethod(models.TextChoices):
        POS = 'pos', 'دستگاه کارت‌خوان (پوز)'
        CASH = 'cash', 'نقدی'
        GATEWAY = 'gateway', 'درگاه پرداخت آنلاین'
        CARD_TO_CARD = 'card_to_card', 'کارت به کارت'
        WALLET = 'wallet', 'کیف پول'

    course = models.ForeignKey(OnlineCourse, on_delete=models.CASCADE, related_name='enrollments')
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='online_course_enrollments')
    payment_method = models.CharField(max_length=20, choices=PaymentMethod.choices)
    price_paid = models.PositiveIntegerField(default=0, help_text='مبلغ نهایی پرداختی (بعد از تخفیف، اگر داشته باشد)')
    discount_percent = models.PositiveIntegerField(default=0)
    receipt_image = models.ImageField(upload_to='course_receipts/', null=True, blank=True)
    self_enrolled = models.BooleanField(default=False)
    payment_verified = models.BooleanField(default=True, help_text='ثبت‌نام دستی مدیر همیشه تاییدشده؛ ثبت‌نام خودِ دانش‌آموز تا بررسی رسید False می‌ماند')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)

    def __str__(self):
        return f"{self.student.get_full_name()} — {self.course.title}"


class OnlineCourseActionRequest(models.Model):
    """
    خواسته‌ی ۱۱: دانش‌آموز از اپ برای یک کلاس علمی/آنلاینی که در آن ثبت‌نام کرده می‌تواند
    درخواست «استرداد» یا «انتقال کلاس» بدهد. این درخواست فقط پس از تایید مدیر واقعاً اجرا
    می‌شود (استرداد ثبت و ثبت‌نام حذف، یا ثبت‌نام به دوره‌ی مقصد منتقل). رد شدن درخواست هیچ
    تغییری در ثبت‌نام ایجاد نمی‌کند.
    """
    class ActionType(models.TextChoices):
        REFUND = 'refund', 'استرداد وجه'
        TRANSFER = 'transfer', 'انتقال کلاس'

    class Status(models.TextChoices):
        PENDING = 'pending', 'در انتظار بررسی'
        APPROVED = 'approved', 'تایید و اجرا شد'
        REJECTED = 'rejected', 'رد شد'

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='online_course_action_requests')
    online_course = models.ForeignKey(OnlineCourse, on_delete=models.CASCADE, related_name='action_requests')
    action_type = models.CharField(max_length=10, choices=ActionType.choices)

    # فقط برای استرداد — شماره کارت و نامی که مبلغ باید به آن واریز شود
    card_number = models.CharField(max_length=30, blank=True)
    receiver_name = models.CharField(max_length=150, blank=True)

    # فقط برای انتقال — دوره‌ی پیشنهادی دانش‌آموز (مدیر می‌تواند موقع تایید دوره‌ی دیگری هم انتخاب کند)
    requested_target_course = models.ForeignKey(
        OnlineCourse, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    admin_note = models.CharField(max_length=300, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)

    @property
    def reviewed_at_jalali(self):
        return _jalali(self.reviewed_at) if self.reviewed_at else None

    def __str__(self):
        return f"{self.student.get_full_name()} — {self.get_action_type_display()} — {self.online_course.title} — {self.get_status_display()}"


class TeacherSessionEvent(models.Model):
    """رویداد هر جلسه کلاس: ساب، غیبت/کنسلی یا جبرانی؛ مستقل از اطلاعات اصلی کلاس نگهداری می‌شود."""
    class EventType(models.TextChoices):
        SUBSTITUTION = 'substitution', 'ساب استاد'
        ABSENCE = 'absence', 'غیبت و کنسلی'
        MAKEUP = 'makeup', 'جلسه جبرانی'

    class ApprovalStatus(models.TextChoices):
        PENDING = 'pending', 'در انتظار تایید'
        APPROVED = 'approved', 'تایید شده'
        REJECTED = 'rejected', 'رد شده'

    term = models.ForeignKey(Term, on_delete=models.PROTECT, related_name='teacher_session_events')
    class_slot = models.ForeignKey(ClassSlot, on_delete=models.CASCADE, related_name='teacher_session_events')
    event_type = models.CharField(max_length=20, choices=EventType.choices)
    class_date = models.DateField(help_text='تاریخ واقعی جلسه؛ به میلادی ذخیره و در پنل شمسی نمایش داده می‌شود')
    class_time = models.CharField(max_length=20, blank=True, help_text='ساعت واقعی همان جلسه؛ برای پنجشنبه و جمعه از بازه‌های استاندارد انتخاب می‌شود')
    session_number = models.PositiveSmallIntegerField(default=1, help_text='شماره جلسه از ۱ تا ۱۵')
    requested_teacher_name = models.CharField(max_length=150, blank=True)
    replacement_teacher_name = models.CharField(max_length=150, blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='requested_teacher_session_events')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='approved_teacher_session_events')
    status = models.CharField(max_length=15, choices=ApprovalStatus.choices, default=ApprovalStatus.PENDING)
    requested_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    makeup_required = models.BooleanField(default=False)
    makeup_session_count = models.PositiveSmallIntegerField(default=0)
    notes = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-class_date', '-requested_at']
        constraints = [
            models.UniqueConstraint(
                fields=['term', 'class_slot', 'event_type', 'class_date', 'session_number'],
                name='unique_teacher_event_per_session_type',
            ),
        ]
        indexes = [
            models.Index(fields=['term', 'event_type', 'class_date']),
            models.Index(fields=['term', 'requested_teacher_name']),
            models.Index(fields=['term', 'replacement_teacher_name']),
        ]

    @property
    def class_date_jalali(self):
        return jdatetime.date.fromgregorian(date=self.class_date).strftime('%Y/%m/%d')

    @property
    def requested_at_jalali(self):
        return _jalali(self.requested_at)

    @property
    def approved_at_jalali(self):
        return _jalali(self.approved_at)

    def __str__(self):
        return f'{self.get_event_type_display()} — {self.class_date_jalali} — کلاس {self.class_slot.number}'


class RoomQrToken(models.Model):
    """توکن QR ثابت هر کلاس برای ثبت ورود و خروج استاد در محل کلاس."""
    class_slot = models.OneToOneField(ClassSlot, on_delete=models.CASCADE, related_name='room_qr_token')
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    is_active = models.BooleanField(default=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    allowed_radius_m = models.PositiveIntegerField(default=100)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def rotate(self):
        self.token = uuid.uuid4()
        self.save(update_fields=['token', 'updated_at'])

    def __str__(self):
        return f'QR کلاس {self.class_slot.number}'


class TeacherSessionAttendance(models.Model):
    """ثبت ورود و خروج استاد برای یک جلسه؛ مبنای آمادهٔ محاسبهٔ زمان واقعی کار در آینده."""
    class_slot = models.ForeignKey(ClassSlot, on_delete=models.CASCADE, related_name='teacher_attendances')
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='teacher_session_attendances',
        limit_choices_to={'role__in': ['teacher', 'evaluator']},
    )
    class_date = models.DateField()
    session_number = models.PositiveSmallIntegerField(default=1)
    check_in_at = models.DateTimeField(null=True, blank=True)
    check_out_at = models.DateTimeField(null=True, blank=True)
    minutes_worked = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, default='present')
    check_in_latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    check_in_longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    check_in_accuracy_m = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-class_date', 'session_number']
        constraints = [
            models.UniqueConstraint(
                fields=['class_slot', 'teacher', 'class_date', 'session_number'],
                name='unique_teacher_attendance_per_session',
            ),
        ]
        indexes = [
            models.Index(fields=['class_slot', 'class_date', 'session_number']),
            models.Index(fields=['teacher', 'class_date']),
        ]

    def __str__(self):
        return f'{self.teacher.get_full_name()} — کلاس {self.class_slot.number} — جلسه {self.session_number}'


class TeacherCompensationSetting(models.Model):
    """تنظیمات قابل‌ویرایش دستمزد و بیمهٔ هر استاد برای محاسبهٔ حقوق ترمی."""
    teacher = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='teacher_compensation_setting',
        limit_choices_to={'role__in': ['teacher', 'evaluator']},
    )
    session_price = models.PositiveIntegerField(default=0, help_text='قیمت پایهٔ هر جلسه به تومان')
    ordinary_multiplier = models.DecimalField(max_digits=6, decimal_places=2, default=1, help_text='ضریب روزهای عادی')
    thursday_multiplier = models.DecimalField(max_digits=6, decimal_places=2, default=1, help_text='ضریب پنجشنبه')
    friday_multiplier = models.DecimalField(max_digits=6, decimal_places=2, default=1, help_text='ضریب جمعه')
    insurance_base_monthly = models.PositiveIntegerField(default=0, help_text='مزد مبنای بیمهٔ ماهانه؛ صفر یعنی استفاده از ناخالص ترم')
    insurance_rate_percent = models.DecimalField(max_digits=5, decimal_places=2, default=7, help_text='درصد بیمهٔ سهم استاد')
    insurance_days_per_term = models.PositiveIntegerField(default=37, help_text='روز بیمهٔ معادل ترم؛ ترم پیش‌فرض یک ماه و یک هفته است')
    allowed_minutes_per_session = models.PositiveIntegerField(default=90, help_text='دقیقهٔ استاندارد هر جلسه برای اتصال آینده به QR')
    adjustment_per_minute = models.PositiveIntegerField(default=0, help_text='تعدیل مبلغ هر دقیقه؛ صفر یعنی قیمت جلسه تقسیم بر دقیقهٔ استاندارد')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['teacher__last_name', 'teacher__first_name']

    def __str__(self):
        return f'تنظیم دستمزد {self.teacher.get_full_name()}'

    @property
    def term_insurance_deduction(self):
        """کسری بیمهٔ سهم استاد برای یک ترم — یک‌بار بر مبنای مزد مبنای ماهانه محاسبه می‌شود، نه به ازای هر جلسه."""
        if not self.insurance_base_monthly:
            return 0
        daily = float(self.insurance_base_monthly) / 30
        return round(daily * int(self.insurance_days_per_term) * float(self.insurance_rate_percent) / 100)



# ── حذف خودکار از لیست «ثبت‌نام‌نشده‌ها» وقتی فرد به هر روش ثبت‌نام می‌شود ──
from django.db.models.signals import post_save as _post_save
from django.dispatch import receiver as _receiver


@_receiver(_post_save, sender=ClassSlotEnrollment)
def _auto_clear_unregistered(sender, instance, **kwargs):
    # انتقالیِ خاکستری هنوز ثبت‌نام قطعی نیست؛ انتقالیِ تأییدشده ثبت‌نام قطعی است.
    if instance.is_carryover and not instance.carryover_confirmed:
        return
    try:
        from leads.models import auto_mark_unregistered_registered
        auto_mark_unregistered_registered(instance.student, instance.class_slot.term_id, instance.class_slot_id)
        from class_management.carryover import settle_awaiting_debtors
        settle_awaiting_debtors(instance.student, instance.class_slot.term_id)
    except Exception:  # هرگز نباید ثبت‌نام را خراب کند
        import logging
        logging.getLogger(__name__).exception('auto_mark_unregistered_registered failed')


class DropoutExtractList(models.Model):
    """لیست ریزشیِ استخراج‌شده که برای پیگیری ذخیره شده است (همیشه در پنل «استخراج ریزشی» در دسترس است)."""
    name = models.CharField(max_length=200)
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='dropout_extract_lists')
    mode = models.CharField(max_length=16, default='pair')   # pair | all_vs_term | carryover (ساخته‌شده خودکار از «انتقال کلاس به ترم بعد»)
    source_term = models.ForeignKey(Term, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    meta = models.JSONField(default=dict, blank=True)   # برچسب‌ها و تنظیمات مقایسه (a, b, term1, term2, is_recent_pair, ...)
    rows = models.JSONField(default=list, blank=True)   # همان ردیف‌های ریزشی در لحظه‌ی ذخیره
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class DropoutExtractReference(models.Model):
    """آرشیو ریزشیِ مرجع برای یک ترم؛ ردیف‌ها از لیست ذخیره‌شده و وضعیت ثبت‌نام از سامانه خوانده می‌شود."""
    term = models.OneToOneField(Term, on_delete=models.CASCADE, related_name='dropout_extract_reference')
    saved_list = models.ForeignKey(DropoutExtractList, on_delete=models.PROTECT, related_name='reference_for_terms')
    scope = models.CharField(max_length=16, default='global', unique=True, editable=False)
    selected_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.term} — {self.saved_list.name}'


class DropoutExtractFollowUp(models.Model):
    """
    پیگیری تلفنی هر فرد در لیست «استخراج ریزشی دو ترم متوالی»: کارمند ارجاع‌شده، چک‌مارک «تماس گرفته شد» و توضیحات.
    کلید: کد ملی + ترم مقصد + حالت مقایسه (pair / all_vs_term).
    """
    national_code = models.CharField(max_length=10, db_index=True)
    saved_list = models.ForeignKey(
        'DropoutExtractList', on_delete=models.CASCADE, null=True, blank=True, related_name='followups',
    )  # خالی = پیگیریِ لیستِ ذخیره‌نشده (فقط بر پایه‌ی ترم و حالت)
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='dropout_extract_followups')
    mode = models.CharField(max_length=16, default='pair')
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    contacted = models.BooleanField(default=False)
    not_coming = models.BooleanField(default=False)  # «فرد کلا نمی‌آید» — ردیف قرمز و خارج از پیگیری
    contacted_at = models.DateTimeField(null=True, blank=True)  # زمان آخرین نتیجهٔ پیگیری (تماس گرفته شد یا پاسخگو نبود)
    no_answer = models.BooleanField(default=False)  # «فرد پاسخگو نبود»
    in_class = models.BooleanField(default=False)  # «فرد سر کلاس است»
    last_change_at = models.DateTimeField(null=True, blank=True)
    last_change_text = models.CharField(max_length=255, blank=True, default='')
    note = models.TextField(blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    updated_at = models.DateTimeField(auto_now=True)
    # اولین گفتگوی موفق؛ با تغییرهای بعدیِ وضعیت پاک نمی‌شود (مبنای گزارش جذب)
    answered_at = models.DateTimeField(null=True, blank=True)
    answered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    def save(self, *args, **kwargs):
        if self.in_class and (self.contacted or self.no_answer or self.not_coming):
            self.in_class = False
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = list(kwargs['update_fields']) + ['in_class']
        if self.contacted and not self.no_answer and not self.not_coming and not self.answered_at and self.contacted_at:
            self.answered_at = self.contacted_at
            self.answered_by_id = self.updated_by_id or self.assigned_to_id
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = list(kwargs['update_fields']) + ['answered_at', 'answered_by']
        super().save(*args, **kwargs)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['national_code', 'term', 'mode'], condition=models.Q(saved_list__isnull=True), name='uniq_dropout_extract_followup'),
            models.UniqueConstraint(fields=['national_code', 'saved_list'], condition=models.Q(saved_list__isnull=False), name='uniq_dropout_extract_followup_list'),
        ]

    def __str__(self):
        return f'{self.national_code} — {self.term_id}'


class ClassSurveyList(models.Model):
    """نمونهٔ تصادفیِ ذخیره‌شده برای نظرسنجی کلاس‌های یک ترم."""
    name = models.CharField(max_length=200)
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='class_survey_lists')
    percentage = models.PositiveSmallIntegerField(default=20)
    rows = models.JSONField(default=list, blank=True)
    # تنظیمات مهلت در سطح لیست نگه‌داری می‌شوند؛ due_at هر ردیف snapshot قابل‌گزارش آن است.
    deadline_enabled = models.BooleanField(default=False)
    deadline_mode = models.CharField(
        max_length=12,
        choices=[
            ('none', 'بدون مهلت'),
            ('date', 'تاریخ ثابت'),
            ('automatic', 'خودکار از تاریخ ایجاد'),
            ('session', 'بر اساس جلسهٔ کلاس'),
        ],
        default='none',
    )
    deadline_at = models.DateTimeField(null=True, blank=True)
    deadline_days = models.PositiveSmallIntegerField(null=True, blank=True)
    deadline_session_number = models.PositiveSmallIntegerField(null=True, blank=True)
    use_teacher_class_sampling = models.BooleanField(default=False)
    teacher_class_percentage = models.PositiveSmallIntegerField(null=True, blank=True)
    selected_class_slot_ids = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class ClassSurveyQuestion(models.Model):
    AGE_GROUPS = [('all', 'همه'), ('kids', 'کودک'), ('teen', 'نوجوان'), ('adult', 'بزرگسال')]
    age_group = models.CharField(max_length=10, choices=AGE_GROUPS, default='all')
    text = models.CharField(max_length=500)
    sort_order = models.PositiveSmallIntegerField(default=0)
    active = models.BooleanField(default=True)
    is_feedback = models.BooleanField(default=False)

    class Meta:
        ordering = ['age_group', 'is_feedback', 'sort_order', 'id']


class ClassSurveyResponse(models.Model):
    survey_list = models.ForeignKey(ClassSurveyList, on_delete=models.CASCADE, related_name='responses')
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=keep_current_term_records, related_name='+')
    class_slot = models.ForeignKey(ClassSlot, on_delete=models.CASCADE, related_name='+')
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    answers = models.JSONField(default=dict, blank=True)
    completed = models.BooleanField(default=False)
    respondent_name = models.CharField(max_length=200, blank=True)
    call_status = models.CharField(
        max_length=12,
        choices=[('', 'ثبت نشده'), ('answered', 'پاسخ داده شد'), ('no_answer', 'پاسخ نداد')],
        blank=True,
        default='',
    )
    contacted_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['survey_list', 'student', 'class_slot'], name='unique_survey_response_row')]
        indexes = [models.Index(fields=['survey_list', 'completed', 'due_at'])]


class PhysicalRoom(models.Model):
    """کلاس فیزیکی (اتاق) و تعداد صندلی آن — مبنای «جایگذاری خودکار محل کلاس‌ها».
    شمارهٔ اتاق همان ClassSlot.number است؛ اتاق‌های ۱ تا ۱۱ پیش‌فرض‌اند و می‌توان اتاق اضافه کرد."""
    number = models.PositiveIntegerField(unique=True)
    seats = models.PositiveIntegerField(default=15, help_text='تعداد صندلی فیزیکی این اتاق')
    is_active = models.BooleanField(default=True, help_text='اتاق فعلاً در دسترس است؟')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['number']

    def __str__(self):
        return f'اتاق {self.number} ({self.seats} صندلی)'


class GraduationLevelSetting(models.Model):
    """سطوح استاندارد فارغ‌التحصیلی/مدرک هر ردهٔ سنی (انتخابی از میان همهٔ سطوح). یک ردیف سراسری.
    سطح قبلی هر سطح انتخاب‌شده خودکار از ترتیب سطوح استاندارد به‌دست می‌آید و برای استخراج افراد ترم بعد استفاده می‌شود."""
    levels = models.JSONField(default=dict, blank=True)  # {'kids': [...], 'teen': [...], 'adult': [...]}
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def get_current(cls):
        obj = cls.objects.first()
        return obj or cls.objects.create(levels={})


class AccessFormConfig(models.Model):
    """تنظیم «فرم دسترسی معلم/کارمند جدید»: قالب اکسل استاندارد، نگاشت ستون‌ها، سلول‌های ثابت و قالب متن اداری."""
    KIND_CHOICES = (('teacher', 'معلم جدید'), ('employee', 'کارمند جدید'))
    kind = models.CharField(max_length=16, choices=KIND_CHOICES, unique=True)
    template_name = models.CharField(max_length=255, blank=True, default='')
    template_b64 = models.TextField(blank=True, default='')
    start_row = models.PositiveSmallIntegerField(default=2)
    fields = models.JSONField(default=list, blank=True)       # [{key,label,column}]
    fixed_cells = models.JSONField(default=list, blank=True)  # [{label,cell,value}]
    letter_template = models.TextField(blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)


class WeakStudentSetting(models.Model):
    """تنظیم سراسری «دانش‌آموزان ضعیف»: حد ابتدایی پیش‌فرض و حد مطلوبی که با رسیدن به آن از لیست خارج می‌شوند."""
    start_score = models.PositiveSmallIntegerField(default=40, help_text='حد ابتدایی پیش‌فرض پیشرفت (۰ تا ۱۰۰)')
    target_score = models.PositiveSmallIntegerField(default=70, help_text='حد مطلوب از پیش تعریف‌شده (۰ تا ۱۰۰)')
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def get(cls):
        return cls.objects.order_by('id').first() or cls.objects.create()


class WeakStudent(models.Model):
    """سابقهٔ «دانش‌آموز ضعیف» یک نفر در یک ترم. ردیف‌های حذف‌شده همان بایگانی دانش‌آموزان ضعیف‌اند."""

    class Status(models.TextChoices):
        ACTIVE = 'active', 'ضعیف (در لیست)'
        CARRIED = 'carried', 'منتقل‌شده به ترم بعد'
        REMOVED = 'removed', 'خارج‌شده (بایگانی)'

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='weak_records')
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='weak_students')
    class_slot = models.ForeignKey(ClassSlot, on_delete=models.SET_NULL, null=True, blank=True, related_name='weak_students')
    level = models.CharField(max_length=20, blank=True, default='')
    start_score = models.PositiveSmallIntegerField(default=40)
    target_score = models.PositiveSmallIntegerField(default=70)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    removal_reason = models.CharField(max_length=20, blank=True, default='', help_text='target_reached / manual')
    note = models.TextField(blank=True, default='')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    removed_at = models.DateTimeField(null=True, blank=True)
    # ثبت در کلاس ورکشاپ/خصوصی (اختیاری)
    plan_sessions = models.PositiveSmallIntegerField(default=15, help_text='مدل برگهٔ تمرین: ۸ یا ۱۵ جلسه‌ای')
    extra_kind = models.CharField(max_length=10, blank=True, default='', help_text='workshop / private')
    extra_online = models.BooleanField(default=False)
    extra_sessions = models.PositiveSmallIntegerField(default=0)
    extra_price = models.PositiveIntegerField(null=True, blank=True)
    extra_group_session = models.ForeignKey('group_classes.GroupSession', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['student', 'term'], condition=models.Q(status='active'), name='unique_active_weak_student_term'),
        ]


class WeakStudentSession(models.Model):
    """نتیجهٔ یک جلسه (۱ تا ۱۵) که استاد اعلام کرده است."""
    weak = models.ForeignKey(WeakStudent, on_delete=models.CASCADE, related_name='sessions')
    session_no = models.PositiveSmallIntegerField()
    score = models.PositiveSmallIntegerField(help_text='ارزیابی استاد از ۰ تا ۱۰۰')
    exercises_done = models.BooleanField(default=False)
    note = models.CharField(max_length=300, blank=True, default='')
    quiz1_done = models.BooleanField(default=False)
    quiz1_score = models.PositiveSmallIntegerField(null=True, blank=True)
    quiz2_done = models.BooleanField(default=False)
    quiz2_score = models.PositiveSmallIntegerField(null=True, blank=True)
    recorded_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['session_no']
        constraints = [models.UniqueConstraint(fields=['weak', 'session_no'], name='unique_weak_session')]


class WeakStudentDelivery(models.Model):
    """وضعیت تحویل تکلیف جلسهٔ مشخص به کانتر (برای هر جلسه یک رکورد؛ جلسهٔ جدید = بدون رکورد = ریست)."""
    class Status(models.TextChoices):
        DELIVERED = 'delivered', 'تحویل شد'
        NOT_DELIVERED = 'not_delivered', 'تحویل نشد'

    weak = models.ForeignKey(WeakStudent, on_delete=models.CASCADE, related_name='deliveries')
    session_no = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=15, choices=Status.choices)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    recorded_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['session_no']
        constraints = [models.UniqueConstraint(fields=['weak', 'session_no'], name='unique_weak_delivery_session')]


class WeakStudentParentCall(models.Model):
    """ثبت تاریخ و ساعت و نتیجهٔ تماس با والدین بعد از «تحویل نشد»."""
    weak = models.ForeignKey(WeakStudent, on_delete=models.CASCADE, related_name='calls')
    session_no = models.PositiveSmallIntegerField()
    called_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    no_answer = models.BooleanField(default=False)
    called_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['called_at']


class MissedExamFollowup(models.Model):
    """فهرست دستی دانش‌آموزانی که آزمون نداده‌اند و پیگیری تماس آن‌ها."""
    AGE_GROUPS = [('kids', 'کودکان'), ('teen', 'نوجوانان'), ('adult', 'بزرگسالان')]
    EXAM_TYPES = [('midterm', 'میان‌ترم'), ('final', 'پایان‌ترم'), ('writing1', 'Writing 1'), ('writing2', 'Writing 2'), ('oral', 'Oral')]
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='missed_exam_followups')
    student = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='missed_exam_followups')
    row_number = models.PositiveIntegerField(default=1)
    first_name = models.CharField(max_length=150, blank=True, default='')
    last_name = models.CharField(max_length=150)
    national_code = models.CharField(max_length=32, blank=True, default='')
    phone = models.CharField(max_length=32, blank=True, default='')
    non_attendance_reason = models.TextField(blank=True, default='')
    level = models.CharField(max_length=40)
    age_group = models.CharField(max_length=10, choices=AGE_GROUPS)
    exam_type = models.CharField(max_length=12, choices=EXAM_TYPES)
    exam_types = models.JSONField(default=list, blank=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    completed = models.BooleanField(default=False)
    no_answer = models.BooleanField(default=False)
    respondent_name = models.CharField(max_length=150, blank=True, default='')
    contacted_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['row_number', 'id']

    def __str__(self):
        return f'{self.row_number}. {self.last_name} — {self.level} — {self.exam_type}'


class TermWithdrawal(models.Model):
    """فردی که ثبت‌نام بود و بعد (استرداد، کیف پول، انصراف) از لیست ترم حذف شد.
    در همان ترم دوباره وارد لیست انتظار نمی‌شود؛ در ترم بعد برای پیگیری وارد می‌شود."""

    class Reason(models.TextChoices):
        REFUND = 'refund', 'استرداد وجه'
        WALLET = 'wallet', 'هزینه در کیف پول مانده'
        CANCEL = 'cancel', 'انصراف از این ترم'
        OTHER = 'other', 'سایر'

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='term_withdrawals')
    term = models.ForeignKey(Term, on_delete=models.CASCADE, related_name='withdrawals')
    reason = models.CharField(max_length=10, choices=Reason.choices, default=Reason.REFUND)
    note = models.CharField(max_length=255, blank=True, default='')
    amount = models.PositiveIntegerField(default=0)
    class_number = models.CharField(max_length=20, blank=True, default='')
    level = models.CharField(max_length=50, blank=True, default='')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    carried_to = models.ForeignKey(Term, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['student', 'term'], name='uniq_withdrawal_student_term')]

    @property
    def reason_text(self):
        return self.get_reason_display() + (f' — {self.note}' if self.note else '')
