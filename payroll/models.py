from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
import jdatetime
import uuid

PERSIAN_MONTHS = ['فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور',
                   'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند']

STANDARD_MONTHLY_HOURS = 220
STANDARD_DAILY_HOURS = 7.33
DEFAULT_MORNING_LEAVE_HOURS = 3
DEFAULT_EVENING_LEAVE_HOURS = 5
DEFAULT_ANNUAL_DAILY_LEAVE_DAYS = 13
OVERTIME_MULTIPLIER = 1.4  # نرخ اضافه‌کاری طبق عرف رایج (۱٫۴ برابر نرخ ساعتی عادی)
EMPLOYEE_INSURANCE_RATE = 0.07  # سهم بیمه‌ی کارمند (۷٪ مزد مبنای بیمه)


def days_in_jalali_month(jy, jm):
    """تعداد روزهای واقعی یک ماه شمسی (۳۱/۳۰/۲۹ یا ۳۰ برای اسفند کبیسه) —
    این تابع دقیقاً همون چیزیه که باعث می‌شه محاسبات حقوق خودکار ماه ۳۰ و ۳۱
    روزه رو لحاظ کنن، به‌جای فرض ثابت ۳۰ روز."""
    if jm <= 6:
        return 31
    if jm <= 11:
        return 30
    start_of_esfand = jdatetime.date(jy, 12, 1).togregorian()
    start_of_next_year = jdatetime.date(jy + 1, 1, 1).togregorian()
    return (start_of_next_year - start_of_esfand).days


_PERSIAN_ONES = ['', 'یک', 'دو', 'سه', 'چهار', 'پنج', 'شش', 'هفت', 'هشت', 'نه']
_PERSIAN_TENS_TEEN = ['ده', 'یازده', 'دوازده', 'سیزده', 'چهارده', 'پانزده', 'شانزده', 'هفده', 'هجده', 'نوزده']
_PERSIAN_TENS = ['', '', 'بیست', 'سی', 'چهل', 'پنجاه', 'شصت', 'هفتاد', 'هشتاد', 'نود']
_PERSIAN_HUNDREDS = ['', 'صد', 'دویست', 'سیصد', 'چهارصد', 'پانصد', 'ششصد', 'هفتصد', 'هشتصد', 'نهصد']
_PERSIAN_SCALES = ['', ' هزار', ' میلیون', ' میلیارد', ' بیلیون']


def _three_digit_to_words(n):
    if n == 0:
        return ''
    parts = []
    hundred, rem = divmod(n, 100)
    if hundred:
        parts.append(_PERSIAN_HUNDREDS[hundred])
    if rem:
        if rem < 10:
            parts.append(_PERSIAN_ONES[rem])
        elif rem < 20:
            parts.append(_PERSIAN_TENS_TEEN[rem - 10])
        else:
            tens, ones = divmod(rem, 10)
            if ones:
                parts.append(_PERSIAN_TENS[tens] + ' و ' + _PERSIAN_ONES[ones])
            else:
                parts.append(_PERSIAN_TENS[tens])
    return ' و '.join(parts)


def number_to_persian_words(n):
    """تبدیل یک عدد صحیح (مثلاً مبلغ حقوق) به حروف فارسی — بدون هیچ پکیج خارجی"""
    n = int(round(n))
    if n == 0:
        return 'صفر'
    if n < 0:
        return 'منفی ' + number_to_persian_words(-n)

    groups = []
    temp = n
    while temp > 0:
        groups.append(temp % 1000)
        temp //= 1000

    parts = []
    for i in range(len(groups) - 1, -1, -1):
        if groups[i] == 0:
            continue
        words = _three_digit_to_words(groups[i])
        parts.append(words + _PERSIAN_SCALES[i])
    return ' و '.join(parts)



class EmployeeProfile(models.Model):
    class MaritalStatus(models.TextChoices):
        SINGLE = 'single', 'مجرد'
        MARRIED = 'married', 'متاهل'

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='employee_profile')
    education_degree = models.CharField(max_length=50, blank=True, help_text='مدرک تحصیلی')
    education_field = models.CharField(max_length=100, blank=True, help_text='رشته تحصیلی')
    hire_date = models.DateField(null=True, blank=True, help_text='تاریخ استخدام')
    minimum_monthly_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0, help_text='حداقل ساعات کارکرد ماهانه این کارمند؛ صفر یعنی ساعت استاندارد ماه')
    address = models.TextField(blank=True, help_text='آدرس محل سکونت')
    marital_status = models.CharField(max_length=10, choices=MaritalStatus.choices, blank=True)
    children_count = models.PositiveIntegerField(default=0, help_text='تعداد فرزندان (در صورت تاهل)')
    sheba_number = models.CharField(max_length=26, blank=True, help_text='شماره شبا (بدون IR)')
    bank_account_number = models.CharField(max_length=30, blank=True, help_text='شماره حساب بانکی')
    card_number = models.CharField(max_length=16, blank=True, help_text='شماره کارت بانکی')
    allows_multiple_daily_attendance = models.BooleanField(
        default=False,
        help_text='برای نقش‌هایی مثل خدمات که ممکن است چندبار در روز ورود/خروج بزنند (مثلاً صبح و عصر جدا) — در حالت عادی هرکس فقط یک‌بار ورود و یک‌بار خروج در روز می‌تواند ثبت کند.'
    )
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def hire_date_jalali(self):
        if not self.hire_date:
            return None
        return jdatetime.date.fromgregorian(date=self.hire_date).strftime('%Y/%m/%d')

    def __str__(self):
        return f"پروفایل کارمندی {self.user.get_full_name()}"


class SalaryProfile(models.Model):
    """
    تنظیمات پایه‌ی حقوق — **مشترک برای همه‌ی کارمندان**، فقط یک‌بار به ازای هر سال کاری وارد
    می‌شود (چون حداقل حقوق و مصوبات هرسال برای کل کشور یکسان تغییر می‌کنند، نه به ازای هر کارمند).
    همه‌ی مبالغ زیر «ماهانه‌ی کامل» وارد می‌شوند؛ سیستم خودش معادل روزانه/ساعتی‌شان را
    (بر مبنای ۳۰ روز / ۲۲۰ ساعت استاندارد ماهانه) محاسبه و در محاسبات واقعی هر کارمند در هر ماه،
    متناسب با ساعات کارکردِ واقعیِ خودِ آن کارمند در آن ماه، به‌کار می‌برد.
    """
    work_year = models.PositiveIntegerField(unique=True, help_text='سال کاری شمسی، مثلاً ۱۴۰۴ — برای کل مجموعه یکتا')
    base_salary = models.PositiveIntegerField(default=0, help_text='حداقل حقوق پایه‌ی سال کاری (تومان، ماهانه)')
    food_allowance = models.PositiveIntegerField(default=0, help_text='حق خوار و بار (ماهانه)')
    marriage_allowance = models.PositiveIntegerField(default=0, help_text='حق تاهل (ماهانه)')
    child_allowance = models.PositiveIntegerField(default=0, help_text='حق اولاد (ماهانه)')
    seniority_allowance = models.PositiveIntegerField(default=0, help_text='(قدیمی/غیرفعال — دیگر استفاده نمی‌شود) از این پس «پایه سنوات» خودکار از روی سابقه‌کار محاسبه می‌شود؛ این فیلد فقط برای سازگاری با داده‌های قبلی نگه داشته شده')
    housing_allowance_yearly = models.PositiveIntegerField(default=0, help_text='(قدیمی/غیرفعال — دیگر استفاده نمی‌شود) حق مسکن سالانه؛ برای سازگاری با داده‌های قبلی نگه داشته شده')
    housing_allowance = models.PositiveIntegerField(default=0, help_text='حق مسکن ماهانه (تومان) — مستقیم ماهانه وارد می‌شود')
    # مزد مبنای بیمه (برای ۳۰ روز کامل) — طبق قانون برای متاهل و مجرد می‌تواند فرق کند
    # (چون اجزای تشکیل‌دهنده‌ی مزد مبنای بیمه‌ی متاهل معمولاً حق تاهل/اولاد را هم شامل می‌شود)
    insurance_base_single = models.PositiveIntegerField(default=0, help_text='مزد مبنای بیمه برای کارمند مجرد (۳۰ روز کامل، تومان)')
    insurance_base_married = models.PositiveIntegerField(default=0, help_text='مزد مبنای بیمه برای کارمند متاهل (۳۰ روز کامل، تومان)')
    morning_leave_hours = models.DecimalField(max_digits=4, decimal_places=2, default=3, help_text='ساعت کارکرد مرخصی صبح')
    evening_leave_hours = models.DecimalField(max_digits=4, decimal_places=2, default=5, help_text='ساعت کارکرد مرخصی عصر')
    shortfall_hourly_threshold = models.DecimalField(max_digits=4, decimal_places=2, default=2.5, help_text='حداکثر کسری‌ساعت برای کسر ساعتی')
    shortfall_leave_day_threshold = models.DecimalField(max_digits=4, decimal_places=2, default=5, help_text='از این مقدار کسری به بعد یک روز مرخصی کسر می‌شود')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = []
        ordering = ['-work_year']

    @property
    def housing_allowance_monthly(self):
        """حق مسکن ماهانه — مستقیم از فیلد housing_allowance؛ اگر هنوز مقدار قدیمیِ سالانه ثبت شده
        ولی مقدار ماهانه‌ی جدید صفر باشد، برای سازگاری با داده‌های قبلی از آن استفاده می‌شود"""
        if self.housing_allowance:
            return self.housing_allowance
        return round(self.housing_allowance_yearly / 12) if self.housing_allowance_yearly else 0

    @property
    def gross_base_monthly_shared(self):
        """
        جمع مبالغ «مشترک» ماهانه (پایه + خوار‌وبار + تاهل + اولاد + مسکن) — بدون سنوات، چون سنوات
        به سابقه‌ی فردیِ هر کارمند وابسته است و در سطح MonthlyPayroll (به ازای هر کارمند) محاسبه
        می‌شود، نه اینجا.
        """
        return self.base_salary + self.food_allowance + self.marriage_allowance + self.child_allowance + self.housing_allowance_monthly

    def _component_breakdown(self, monthly_amount):
        return {
            'monthly': monthly_amount,
            'daily': round(monthly_amount / 30) if monthly_amount else 0,
            'hourly': round(monthly_amount / STANDARD_MONTHLY_HOURS) if monthly_amount else 0,
        }

    @property
    def components_breakdown(self):
        """معادل روزانه/ساعتیِ هرکدام از اجزای «مشترک»ِ حقوق (سنوات چون فردیه اینجا نیست، در فیش هر کارمند جدا محاسبه می‌شود)"""
        return {
            'base_salary': self._component_breakdown(self.base_salary),
            'food_allowance': self._component_breakdown(self.food_allowance),
            'marriage_allowance': self._component_breakdown(self.marriage_allowance),
            'child_allowance': self._component_breakdown(self.child_allowance),
            'housing_allowance': self._component_breakdown(self.housing_allowance_monthly),
        }

    def __str__(self):
        return f"حقوق پایه {self.user.get_full_name()} — سال {self.work_year}"


class MonthlyPayroll(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='payroll_records')
    jalali_year = models.PositiveIntegerField()
    jalali_month = models.PositiveIntegerField(help_text='۱ تا ۱۲')
    worked_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=0,
        help_text='ساعات کارکرد این ماه — فعلاً دستی وارد و قابل‌ویرایش است. '
                   'در آینده وقتی صفحه‌ی «ثبت ورود و خروج» ساخته شد، باید این مقدار '
                   'به‌صورت خودکار از آنجا محاسبه و پر شود، ولی همچنان دستی هم قابل‌اصلاح بماند.'
    )

    # کسورات
    insurance_days = models.PositiveIntegerField(default=30, help_text='تعداد روزهای بیمه‌ی این ماه')
    absence_days = models.DecimalField(max_digits=5, decimal_places=2, default=0, help_text='غیبت (روز) — کسر می‌شود')
    absence_hours = models.DecimalField(max_digits=5, decimal_places=2, default=0, help_text='غیبت (ساعت) — کسر می‌شود')
    undertime_hours = models.DecimalField(max_digits=5, decimal_places=2, default=0, help_text='کم‌کاری (ساعت) — کسر می‌شود')

    # اضافات
    overtime_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0, help_text='اضافه‌کاری (ساعت) — با نرخ ۱٫۴ برابر اضافه می‌شود')
    bonus_amount = models.PositiveIntegerField(default=0, help_text='پاداش (تومان) — مستقیم اضافه می‌شود')
    extra_payment = models.PositiveIntegerField(default=0, help_text='اضافه‌پرداخت این ماه (تومان) — مستقیم به ناخالص اضافه می‌شود')

    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # تایید کارمند («مشاهده و تایید فیش») — فقط خودِ کارمند می‌تواند این را بزند
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    # رکورد امتیاز ماهانه‌ای که مبنای پاداش این فیش است (برای استناد)
    performance_record = models.ForeignKey('payroll.EmployeePerformanceRecord', null=True, blank=True, on_delete=models.SET_NULL, related_name='payslips')

    @property
    def performance_bonus_explanation(self):
        record = self.performance_record
        return record.bonus_explanation if record and self.bonus_amount else ''

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'jalali_year', 'jalali_month'], name='unique_payroll_per_user_month')]
        ordering = ['-jalali_year', '-jalali_month']

    @property
    def _salary_profile(self):
        """تنظیمات مشترک حقوق برای همون سال کاری (یک رکورد واحد برای کل مجموعه)؛ اگه سال دقیق پیدا نشد، آخرین سالِ ثبت‌شده استفاده می‌شود"""
        return SalaryProfile.objects.filter(work_year=self.jalali_year).first() or SalaryProfile.objects.order_by('-work_year').first()

    def tenure_years(self, as_of=None):
        """سابقه‌ی کارِ کاملِ همین کارمند (سال) بر اساس تاریخ استخدام در پروفایل کارمندی‌اش — برای محاسبه‌ی سنوات فردی"""
        try:
            hire_date = self.user.employee_profile.hire_date
        except Exception:
            hire_date = None
        if not hire_date:
            return 0
        today = as_of or timezone.now().date()
        years = today.year - hire_date.year - ((today.month, today.day) < (hire_date.month, hire_date.day))
        return max(0, years)

    @property
    def is_seniority_eligible(self):
        """طبق قانون کار، فقط افرادی که بیش از یک سال سابقه‌کار دارند مشمول حق سنوات می‌شوند"""
        return self.tenure_years() >= 1

    @property
    def seniority_base_annual(self):
        """
        پایه سنوات سالانه = معادل یک ماه حقوق پایه (base_salary، نه کل مزایا) — فقط برای
        کارمندانی با بیش از یک سال سابقه محاسبه می‌شود.

        نکته‌ی مهم: این عدد در تعداد سال‌های سابقه ضرب نمی‌شود، چون سنوات در این سیستم
        «پاداش پایان خدمت/بازنشستگی» (که یک‌جا و انباشته پرداخت می‌شود) نیست — بلکه هرسال
        با کارمند تسویه می‌شود: هر سال دوباره یک ماه حقوق پایه محاسبه و طی همان سال به‌صورت
        ماهانه (seniority_base_monthly) پرداخت و تسویه می‌شود.
        """
        if not self.is_seniority_eligible:
            return 0
        sp = self._salary_profile
        return sp.base_salary if sp else 0

    @property
    def seniority_base_monthly(self):
        """معادل ماهانه‌ی پایه سنوات — کل سالانه تقسیم بر ۱۲، که در فیش حقوقی هر ماه اضافه می‌شود"""
        return round(self.seniority_base_annual / 12) if self.seniority_base_annual else 0

    @property
    def seniority_base_daily(self):
        return round(self.seniority_base_monthly / 30) if self.seniority_base_monthly else 0

    @property
    def seniority_base_hourly(self):
        return round(self.seniority_base_monthly / STANDARD_MONTHLY_HOURS) if self.seniority_base_monthly else 0

    @property
    def gross_base_monthly(self):
        """جمع ناخالص ماهانه‌ی مصوب برای همین کارمند = مبالغ کاملاً مشترک (پایه+خوار‌وبار+مسکن) +
        حق تاهل/اولاد فردیِ همین کارمند (مشروط به وضعیت تاهل/تعداد فرزند خودش) + سنوات فردیِ خودش"""
        sp = self._salary_profile
        if not sp:
            return 0
        shared_base = sp.base_salary + sp.food_allowance + sp.housing_allowance_monthly
        return shared_base + self.marriage_allowance_monthly + self.child_allowance_monthly + self.seniority_base_monthly

    @property
    def marital_status(self):
        try:
            return self.user.employee_profile.marital_status
        except Exception:
            return ''

    @property
    def marital_status_display(self):
        return {'single': 'مجرد', 'married': 'متاهل'}.get(self.marital_status, '—')

    @property
    def children_count(self):
        try:
            return self.user.employee_profile.children_count
        except Exception:
            return 0

    @property
    def marriage_allowance_monthly(self):
        """
        حق تاهل ماهانه‌ی همین کارمند — فقط اگر خودِ این کارمند (طبق EmployeeProfile.marital_status)
        متاهل باشد؛ برای کارمند مجرد همیشه صفر است (قبلاً به‌اشتباه برای همه یکسان محاسبه می‌شد).
        """
        sp = self._salary_profile
        if not sp:
            return 0
        return sp.marriage_allowance if self.marital_status == 'married' else 0

    @property
    def child_allowance_monthly(self):
        """
        حق اولاد ماهانه‌ی همین کارمند = نرخ هر فرزند (sp.child_allowance) × تعداد فرزندان واقعیِ
        همین کارمند (EmployeeProfile.children_count)؛ برای کارمند بدون فرزند صفر است (چه مجرد چه
        متاهل بدون فرزند) — قبلاً به‌اشتباه برای همه یکسان محاسبه می‌شد.
        """
        sp = self._salary_profile
        if not sp or not self.children_count:
            return 0
        return sp.child_allowance * self.children_count

    def _leave_usage_this_month(self):
        """مصرف مرخصی روزانهٔ همین ماه، به تفکیک داخل سهمیه و مازاد سهمیه."""
        return daily_leave_usage_by_month(self.user, self.jalali_year).get(self.jalali_month) or _empty_leave_usage()

    @property
    def excess_daily_leave_days_this_month(self):
        return self._leave_usage_this_month()['excess_days']

    @property
    def excess_daily_leave_hours_this_month(self):
        return round(self._leave_usage_this_month()['excess_hours'], 2)

    @property
    def auto_worked_hours(self):
        """
        ساعات کارکردِ خودکار — از روی ثبت‌های ورود/خروجِ (AttendanceLog) همین کارمند در همین ماه
        شمسی محاسبه می‌شود. فقط برای نمایش راهنما (کم‌رنگ) در کنار فیلد قابل‌ویرایش worked_hours
        استفاده می‌شود؛ خودِ worked_hours همچنان مقدار نهایی و قابل‌ویرایش دستی است.
        """
        logs = AttendanceLog.objects.filter(user=self.user)
        total = 0.0
        holiday_dates = {a.holiday.date for a in _holiday_work_for_payroll(self)}
        for log in logs:
            jd = jdatetime.date.fromgregorian(date=log.date)
            if jd.year == self.jalali_year and jd.month == self.jalali_month:
                # مرخصی صبح/عصر نباید کل رکورد ورود و خروج همان روز را حذف کند؛
                # کارکرد ثبت‌شده‌ی شیفت دیگر باید حفظ شود و اعتبار مرخصی جداگانه
                # به آن اضافه شود. مرخصی تمام‌روز در این مدل وجود ندارد و هر
                # مرخصی روزانه یکی از شیفت‌های صبح، عصر یا ترکیبی است.
                if log.date not in holiday_dates:
                    total += log.worked_hours
        # فقط مرخصی روزانه‌ی صبح/عصر/ترکیبی جزو کارکرد است؛
        # مرخصی ساعتی صرفاً گزارش می‌شود و نباید به مجموع کارکرد ماهانه اضافه شود.
        total += self.approved_daily_leave_hours_this_month
        # مرخصی مازاد سهمیه اینجا دوباره کم نمی‌شود (اصلاً به کارکرد اضافه نشده است)؛
        # اثر مالی آن فقط یک‌بار، به‌صورت کسرکار ساعتی، در فیش اعمال می‌شود.
        total += self.holiday_work_hours
        return round(max(0.0, total), 2)

    @property
    def effective_worked_hours(self):
        """ساعت مبنای فیش؛ با وجود رکورد تردد، مجموع خودکار منبع اصلی است."""
        month_logs = AttendanceLog.objects.filter(user=self.user)
        has_attendance = any(
            (jdatetime.date.fromgregorian(date=log.date).year == self.jalali_year and
             jdatetime.date.fromgregorian(date=log.date).month == self.jalali_month)
            for log in month_logs
        )
        if has_attendance:
            return self.auto_worked_hours
        return round(max(0.0, float(self.worked_hours or 0)), 2)

    @property
    def minimum_monthly_hours(self):
        try:
            configured = float(self.user.employee_profile.minimum_monthly_hours or 0)
        except Exception:
            configured = 0
        return round(configured or self.standard_monthly_hours_this_month, 2)

    @property
    def automatic_shortfall_hours(self):
        # مرخصی روزانهٔ مازاد بر اساس شیفت همان روز (صبح/عصر/ترکیبی) کسرکار ساعتی می‌شود و
        # به کم‌کاریِ ثبت‌شدهٔ همین ماه اضافه می‌شود. مرخصیِ داخل سهمیه کسرکار ندارد.
        excess_leave_hours = float(self.excess_daily_leave_hours_this_month or 0)
        if excess_leave_hours > 0:
            return round(excess_leave_hours + float(self.undertime_hours or 0), 2)
        return round(max(0.0, self.minimum_monthly_hours - float(self.effective_worked_hours or 0)), 2)

    @property
    def automatic_overtime_hours(self):
        return round(max(0.0, float(self.effective_worked_hours or 0) - self.minimum_monthly_hours), 2)

    @property
    def effective_undertime_hours(self):
        manual = float(self.undertime_hours or 0)
        # کسرکار مرخصی مازاد مستقیماً به ساعت شیفت است (بدون سقف) و با کم‌کاری دستی جمع می‌شود.
        excess_leave_hours = self.excess_daily_leave_hours_this_month
        if excess_leave_hours > 0:
            return round(excess_leave_hours + manual, 2)
        if manual > 0:
            return round(manual, 2)
        sp = self._salary_profile
        shortfall = self.automatic_shortfall_hours
        if not sp or not shortfall:
            return 0
        if shortfall >= float(sp.shortfall_leave_day_threshold):
            return 0
        return round(min(shortfall, float(sp.shortfall_hourly_threshold)), 2)

    @property
    def automatic_absence_days(self):
        # برای مرخصی مازاد، کسر بر مبنای ساعت شیفت انجام می‌شود، نه یک روز کامل.
        if self.excess_daily_leave_hours_this_month > 0:
            return 0
        sp = self._salary_profile
        if not sp:
            return 0
        return 1 if self.automatic_shortfall_hours >= float(sp.shortfall_leave_day_threshold) else 0

    @property
    def effective_overtime_hours(self):
        return round(float(self.overtime_hours), 2) if float(self.overtime_hours or 0) > 0 else self.automatic_overtime_hours

    def _year_payroll_records(self):
        """فیش‌های ثبت‌شدهٔ همین کارمند در سال شمسی جاری برای جمع سالانه."""
        return MonthlyPayroll.objects.filter(user=self.user, jalali_year=self.jalali_year).order_by('jalali_month', 'id')

    @property
    def monthly_work_adjustment_deduction(self):
        """مبلغ کسرکار همین ماه، شامل کسر ساعتی و کسر روز ناشی از کسری کارکرد."""
        return round(float(self.undertime_deduction or 0) + float(self.daily_wage or 0) * int(self.automatic_absence_days or 0))

    @property
    def excess_daily_leave_deduction_this_month(self):
        """مبلغ کسر حقوق بابت ساعات مرخصی روزانهٔ مازاد بر سهمیه در این ماه."""
        return round(float(self.hourly_wage or 0) * float(self.excess_daily_leave_hours_this_month or 0))

    def _leave_shortfall_without_payslip(self):
        """ماه‌هایی از همین سال که مرخصی مازاد دارند ولی هنوز فیش ندارند."""
        recorded = {record.jalali_month for record in self._year_payroll_records()}
        result = []
        for month, usage in daily_leave_usage_by_month(self.user, self.jalali_year).items():
            if month not in recorded and usage['excess_hours'] > 0:
                temp = MonthlyPayroll(user=self.user, jalali_year=self.jalali_year, jalali_month=month)
                result.append((usage['excess_hours'], round(temp.hourly_wage * usage['excess_hours'])))
        return result

    @property
    def annual_shortfall_hours_this_year(self):
        """جمع کسرکار سال: فیش‌های ثبت‌شده + مرخصی مازادِ ماه‌های بدون فیش."""
        total = sum(float(record.automatic_shortfall_hours or 0) for record in self._year_payroll_records())
        total += sum(hours for hours, _ in self._leave_shortfall_without_payslip())
        return round(total, 2)

    @property
    def annual_work_adjustment_deduction_this_year(self):
        """جمع مبلغ کسرکار سال (مبنای کسر از عیدی و سنوات)."""
        total = sum(float(record.monthly_work_adjustment_deduction or 0) for record in self._year_payroll_records())
        total += sum(amount for _, amount in self._leave_shortfall_without_payslip())
        return round(total)

    @property
    def annual_seniority_after_work_adjustment(self):
        """سنوات سالانه پس از کسر جمع کسرکار سال؛ حداقل صفر."""
        return max(0, round(float(self.seniority_base_annual or 0) - self.annual_work_adjustment_deduction_this_year))

    @property
    def annual_eidi_base_this_year(self):
        """مبنای عیدی سالانه: معادل دو ماه مزد مبنا، متناسب با ماه‌های دارای فیش."""
        total = 0.0
        for record in self._year_payroll_records():
            # سقف قانونی سه ماه مزد رعایت می‌شود؛ مبنای عیدی این سامانه دو ماه است.
            total += min(float(record.gross_base_monthly or 0) * 2, float(record.gross_base_monthly or 0) * 3) / 12
        return round(total)

    @property
    def annual_eidi_after_work_adjustment(self):
        """عیدی سالانه پس از کسر جمع مبلغ کسرکار سال؛ حداقل صفر."""
        return max(0, self.annual_eidi_base_this_year - self.annual_work_adjustment_deduction_this_year)

    @property
    def work_adjustment_explanation(self):
        shortfall = self.automatic_shortfall_hours
        overtime = self.automatic_overtime_hours
        excess_days = self.excess_daily_leave_days_this_month
        excess_hours = self.excess_daily_leave_hours_this_month
        excess_note = (f'مرخصی مازاد سهمیه: {excess_days:g} روز، {excess_hours:g} ساعت؛ '
                       'این مقدار به‌صورت کسرکار ساعتی از حقوق همین ماه کسر می‌شود.') if excess_hours else ''
        if shortfall:
            if excess_hours:
                return f'{excess_note} جمع کسرکار این ماه: {shortfall:g} ساعت.'.strip()
            sp = self._salary_profile
            threshold = float(sp.shortfall_leave_day_threshold) if sp else 5
            if shortfall >= threshold:
                base = f'کسری کارکرد: {shortfall:g} ساعت؛ به‌دلیل رسیدن کسری به حد {threshold:g} ساعت، یک روز از مرخصی استحقاقی کسر می‌شود و کسر ساعتی اعمال نمی‌شود.'
                return f'{excess_note} {base}'.strip()
            base = f'کسری کارکرد: {shortfall:g} ساعت؛ کسر حقوق متناسب با {self.effective_undertime_hours:g} ساعت کم‌کاری اعمال می‌شود.'
            return f'{excess_note} {base}'.strip()
        if overtime or self.holiday_work_hours or excess_note:
            parts = [excess_note] if excess_note else []
            if overtime:
                parts.append(f'اضافه‌کاری: {overtime:g} ساعت؛ مبلغ آن با ضریب اضافه‌کاری محاسبه می‌شود.')
            if self.holiday_work_hours:
                parts.append(self.holiday_work_explanation)
            return ' '.join(parts)
        return 'کارکرد ماهانه مطابق حداقل ساعات تعیین‌شده است و تعدیل خودکار ندارد.'

    @property
    def component_amounts_this_month(self):
        """
        معادلِ ریالیِ هرکدام از اجزای حقوق (پایه، خوار و بار، تاهل، اولاد، سنوات، مسکن)، متناسب با
        نسبت ساعات کارکرد واقعیِ این ماه به ساعت استاندارد همین ماه — برای نمایش تفکیکی در فیش حقوقی.
        تاهل/اولاد/سنوات چون فردی‌اند (به وضعیت خودِ همین کارمند وابسته‌اند)، اینجا از پراپرتی‌های
        فردی خودِ MonthlyPayroll گرفته می‌شوند، نه از مقدار یکسانِ SalaryProfile.
        """
        sp = self._salary_profile
        if not sp:
            return {}
        std_hours = self.standard_monthly_hours_this_month
        ratio = (float(self.effective_worked_hours) / std_hours) if std_hours else 0
        breakdown = {
            'base_salary': sp._component_breakdown(sp.base_salary),
            'food_allowance': sp._component_breakdown(sp.food_allowance),
            'marriage_allowance': sp._component_breakdown(self.marriage_allowance_monthly),
            'child_allowance': sp._component_breakdown(self.child_allowance_monthly),
            'housing_allowance': sp._component_breakdown(sp.housing_allowance_monthly),
            'seniority_base': sp._component_breakdown(self.seniority_base_monthly),
        }
        result = {}
        total = 0
        for key, comp in breakdown.items():
            amount = round(comp['monthly'] * ratio)
            result[key] = amount
            total += amount
        result['total'] = total
        return result

    @property
    def days_in_month(self):
        """تعداد روزهای واقعی این ماه شمسی (۲۹/۳۰/۳۱) — پایه‌ی محاسبه‌ی حقوق ساعتی/روزانه‌ی همین ماه"""
        return days_in_jalali_month(self.jalali_year, self.jalali_month)

    @property
    def standard_monthly_hours_this_month(self):
        """ساعت استاندارد ماهانه، متناسب با تعداد روزهای واقعی همین ماه (نه فرض ثابت ۲۲۰ ساعت) —
        این دقیقاً همون چیزی است که باعث می‌شود ماه ۳۰ و ۳۱ روزه به‌صورت خودکار در محاسبات لحاظ بشه."""
        return round(STANDARD_MONTHLY_HOURS * self.days_in_month / 30, 2)

    @property
    def hourly_wage(self):
        hours = self.standard_monthly_hours_this_month
        return round(self.gross_base_monthly / hours) if self.gross_base_monthly and hours else 0

    @property
    def daily_wage(self):
        return round(self.gross_base_monthly / self.days_in_month) if self.gross_base_monthly else 0

    @property
    def insurance_base_30days(self):
        """مزد مبنای بیمه‌ی ۳۰روزه، بر اساس وضعیت تاهل کارمند (از EmployeeProfile)"""
        sp = self._salary_profile
        if not sp:
            return 0
        try:
            marital = self.user.employee_profile.marital_status
        except Exception:
            marital = ''
        return sp.insurance_base_married if marital == 'married' else sp.insurance_base_single

    @property
    def insurance_amount(self):
        """حق بیمه‌ی سهم کارمند این ماه = ۷٪ از (مزد مبنای بیمه‌ی متناسب با تاهل/تجرد، پرورده‌شده به تعداد روزهای بیمه‌ی این ماه)"""
        base30 = self.insurance_base_30days
        if not base30:
            return 0
        prorated_base = base30 / 30 * self.insurance_days
        return round(prorated_base * EMPLOYEE_INSURANCE_RATE)

    @property
    def overtime_pay(self):
        return round(self.hourly_wage * OVERTIME_MULTIPLIER * self.effective_overtime_hours)

    @property
    def absence_deduction(self):
        return round(self.daily_wage * (float(self.absence_days) + self.automatic_absence_days) + self.hourly_wage * float(self.absence_hours))

    @property
    def undertime_deduction(self):
        return round(self.hourly_wage * self.effective_undertime_hours)

    @property
    def approved_leave_days_this_month(self):
        """تعداد روزهای مرخصی روزانه‌ی تاییدشده در همین ماه شمسی — خودکار از بخش مرخصی‌ها استخراج می‌شود.
        این روزها جزو ساعات کاری حساب می‌شوند (کسر نمی‌شوند)."""
        total = 0
        for r in self.user.leave_requests.filter(status='approved', leave_type='daily'):
            day = r.start_date
            end = r.end_date or r.start_date
            while day <= end:
                jd = jdatetime.date.fromgregorian(date=day)
                if jd.year == self.jalali_year and jd.month == self.jalali_month:
                    total += 1
                day += timedelta(days=1)
        return total

    @property
    def approved_daily_leave_hours_this_month(self):
        """فقط ساعات مرخصی روزانهٔ داخل سهمیه به‌عنوان کارکرد منظور می‌شود."""
        return round(self._leave_usage_this_month()['credited_hours'], 2)


    @property
    def approved_hourly_leave_hours_this_month(self):
        """جمع فقط مرخصی‌های ساعتی ثبت‌شده در همین ماه."""
        total = 0
        for r in self.user.leave_requests.filter(status='approved', leave_type=LeaveRequest.LeaveType.HOURLY):
            jd = jdatetime.date.fromgregorian(date=r.start_date)
            if jd.year == self.jalali_year and jd.month == self.jalali_month:
                total += float(r.hours or 0)
        return round(total, 2)

    @property
    def approved_leave_hours_this_month(self):
        """فقط ساعات مرخصی روزانه که به‌عنوان کارکرد منظور می‌شود.

        مرخصی ساعتی صرفاً برای گزارش نمایش داده می‌شود و نباید به کارکرد،
        حداقل ساعت، اضافه‌کاری یا کسری کارکرد اضافه شود.
        """
        return self.approved_daily_leave_hours_this_month

    @property
    def leave_shift_breakdown_this_month(self):
        """ریز ساعات مرخصی روزانه به تفکیک صبح و عصر برای نمایش در فیش."""
        morning = 0
        evening = 0
        for r in self.user.leave_requests.filter(status='approved', leave_type=LeaveRequest.LeaveType.DAILY):
            day = r.start_date
            end = r.end_date or day
            while day <= end:
                jd = jdatetime.date.fromgregorian(date=day)
                if jd.year == self.jalali_year and jd.month == self.jalali_month:
                    hours = float(r.credited_hours_for_date(day))
                    is_morning = r.leave_shift == LeaveRequest.LeaveShift.MORNING
                    if r.leave_shift == LeaveRequest.LeaveShift.MIXED:
                        is_morning = (day - r.start_date).days < int(r.morning_days or 0)
                    if is_morning:
                        morning += hours
                    else:
                        evening += hours
                day += timedelta(days=1)
        return {'morning': round(morning, 2), 'evening': round(evening, 2), 'total': round(morning + evening, 2)}

    @property
    def leave_credit_explanation(self):
        if not self.approved_leave_hours_this_month:
            return ''
        breakdown = self.leave_shift_breakdown_this_month
        return (
            f'مرخصی روزانه: صبح {breakdown["morning"]:g} ساعت، عصر {breakdown["evening"]:g} ساعت؛ '
            f'مرخصی ساعتی: {self.approved_hourly_leave_hours_this_month:g} ساعت (جزو کارکرد نیست)؛ '
            f'ساعات مرخصی روزانه منظورشده به‌عنوان کارکرد: {self.approved_leave_hours_this_month:g} ساعت.'
        )

    @property
    def gross_pay(self):
        """حقوق ناخالص = (حقوق ساعتی × ساعت کارکرد) + اضافه‌کاری + پاداش + اضافه‌پرداخت"""
        # ساعات مرخصی مازاد در ناخالص دیده می‌شود و همان مبلغ در «کسر کم‌کاری» کم می‌شود؛
        # یعنی دقیقاً یک‌بار از حقوق خالص اثر می‌گذارد.
        base = round(self.hourly_wage * (float(self.effective_worked_hours) + self.excess_daily_leave_hours_this_month))
        return base + self.overtime_pay + self.holiday_work_pay + self.bonus_amount + self.extra_payment + self.year_end_total

    @property
    def year_end_lines(self):
        """عیدی/سنوات تأییدشده‌ای که (کامل یا قسطی) در فیش همین ماه می‌آید؛ مشمول بیمه نیست."""
        from .year_end import lines_for
        return lines_for(self) if self.user_id else []

    @property
    def year_end_total(self):
        return sum(line['amount'] for line in self.year_end_lines)

    @property
    def total_deductions(self):
        return self.insurance_amount + self.absence_deduction + self.undertime_deduction

    @property
    def net_pay(self):
        """حقوق خالص = ناخالص - (حق بیمه + کسر غیبت + کسر کم‌کاری)"""
        return max(0, self.gross_pay - self.total_deductions)

    @property
    def net_pay_words(self):
        """حقوق خالص به حروف فارسی (برای پایین فیش حقوقی)"""
        return number_to_persian_words(self.net_pay) + ' تومان'

    @property
    def jalali_label(self):
        return f"{PERSIAN_MONTHS[self.jalali_month - 1]} {self.jalali_year}"

    @property
    def acknowledged_at_jalali(self):
        if not self.acknowledged_at:
            return None
        local_dt = timezone.localtime(self.acknowledged_at)
        return jdatetime.datetime.fromgregorian(datetime=local_dt).strftime('%Y/%m/%d - %H:%M')

    def __str__(self):
        return f"فیش {self.user.get_full_name()} — {self.jalali_label}"


class AttendanceLog(models.Model):
    """
    ثبت ساعت ورود و خروج روزانه‌ی هر کارمند. ثبت ورود/خروج توسط خودِ کارمند از دکمه‌های سبز/قرمز
    داشبورد انجام می‌شود و هرکدام فقط یک‌بار در روز قابل ثبت است (غیرقابل‌ویرایش توسط خودِ کارمند)؛
    فقط مدیر می‌تواند تاریخ/ساعت را دستی اصلاح کند.
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='attendance_logs')
    date = models.DateField(help_text='تاریخ (میلادی ذخیره می‌شود) — روزی که این ثبت مربوط به آن است')
    check_in = models.DateTimeField(null=True, blank=True)
    check_out = models.DateTimeField(null=True, blank=True)
    METHOD_CHOICES = [('manual', 'دکمه'), ('qr', 'QR')]
    check_in_method = models.CharField(max_length=10, choices=METHOD_CHOICES, blank=True, help_text='با دکمه‌ی داشبورد ثبت شده یا با اسکن QR')
    check_out_method = models.CharField(max_length=10, choices=METHOD_CHOICES, blank=True, help_text='با دکمه‌ی داشبورد ثبت شده یا با اسکن QR')
    edited_by_admin = models.BooleanField(default=False, help_text='اگر مدیر دستی این رکورد را اصلاح کرده باشد True می‌شود')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # توجه: قبلاً اینجا UniqueConstraint(user, date) بود که اجازه‌ی بیش از یک رکورد در روز
        # برای هر کارمند را نمی‌داد. برداشته شد تا کارمندانی با پرچم
        # allows_multiple_daily_attendance (مثل نقش خدمات) بتوانند چندبار در روز ورود/خروج بزنند؛
        # برای بقیه‌ی کارمندان، این محدودیت حالا فقط در CheckInView/CheckOutView اعمال می‌شود
        # (نه در سطح دیتابیس).
        indexes = [models.Index(fields=['user', 'date'], name='attendance_user_date_idx')]
        ordering = ['-date']

    @property
    def date_jalali(self):
        return jdatetime.date.fromgregorian(date=self.date).strftime('%Y/%m/%d')

    @property
    def check_in_time_jalali(self):
        if not self.check_in:
            return None
        return jdatetime.datetime.fromgregorian(datetime=timezone.localtime(self.check_in)).strftime('%H:%M')

    @property
    def check_out_time_jalali(self):
        if not self.check_out:
            return None
        return jdatetime.datetime.fromgregorian(datetime=timezone.localtime(self.check_out)).strftime('%H:%M')

    @property
    def check_in_method_label(self):
        return dict(self.METHOD_CHOICES).get(self.check_in_method) or ''

    @property
    def check_out_method_label(self):
        return dict(self.METHOD_CHOICES).get(self.check_out_method) or ''

    @property
    def worked_hours(self):
        if self.check_in and self.check_out and self.check_out > self.check_in:
            delta = self.check_out - self.check_in
            return round(delta.total_seconds() / 3600, 2)
        return 0.0

    def __str__(self):
        return f"حضور {self.user.get_full_name()} — {self.date_jalali}"


class OfficeQrToken(models.Model):
    """توکن فعال QR محل ورود و خروج کارکنان اداری؛ با تولید QR جدید قبلی غیرفعال می‌شود."""
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def rotate(self):
        self.token = uuid.uuid4()
        self.save(update_fields=['token', 'updated_at'])

    def __str__(self):
        return f'QR ورود و خروج اداری — {self.created_at:%Y-%m-%d %H:%M}'


def _empty_leave_usage():
    return {'credited_hours': 0.0, 'excess_days': 0, 'excess_hours': 0.0, 'excess_morning_hours': 0.0, 'excess_evening_hours': 0.0}


def daily_leave_usage_by_month(user, jalali_year):
    """مرخصی‌های روزانهٔ تاییدشدهٔ یک سال، ماه‌به‌ماه. سهمیهٔ سالانه به ترتیب تاریخ مصرف می‌شود و
    فقط روزهای بعد از تمام‌شدن سهمیه «مازاد» (کسرکار) حساب می‌شوند. اگر برای آن سال سقف مرخصی
    تعریف نشده باشد، هیچ روزی مازاد نیست."""
    balance = LeaveBalance.objects.filter(user=user, jalali_year=jalali_year).first()
    # Daily leave consumes one annual pool; the separate monthly hourly allowance
    # must never affect whether a daily request is considered excess.
    limit = int(balance.annual_days) if balance else DEFAULT_ANNUAL_DAILY_LEAVE_DAYS
    months, used_days = {}, 0
    requests = user.leave_requests.filter(status='approved', leave_type=LeaveRequest.LeaveType.DAILY).order_by('start_date', 'id')
    for request in requests:
        day = request.start_date
        end = request.end_date or day
        while day <= end:
            jd = jdatetime.date.fromgregorian(date=day)
            if jd.year == jalali_year:
                usage = months.setdefault(jd.month, _empty_leave_usage())
                hours = float(request.credited_hours_for_date(day))
                if limit is not None and used_days >= limit:
                    is_morning = request.leave_shift == LeaveRequest.LeaveShift.MORNING
                    if request.leave_shift == LeaveRequest.LeaveShift.MIXED:
                        is_morning = (day - request.start_date).days < int(request.morning_days or 0)
                    usage['excess_days'] += 1
                    usage['excess_hours'] += hours
                    usage['excess_morning_hours' if is_morning else 'excess_evening_hours'] += hours
                else:
                    usage['credited_hours'] += hours
                used_days += 1
            day += timedelta(days=1)
    return months


class LeaveBalance(models.Model):
    """
    سقف مرخصیِ روزانهٔ مجاز هر کارمند در یک سال کاری شمسی — پیش‌فرض ۱۳ روز است و
    مصرف آن در تمام ماه‌های سال تجمیع می‌شود.
    مرخصی روزانه سالانه حساب می‌شود (annual_days)، ولی مرخصی ساعتی طبق درخواست کاربر
    ماهانه است: هر ماه دوباره به‌اندازه‌ی monthly_hourly_allowance شارژ می‌شود و مصرفِ
    هر ماه جدا از ماه‌های دیگر محاسبه می‌شود (مثل «هرماه سهمیه‌ی تازه»، نه یک استخر سالانه).
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='leave_balances')
    jalali_year = models.PositiveIntegerField()
    annual_days = models.PositiveIntegerField(default=DEFAULT_ANNUAL_DAILY_LEAVE_DAYS, help_text='سقف مرخصی روزانه‌ی کل سال (پیش‌فرض ۱۳ روز؛ مستقل از سهمیه‌ی ماهانه‌ی مرخصی ساعتی)')
    monthly_hourly_allowance = models.DecimalField(max_digits=6, decimal_places=2, default=0, help_text='مقدار مجاز مرخصی ساعتی — در هر ماه (نه کل سال)')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'jalali_year'], name='unique_leave_balance_per_user_year')]
        ordering = ['-jalali_year']

    def _approved_requests(self):
        return self.user.leave_requests.filter(status=LeaveRequest.Status.APPROVED)

    @property
    def used_days(self):
        total = 0
        for r in self._approved_requests().filter(leave_type=LeaveRequest.LeaveType.DAILY):
            jy = jdatetime.date.fromgregorian(date=r.start_date).year
            if jy == self.jalali_year:
                total += r.days_count
        return total

    @property
    def remaining_days(self):
        return self.annual_days - self.used_days

    def hours_used_in_month(self, jalali_month):
        total = 0
        for r in self._approved_requests().filter(leave_type=LeaveRequest.LeaveType.HOURLY):
            jd = jdatetime.date.fromgregorian(date=r.start_date)
            if jd.year == self.jalali_year and jd.month == jalali_month:
                total += float(r.hours or 0)
        return total

    def hours_remaining_in_month(self, jalali_month):
        return float(self.monthly_hourly_allowance) - self.hours_used_in_month(jalali_month)

    def days_used_in_month(self, jalali_month):
        total = 0
        for r in self._approved_requests().filter(leave_type=LeaveRequest.LeaveType.DAILY):
            jd = jdatetime.date.fromgregorian(date=r.start_date)
            if jd.year == self.jalali_year and jd.month == jalali_month:
                total += r.days_count
        return total

    @property
    def monthly_leave_shortfall(self):
        """کسرکار ناشی از مرخصی مازاد سهمیه، فقط ماه‌هایی که کسرکار دارند."""
        return [
            {
                'jalali_month': month, 'month_label': PERSIAN_MONTHS[month - 1],
                'days': usage['excess_days'], 'hours': round(usage['excess_hours'], 2),
                'morning_hours': round(usage['excess_morning_hours'], 2),
                'evening_hours': round(usage['excess_evening_hours'], 2),
                'deduction': round(MonthlyPayroll(user=self.user, jalali_year=self.jalali_year, jalali_month=month).hourly_wage * usage['excess_hours']),
            }
            for month, usage in sorted(daily_leave_usage_by_month(self.user, self.jalali_year).items())
            if usage['excess_days']
        ]

    @property
    def monthly_hourly_breakdown(self):
        """مصرف/باقیمانده‌ی مرخصی ساعتی به‌تفکیک هر ۱۲ ماه سال جاری"""
        return [
            {
                'jalali_month': m, 'month_label': PERSIAN_MONTHS[m - 1],
                'used_hours': self.hours_used_in_month(m),
                'remaining_hours': self.hours_remaining_in_month(m),
                'used_days': self.days_used_in_month(m),
            }
            for m in range(1, 13)
        ]

    def __str__(self):
        return f"مانده مرخصی {self.user.get_full_name()} — سال {self.jalali_year}"


class LeaveRequest(models.Model):
    class LeaveType(models.TextChoices):
        DAILY = 'daily', 'روزانه'
        HOURLY = 'hourly', 'ساعتی'

    class LeaveCategory(models.TextChoices):
        ENTITLED = 'entitled', 'استحقاقی'
        SICK = 'sick', 'استعلاجی'
        OTHER = 'other', 'سایر'

    class Status(models.TextChoices):
        PENDING = 'pending', 'در انتظار تایید'
        APPROVED = 'approved', 'تایید شده'
        REJECTED = 'rejected', 'رد شده'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='leave_requests')
    leave_type = models.CharField(max_length=10, choices=LeaveType.choices, default=LeaveType.DAILY)
    leave_category = models.CharField(max_length=10, choices=LeaveCategory.choices, default=LeaveCategory.ENTITLED)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True, help_text='برای مرخصی روزانه‌ی چندروزه')
    hours = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, help_text='برای مرخصی ساعتی')
    class LeaveShift(models.TextChoices):
        MORNING = 'morning', 'مرخصی صبح'
        EVENING = 'evening', 'مرخصی عصر'
        MIXED = 'mixed', 'ترکیبی صبح و عصر'
    leave_shift = models.CharField(max_length=10, choices=LeaveShift.choices, default=LeaveShift.MORNING, help_text='برای مرخصی روزانه')
    morning_days = models.PositiveIntegerField(default=0, help_text='در مرخصی ترکیبی، تعداد روزهای صبح')
    evening_days = models.PositiveIntegerField(default=0, help_text='در مرخصی ترکیبی، تعداد روزهای عصر')
    reason = models.CharField(max_length=255, blank=True, help_text='برای دسته‌ی «سایر» الزامی است')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ['-requested_at']

    @property
    def credited_hours(self):
        end = self.end_date or self.start_date
        total = 0
        day = self.start_date
        while day <= end:
            total += self.credited_hours_for_date(day)
            day += timedelta(days=1)
        return round(total, 2)

    def credited_hours_for_date(self, day):
        """ساعت اعتبار مرخصی در یک روز مشخص؛ برای محاسبه ماه‌های عبوری هم دقیق است."""
        if day < self.start_date or day > (self.end_date or self.start_date):
            return 0
        if self.leave_type == self.LeaveType.HOURLY:
            return float(self.hours or 0) if day == self.start_date else 0
        jd = jdatetime.date.fromgregorian(date=day)
        profile = SalaryProfile.objects.filter(work_year=jd.year).first() or SalaryProfile.objects.order_by('-work_year').first()
        morning = float(profile.morning_leave_hours if profile else DEFAULT_MORNING_LEAVE_HOURS)
        evening = float(profile.evening_leave_hours if profile else DEFAULT_EVENING_LEAVE_HOURS)
        if self.leave_shift == self.LeaveShift.MIXED:
            day_index = (day - self.start_date).days
            return morning if day_index < int(self.morning_days or 0) else evening
        return evening if self.leave_shift == self.LeaveShift.EVENING else morning

    @property
    def credited_hours_label(self):
        total_minutes = round(float(self.credited_hours) * 60)
        return f'{total_minutes // 60} ساعت و {total_minutes % 60:02d} دقیقه'

    @property
    def days_count(self):
        if self.leave_type != self.LeaveType.DAILY:
            return 0
        end = self.end_date or self.start_date
        return (end - self.start_date).days + 1

    @property
    def start_date_jalali(self):
        return jdatetime.date.fromgregorian(date=self.start_date).strftime('%Y/%m/%d')

    @property
    def end_date_jalali(self):
        if not self.end_date:
            return None
        return jdatetime.date.fromgregorian(date=self.end_date).strftime('%Y/%m/%d')

    @property
    def requested_at_jalali(self):
        local_dt = timezone.localtime(self.requested_at)
        return jdatetime.datetime.fromgregorian(datetime=local_dt).strftime('%Y/%m/%d - %H:%M')

    @property
    def decided_at_jalali(self):
        if not self.decided_at:
            return None
        return jdatetime.datetime.fromgregorian(datetime=timezone.localtime(self.decided_at)).strftime('%Y/%m/%d - %H:%M')

    def __str__(self):
        return f"مرخصی {self.user.get_full_name()} — {self.start_date_jalali}"


class OfficialHoliday(models.Model):
    """تعطیلی رسمی که مدیر می‌تواند برای یک یا چند روز ثبت یا غیرفعال کند."""
    date = models.DateField(unique=True)
    title = models.CharField(max_length=150, default='تعطیلی رسمی')
    is_active = models.BooleanField(default=True)
    work_multiplier = models.DecimalField(max_digits=4, decimal_places=2, default=1.75, help_text='ضریب کارکرد در تعطیلی رسمی')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date']

    def __str__(self):
        return f'{self.title} — {self.date}'


class HolidayWorkAssignment(models.Model):
    """تنظیم مدیر برای اینکه کارمند در تعطیلی رسمی کار کرده یا ساعات تعطیلی به کارکردش اضافه شود."""
    class Shift(models.TextChoices):
        MORNING = 'morning', 'صبح'
        EVENING = 'evening', 'عصر'
        MIXED = 'mixed', 'ترکیبی صبح و عصر'

    holiday = models.ForeignKey(OfficialHoliday, on_delete=models.CASCADE, related_name='work_assignments')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='holiday_work_assignments')
    include_in_worked_hours = models.BooleanField(default=False, help_text='در صورت فعال بودن، ساعات شیفت به کارکرد اضافه می‌شود')
    shift = models.CharField(max_length=10, choices=Shift.choices, default=Shift.MORNING)
    morning_days = models.PositiveIntegerField(default=0, help_text='برای بازه چندروزه، تعداد روزهای صبح')
    evening_days = models.PositiveIntegerField(default=0, help_text='برای بازه چندروزه، تعداد روزهای عصر')
    multiplier = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True, help_text='ضریب اختصاصی؛ خالی یعنی ضریب خود تعطیلی')
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['holiday', 'user'], name='unique_holiday_work_user')]

    @property
    def configured_hours(self):
        if not self.include_in_worked_hours:
            return 0
        profile = SalaryProfile.objects.filter(work_year=jdatetime.date.fromgregorian(date=self.holiday.date).year).first() or SalaryProfile.objects.order_by('-work_year').first()
        morning = float(profile.morning_leave_hours if profile else DEFAULT_MORNING_LEAVE_HOURS)
        evening = float(profile.evening_leave_hours if profile else DEFAULT_EVENING_LEAVE_HOURS)
        if self.shift == self.Shift.EVENING:
            return evening
        if self.shift == self.Shift.MIXED:
            return morning * int(self.morning_days or 0) + evening * int(self.evening_days or 0)
        return morning

    @property
    def effective_multiplier(self):
        return float(self.multiplier if self.multiplier is not None else self.holiday.work_multiplier)

    def __str__(self):
        return f'{self.user.get_full_name()} — {self.holiday.date}'


# محاسبه ساعات و مبلغ تعطیلی رسمی روی همان فیش کارمند انجام می‌شود تا در گزارش و فیش قابل توضیح باشد.
def _holiday_work_for_payroll(payroll):
    start = jdatetime.date(payroll.jalali_year, payroll.jalali_month, 1).togregorian()
    end = jdatetime.date(payroll.jalali_year, payroll.jalali_month, days_in_jalali_month(payroll.jalali_year, payroll.jalali_month)).togregorian()
    assignments = HolidayWorkAssignment.objects.select_related('holiday').filter(user=payroll.user, include_in_worked_hours=True, holiday__is_active=True, holiday__date__range=(start, end))
    return list(assignments)


def _holiday_hours_for_payroll(payroll):
    total = 0.0
    for assignment in _holiday_work_for_payroll(payroll):
        log = AttendanceLog.objects.filter(user=payroll.user, date=assignment.holiday.date).first()
        total += float(log.worked_hours) if log and log.worked_hours else float(assignment.configured_hours)
    return round(total, 2)


MonthlyPayroll.holiday_work_hours = property(_holiday_hours_for_payroll)
MonthlyPayroll.holiday_work_explanation = property(lambda self: f'کارکرد تعطیلی رسمی: {self.holiday_work_hours:g} ساعت؛ با ضریب تنظیم‌شده محاسبه شد.' if self.holiday_work_hours else '')
MonthlyPayroll.holiday_work_pay = property(lambda self: round(sum(float(log.worked_hours) * self.hourly_wage * (assignment.effective_multiplier - 1) for assignment in _holiday_work_for_payroll(self) for log in [AttendanceLog.objects.filter(user=self.user, date=assignment.holiday.date).first()] if log and log.worked_hours)))


class EmployeePerformanceSettings(models.Model):
    """تنظیمات قابل‌تغییر رتبه‌بندی و پاداش کارکنان اداری."""
    key = models.CharField(max_length=30, unique=True, default='default')
    attendance_weight = models.PositiveSmallIntegerField(default=25)
    leave_weight = models.PositiveSmallIntegerField(default=10)
    progress_weight = models.PositiveSmallIntegerField(default=20)
    dropout_weight = models.PositiveSmallIntegerField(default=15)
    unregistered_debtor_weight = models.PositiveSmallIntegerField(default=15)
    speed_weight = models.PositiveSmallIntegerField(default=10)
    satisfaction_weight = models.PositiveSmallIntegerField(default=5)
    eligibility_threshold = models.DecimalField(max_digits=5, decimal_places=2, default=90)
    max_bonus_percent = models.DecimalField(max_digits=5, decimal_places=2, default=10)
    include_in_payslip = models.BooleanField(default=False)
    weekly_off_days = models.CharField(max_length=20, default='4', help_text='روزهای تعطیل هفتگی به‌صورت شمارهٔ پایتون (دوشنبه=۰ ... جمعه=۴ ... یکشنبه=۶)، جداشده با ویرگول؛ پیش‌فرض فقط جمعه')
    late_after_time = models.TimeField(null=True, blank=True, help_text='ساعت مجاز ورود؛ خالی = سنجش تأخیر غیرفعال')
    late_grace_minutes = models.PositiveSmallIntegerField(default=10, help_text='مهلت ارفاقی تأخیر (دقیقه)')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تنظیمات امتیازدهی کارکنان'

    @property
    def off_weekdays(self):
        return {int(x) for x in str(self.weekly_off_days or '').split(',') if x.strip().isdigit()}

    @property
    def weights(self):
        return {name: getattr(self, name) for name in (
            'attendance_weight', 'leave_weight', 'progress_weight', 'dropout_weight',
            'unregistered_debtor_weight', 'speed_weight', 'satisfaction_weight')}

    @property
    def total_weight(self):
        return sum(getattr(self, name) for name in (
            'attendance_weight', 'leave_weight', 'progress_weight', 'dropout_weight',
            'unregistered_debtor_weight', 'speed_weight', 'satisfaction_weight'))

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(key='default')
        return obj


class EmployeePerformanceRecord(models.Model):
    """ورودی‌های قابل‌ردگیری امتیاز عملکرد؛ امتیاز ماهانه از میانگین رکوردهای روزانه/هفتگی ساخته می‌شود."""
    PERIOD_CHOICES = [('daily', 'روزانه'), ('weekly', 'هفتگی'), ('monthly', 'ماهانه')]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='performance_records')
    period_type = models.CharField(max_length=10, choices=PERIOD_CHOICES, default='weekly')
    period_start = models.DateField()
    period_end = models.DateField()
    attendance_score = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    leave_score = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    progress_score = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    dropout_score = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    unregistered_debtor_score = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    speed_score = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    satisfaction_score = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    notes = models.TextField(blank=True, default='')
    approved_for_payslip = models.BooleanField(default=False)
    bonus_rejected = models.BooleanField(default=False, help_text='مدیر پاداش این ماه را رد کرده است')
    bonus_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    bonus_amount = models.PositiveIntegerField(default=0)
    # --- محاسبهٔ خودکار و مستند ---
    SOURCE_CHOICES = [('auto', 'خودکار'), ('manual', 'دستی (قدیمی)')]
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='manual')
    breakdown = models.JSONField(default=dict, blank=True, help_text='جزئیات مستند هر معیار: فرمول، اعداد مبنا، توصیه‌ها')
    weights_snapshot = models.JSONField(default=dict, blank=True, help_text='وزن‌ها و آستانهٔ لحظهٔ محاسبه؛ تغییر بعدی تنظیمات، سابقه را عوض نمی‌کند')
    coaching = models.JSONField(default=dict, blank=True, help_text='راهنمای بهبود: نقاط قوت/ضعف و اقدام‌های پیشنهادی')
    final_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    satisfaction_entered = models.BooleanField(default=False)
    is_final = models.BooleanField(default=False, help_text='دورهٔ تمام‌شده و قفل‌شده؛ فقط با «محاسبهٔ مجدد» مدیر تغییر می‌کند')
    computed_at = models.DateTimeField(null=True, blank=True)
    bonus_alert_sent = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-period_start', 'user_id']
        constraints = [models.UniqueConstraint(fields=['user', 'period_type', 'period_start', 'period_end'], name='unique_employee_performance_period')]

    @property
    def total_score(self):
        if self.final_score is not None:
            return float(self.final_score)
        if self.source == 'auto':
            return 0.0
        # رکوردهای دستیِ قدیمی با وزن‌های فعلی محاسبه می‌شوند
        s = EmployeePerformanceSettings.current()
        total = max(1, s.total_weight)
        return round(sum(float(getattr(self, field)) * getattr(s, weight) for field, weight in (
            ('attendance_score', 'attendance_weight'), ('leave_score', 'leave_weight'),
            ('progress_score', 'progress_weight'), ('dropout_score', 'dropout_weight'),
            ('unregistered_debtor_score', 'unregistered_debtor_weight'), ('speed_score', 'speed_weight'),
            ('satisfaction_score', 'satisfaction_weight'))) / total, 2)

    @property
    def threshold_used(self):
        snap = self.weights_snapshot or {}
        if 'eligibility_threshold' in snap:
            return float(snap['eligibility_threshold'])
        return float(EmployeePerformanceSettings.current().eligibility_threshold)

    @property
    def eligible_for_bonus(self):
        return self.total_score >= self.threshold_used

    @property
    def jalali_year_month(self):
        jd = jdatetime.date.fromgregorian(date=self.period_end)
        return jd.year, jd.month

    @property
    def bonus_explanation(self):
        """متن مستند برای فیش حقوقی."""
        if self.period_type != 'monthly' or not self.bonus_amount:
            return ''
        year, month = self.jalali_year_month
        return (f'پاداش عملکرد {PERSIAN_MONTHS[month - 1]} {year}: امتیاز {self.total_score:g} از ۱۰۰ '
                f'(آستانهٔ پاداش {self.threshold_used:g})؛ {float(self.bonus_percent):g}٪ حقوق پایه')


class FollowupQuotaItem(models.Model):
    """تاریخ ارجاع و اولین تماس هر مورد پیگیری؛ مبنای ثابتِ سهمیهٔ روزانه."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    term = models.ForeignKey('class_management.Term', on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=30)
    item_id = models.PositiveIntegerField()
    assigned_on = models.DateField()
    contacted_on = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'term', 'kind', 'item_id'], name='uniq_followup_quota_item')]


class FollowupRetryItem(models.Model):
    """پیگیری مجددِ «پاسخگو نبود» بعد از تمام شدن لیست اصلی؛ حداکثر در دو روز کاری."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    term = models.ForeignKey('class_management.Term', on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=30)
    item_id = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    due_on = models.DateField()
    done_on = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'term', 'kind', 'item_id'], name='uniq_followup_retry_item')]


class YearEndSettlement(models.Model):
    """تنظیم و تأیید عیدی/سنوات هر کارمند؛ مبلغ هنگام تأیید ثابت می‌شود."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='year_end_settlements')
    jalali_year = models.PositiveIntegerField()
    kind = models.CharField(max_length=10, choices=[('eidi', 'عیدی'), ('severance', 'سنوات')])
    installments = models.PositiveSmallIntegerField(default=1)
    start_year = models.PositiveIntegerField()
    start_month = models.PositiveSmallIntegerField(default=12)
    deduct_prepaid = models.BooleanField(default=True)
    approved = models.BooleanField(default=False)
    amount = models.PositiveBigIntegerField(default=0)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'jalali_year', 'kind'], name='unique_year_end_per_user')]


class RecruitmentPoints(models.Model):
    """امتیاز هر نوع جذب در یک ترم."""
    term = models.OneToOneField('class_management.Term', on_delete=models.CASCADE, related_name='+')
    points = models.JSONField(default=dict)


class RecruitmentManual(models.Model):
    """جذب قدیمیِ بدون کارمند که مدیر دستی به یک کارمند داده است."""
    term = models.ForeignKey('class_management.Term', on_delete=models.CASCADE, related_name='+')
    category = models.CharField(max_length=20)
    person = models.CharField(max_length=20)
    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['term', 'category', 'person'], name='unique_manual_recruit')]

