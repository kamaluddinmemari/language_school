from datetime import time as datetime_time
from django.db import models
from django.utils import timezone
from accounts.models import User
from accounts.archive import keep_as_archived_student
import jdatetime


def _jalali(dt):
    if not dt:
        return None
    local_dt = timezone.localtime(dt)
    return jdatetime.datetime.fromgregorian(datetime=local_dt).strftime('%Y/%m/%d - %H:%M')


_PERSIAN_ARABIC_DIGITS = '۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩'
_DIGIT_TRANSLATION = str.maketrans(_PERSIAN_ARABIC_DIGITS, '01234567890123456789')


def normalize_digits(value):
    """ارقام فارسی/عربی را به انگلیسی تبدیل و هر کاراکتر غیرعددی (فاصله، خط تیره،...) را حذف می‌کند."""
    if not value:
        return ''
    translated = str(value).translate(_DIGIT_TRANSLATION)
    return ''.join(ch for ch in translated if ch.isdigit())


def normalize_national_code(value):
    return normalize_digits(value)


def normalize_phone(value):
    """
    شماره موبایل را به فرمت یکسان ۱۱ رقمیِ «۰۹xxxxxxxxx» برمی‌گرداند، تا نسخه‌های
    مختلف نوشتنِ یک شماره (با/بدون صفر ابتدایی، با پیش‌شماره ۹۸ یا +۹۸، با فاصله
    یا خط تیره) در تطبیق افراد یکی شناخته شوند.
    """
    digits = normalize_digits(value)
    if not digits:
        return ''
    if digits.startswith('0098'):
        digits = digits[4:]
    elif digits.startswith('98') and len(digits) > 10:
        digits = digits[2:]
    if not digits.startswith('0'):
        digits = '0' + digits
    return digits


def build_person_key(national_code, phone, first_name, last_name):
    national = ''.join(str(national_code or '').split()).strip()
    if national:
        return f'national:{national}'
    phone_value = ''.join(str(phone or '').split()).strip()
    name = ' '.join(f"{first_name or ''} {last_name or ''}".split()).casefold()
    return f'phone:{phone_value}|name:{name}' if phone_value else f'name:{name}'


def build_identity_key(national_code, phone, first_name, last_name, level=''):
    person = build_person_key(national_code, phone, first_name, last_name)
    normalized_level = ' '.join(str(level or '').split()).casefold()
    return f'{person}|level:{normalized_level}' if normalized_level else person


def auto_mark_unregistered_registered(student, term_id=None, slot_id=None):
    """
    اگر دانش‌آموز در ترم انتخاب‌شده ثبت‌نام شد، ردیف‌های همان هویت در آن ترم
    و ترم‌های قدیمی‌تری که در فهرست فعال نمایش داده می‌شوند «ثبت‌نام شد» می‌شوند.
    کد ملی معیار قطعی است؛ در نبود آن، موبایل همراه با نام کامل جایگزین می‌شود.
    """
    from django.db.models import Q
    national_raw = (getattr(student, 'national_code', '') or '').strip()
    national = normalize_national_code(national_raw)
    phone = (getattr(student, 'phone', '') or '').strip()
    phone_key = normalize_phone(phone)
    first = (getattr(student, 'first_name', '') or '').strip()
    last = (getattr(student, 'last_name', '') or '').strip()
    if national:
        # کد ملی ممکن است با رقم فارسی/عربی ذخیره شده باشد و برابری SQL آن را پیدا نکند.
        # نام کامل فقط کاندیدا می‌سازد؛ پایین‌تر کد و تلفن نرمال‌شده دقیق تطبیق داده می‌شوند.
        q = Q(national_code=national)
        if first and last:
            q |= Q(first_name=first, last_name=last)
    elif phone and first and last:
        # شماره‌های قدیمی ممکن است با +98، رقم فارسی یا فاصله ذخیره شده باشند.
        q = Q(phone=phone, first_name=first, last_name=last) | Q(first_name=first, last_name=last)
    elif first and last:
        q = Q(first_name=first, last_name=last)
    else:
        return 0
    rows = UnregisteredStudent.objects.filter(q, status=UnregisteredStudent.Status.TRACKING)
    if term_id:
        from class_management.models import Term
        term = Term.objects.filter(pk=term_id).first()
        if term:
            earlier_terms = Term.objects.filter(
                Q(year__lt=term.year) | Q(year=term.year, term_number__lt=term.term_number)
            )
            rows = rows.filter(Q(term_id=term_id) | Q(term__in=earlier_terms) | Q(term__isnull=True))
        else:
            rows = rows.filter(Q(term_id=term_id) | Q(term__isnull=True))
    count = 0
    for row in rows.iterator():
        row_national = normalize_national_code(row.national_code)
        row_phone = normalize_phone(row.phone)
        same_name = row.first_name.strip() == first and row.last_name.strip() == last
        if national:
            if row_national and row_national != national:
                continue
            if not row_national and not (phone_key and row_phone == phone_key and same_name):
                continue
        elif phone_key and not (row_phone == phone_key and same_name):
            continue
        row.status = UnregisteredStudent.Status.REGISTERED
        row.registered_at = timezone.now()
        if term_id and not row.term_id:
            row.term_id = term_id
        row.save()
        count += 1
    return count


_UNREGISTERED_RECONCILE_AT = {}


def reconcile_unregistered_for_term(term_id):
    """ثبت‌نام‌های موجود را هم گروهی با فهرست پیگیری تطبیق می‌دهد؛ برای ترمیم داده‌های قدیمیِ جاافتاده از signal."""
    if not term_id:
        return 0
    import time
    now = time.monotonic()
    if now - _UNREGISTERED_RECONCILE_AT.get(str(term_id), 0) < 15:
        return 0
    from django.db.models import Q
    from class_management.models import ClassSlotEnrollment, Term
    term = Term.objects.filter(pk=term_id).first()
    if not term:
        return 0
    earlier_terms = Term.objects.filter(
        Q(year__lt=term.year) | Q(year=term.year, term_number__lt=term.term_number)
    )
    enrollments = ClassSlotEnrollment.objects.filter(
        class_slot__term_id=term.pk, student__role='student',
    ).exclude(is_carryover=True, carryover_confirmed=False).select_related('student').only(
        'student_id', 'student__national_code', 'student__phone', 'student__first_name', 'student__last_name',
    )
    codes, phone_names, phone_name_codes, names = set(), set(), {}, set()
    for enrollment in enrollments:
        person = enrollment.student
        code = normalize_national_code(person.national_code)
        phone = normalize_phone(person.phone)
        name = ' '.join(f'{person.first_name or ""} {person.last_name or ""}'.replace('ي', 'ی').replace('ك', 'ک').split()).casefold()
        if not name:
            continue
        if code:
            codes.add(code)
        if phone:
            phone_names.add((phone, name))
            phone_name_codes.setdefault((phone, name), set())
            if code:
                phone_name_codes[(phone, name)].add(code)
        else:
            names.add(name)
    if not codes and not phone_names and not names:
        _UNREGISTERED_RECONCILE_AT[str(term_id)] = now
        return 0
    records = UnregisteredStudent.objects.filter(status=UnregisteredStudent.Status.TRACKING).filter(
        Q(term_id=term.pk) | Q(term__in=earlier_terms) | Q(term__isnull=True)
    ).only('id', 'national_code', 'phone', 'first_name', 'last_name', 'term_id')
    changed, timestamp = [], timezone.now()
    for row in records.iterator(chunk_size=1000):
        row_code = normalize_national_code(row.national_code)
        row_phone = normalize_phone(row.phone)
        row_name = ' '.join(f'{row.first_name or ""} {row.last_name or ""}'.replace('ي', 'ی').replace('ك', 'ک').split()).casefold()
        matched = row_code in codes if row_code else False
        if not matched and row_phone and row_name and (row_phone, row_name) in phone_names:
            # کد ملی‌های غیرخالی و متفاوت همیشه اشخاص مستقل هستند.
            matching_codes = phone_name_codes.get((row_phone, row_name), set())
            matched = not row_code or not matching_codes
        if not matched and not row_code and not row_phone and row_name in names:
            matched = True
        if matched:
            row.status = UnregisteredStudent.Status.REGISTERED
            row.registered_at = timestamp
            if not row.term_id:
                row.term_id = term.pk
            changed.append(row)
    if changed:
        UnregisteredStudent.objects.bulk_update(changed, ['status', 'registered_at', 'term'])
    _UNREGISTERED_RECONCILE_AT[str(term_id)] = now
    return len(changed)


def get_current_term():
    """
    ترم جاری؛ منبع واحد در class_management.models.get_current_term است: معیار اصلی تاریخ شروع پیش‌ثبت‌نام
    (یک هفته از آن تاریخ) یا رسیدن تاریخ شروع ترم، و تیک اختیاریِ «آخرین ترم موجود» بیرون از بازهٔ پیش‌ثبت‌نام.
    """
    from class_management.models import get_current_term as resolve_current_term
    return resolve_current_term()


class NewLead(models.Model):
    """لیست انتظار ورودی‌های جدید — سرنخ‌های تازه که هنوز مشخص نیست ثبت‌نام می‌کنند یا نه"""

    class Status(models.TextChoices):
        PENDING = 'pending', 'در انتظار پیگیری'
        REGISTERED = 'registered', 'ثبت‌نام شد'
        CANCELLED = 'cancelled', 'کنسل شد'

    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    father_name = models.CharField(max_length=150, blank=True)
    national_code = models.CharField(max_length=20, blank=True)
    birth_date = models.DateField(null=True, blank=True)
    phone = models.CharField(max_length=20)
    term = models.ForeignKey('class_management.Term', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    identity_key = models.CharField(max_length=255, blank=True, default='', editable=False)
    requested_level = models.CharField(max_length=50, blank=True, default='', help_text='سطح مورد تقاضا برای ثبت‌نام ترم آینده (کد یکی از سطوح استاندارد)')
    gender = models.CharField(max_length=10, blank=True, default='', help_text='جنسیت (female/male) برای شمارش متقاضیان هر سطح')
    assigned_to = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_new_leads', help_text='کارمندی که پیگیری این فرد به او سپرده شده است')

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    followup1_at = models.DateTimeField(null=True, blank=True)
    followup1_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    followup2_at = models.DateTimeField(null=True, blank=True)
    followup2_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    registered_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    no_response = models.BooleanField(default=False, help_text='کارمند برای تماس با این فرد پاسخ دریافت نکرده است')

    deposit_amount = models.PositiveIntegerField(null=True, blank=True, help_text='مبلغ بیعانه (تومان)')
    deposit_paid_at = models.DateTimeField(null=True, blank=True)

    description = models.TextField(blank=True, default='', help_text='توضیحات آزاد ثبت‌شده توسط مدیر برای این سرنخ')

    needs_level_test = models.BooleanField(default=False, help_text='این فرد برای تعیین سطح به صف مدیر آموزش ارجاع داده شده')
    needs_level_test_marked_at = models.DateTimeField(null=True, blank=True)
    level_test = models.ForeignKey(
        'level_tests.LevelTest', on_delete=models.SET_NULL, null=True, blank=True, related_name='new_leads',
        help_text='آزمون تعیین‌سطحی که خودکار برای این سرنخ ساخته شده',
    )
    # پر بودن یعنی «تعیین سطح شده و ثبت‌نام نکرده» و در پیگیری جداگانه‌اش حساب می‌شود
    lt_listed_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(
            fields=['term', 'identity_key'],
            condition=models.Q(term__isnull=False) & ~models.Q(identity_key=''),
            name='uniq_newlead_term_identity',
        )]

    def save(self, *args, **kwargs):
        self.identity_key = build_identity_key(self.national_code, self.phone, self.first_name, self.last_name)
        super().save(*args, **kwargs)

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)

    @property
    def birth_date_jalali(self):
        if not self.birth_date:
            return None
        return jdatetime.date.fromgregorian(date=self.birth_date).strftime('%Y/%m/%d')

    @property
    def followup1_at_jalali(self):
        return _jalali(self.followup1_at)

    @property
    def followup2_at_jalali(self):
        return _jalali(self.followup2_at)

    @property
    def registered_at_jalali(self):
        return _jalali(self.registered_at)

    @property
    def cancelled_at_jalali(self):
        return _jalali(self.cancelled_at)

    @property
    def deposit_paid_at_jalali(self):
        return _jalali(self.deposit_paid_at)

    @property
    def needs_level_test_marked_at_jalali(self):
        return _jalali(self.needs_level_test_marked_at)

    @property
    def age(self):
        """سن فعلی (به سال) — محاسبه‌ی خودکار از روی تاریخ تولد، برای نمایش در لیست ورودی‌های جدید"""
        if not self.birth_date:
            return None
        today = timezone.localdate()
        years = today.year - self.birth_date.year
        if (today.month, today.day) < (self.birth_date.month, self.birth_date.day):
            years -= 1
        return years

    @property
    def term_title(self):
        return self.term.title if self.term else None

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.get_status_display()})"


class NewLeadFollowup(models.Model):
    answered = models.BooleanField(default=True)
    """هر بار پیگیری یک سرنخ لیست انتظار — بدون محدودیت تعداد؛ تاریخ و ساعت هر بار ثبت می‌شود"""
    lead = models.ForeignKey(NewLead, on_delete=models.CASCADE, related_name='followups')
    followed_up_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    followed_up_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['followed_up_at', 'id']

    @property
    def followed_up_at_jalali(self):
        return _jalali(self.followed_up_at)


class UnregisteredStudent(models.Model):
    """زبان‌آموزی که استادی معرفی کرده ولی هنوز ثبت‌نام نکرده — نیازمند پیگیری آموزشگاه"""

    class Status(models.TextChoices):
        TRACKING = 'tracking', 'در حال پیگیری'
        REGISTERED = 'registered', 'ثبت‌نام شد'
    class FollowupCategory(models.TextChoices):
        UNPAID = 'unpaid', 'فرد هنوز شهریه پرداخت نکرده است'
        DROPOUT = 'dropout', 'فرد کلاً این ترم سر کلاس نبوده'
        WAITING = 'waiting', 'بازگشت به لیست منتظر ثبت‌نام'
        NONE = 'none', 'بدون برچسب'

    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    class_level = models.CharField(max_length=50)
    suggested_level = models.CharField(max_length=50, blank=True, default='', help_text='سطح پیشنهادیِ دستی برای ثبت‌نام این فرد؛ اگر پر باشد پیشنهاد کلاس بر اساس آن انجام می‌شود')
    national_code = models.CharField(max_length=20, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    row_description = models.TextField(blank=True, default='', help_text='توضیح قابل ویرایش برای نمایش در ردیف پیگیری')
    identity_key = models.CharField(max_length=255, blank=True, default='', editable=False)
    tuition_price = models.PositiveIntegerField(null=True, blank=True, help_text='قیمت شهریه‌ی پیشنهادی')
    gender = models.CharField(
        max_length=10, blank=True, default='',
        help_text='جنسیت فرد (male/female) — خودکار از جنسیت کلاسی که در آن قرار دارد؛ خالی = نامشخص (کلاس مختلط)',
    )

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.TRACKING)
    followup_category = models.CharField(
        max_length=12, choices=FollowupCategory.choices, default=FollowupCategory.UNPAID,
        help_text='تفکیک یکپارچهٔ فرد ثبت‌نام‌نشده/شهریه‌نداده از فرد ریزشی و موارد بازگشته به لیست انتظار',
    )
    not_coming = models.BooleanField(default=False, help_text='علامت‌گذاری شده که فرد کلاً نمی‌آید')
    contacted = models.BooleanField(default=False, help_text='برای این فرد تماس گرفته شده است')
    no_answer = models.BooleanField(default=False)  # «فرد جواب نداد»
    in_class = models.BooleanField(default=False)  # «فرد سر کلاس است» (قطعاً می‌آید؛ در جذب حساب نمی‌شود)
    last_change_at = models.DateTimeField(null=True, blank=True)
    last_change_text = models.CharField(max_length=255, blank=True, default='')  # همگام‌سازی/جابه‌جایی/اپ
    respondent = models.CharField(max_length=10, blank=True, default='', choices=[('self', 'خود فرد'), ('father', 'پدر'), ('mother', 'مادر')], help_text='فرد پاسخ‌گو در تماس')
    respondent = models.CharField(max_length=10, blank=True, default='', choices=[('self', 'خود فرد'), ('father', 'پدر'), ('mother', 'مادر')], help_text='فرد پاسخ‌گو در تماس')
    registered_at = models.DateTimeField(null=True, blank=True)
    term = models.ForeignKey(
        'class_management.Term', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='ترمی که این فرد در آن ثبت شده — برای فیلتر ترمی در صفحه‌ی پیگیری',
    )

    claims_registered = models.BooleanField(
        default=False,
        help_text='فرد می‌گوید ثبت‌نام کرده است ولی اسمش در لیست نیست — نیازمند بررسی',
    )
    claim_reviewed = models.BooleanField(default=False, help_text='ادعای ثبت‌نام بررسی شده است')

    # ریزشیِ استخراج‌شده از مقایسه‌ی اکسلِ دو ترم متوالی (ترم اخیر و ترم قبلش) — بدون نیاز به رفتن به بخش ریزشی‌ها
    is_dropout = models.BooleanField(default=False, help_text='ریزشی استخراج‌شده از مقایسه‌ی اکسل دو ترم متوالی')
    dropout_from_term = models.ForeignKey(
        'class_management.Term', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    # فرد در لیست یک کلاس هست ولی در کلاس درست ثبت‌نام نشده (از دکمه‌ی «فرد در این کلاس نیست» در حضور و غیاب)
    is_misplaced = models.BooleanField(default=False, help_text='در کلاس درست ثبت‌نام نشده — جابجا شود')
    misplaced_from_slot = models.ForeignKey(
        'class_management.ClassSlot', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    # کلاسی که استاد/اپ فرد را در آن ثبت کرده (منبع «درست»؛ برخلاف لیست ثبت‌نام سیستم که ممکن است اشتباه باشد)
    reported_slot = models.ForeignKey(
        'class_management.ClassSlot', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    # منشأ انتقال از دکمه‌های «حضور و غیاب» در اپ مدیریت کلاس‌ها:
    #   attending = فرد سر کلاس می‌آید ولی ثبت‌نام نکرده | not_in_class = فرد اصلاً در این کلاس نیست
    ATTENDANCE_TRANSFER_CHOICES = [('', 'خیر'), ('attending', 'در کلاس حضور دارد'), ('not_in_class', 'اصلاً در این کلاس نیست'), ('never_came', 'کلاً نیامده')]
    attendance_transfer = models.CharField(
        max_length=14, blank=True, default='', choices=ATTENDANCE_TRANSFER_CHOICES,
        help_text='اگر از دکمه‌های حضور و غیابِ اپ به پیگیری منتقل شده باشد، نوع انتقال',
    )

    # وقتی فردِ «کلاً نیامده» بعداً در کلاس دیگری پیدا شد: توضیح زردرنگ «از کدام کلاس/استاد/سطح ← به کدام»
    relocation_note = models.TextField(blank=True, default='', help_text='توضیح جابجایی (کلاس قدیمی ← کلاس درست) — زرد')

    # آخرین جابه‌جایی بین «لیست پیگیری (بالا)» و «منتظر ثبت‌نام (پایین)»: up = از پایین به بالا، down = از بالا به پایین
    move_direction = models.CharField(max_length=4, blank=True, default='', choices=[('', '—'), ('up', 'از منتظر ثبت‌نام به پیگیری'), ('down', 'از پیگیری به منتظر ثبت‌نام')])
    moved_at = models.DateTimeField(null=True, blank=True, help_text='تاریخ و ساعت آخرین جابه‌جایی بین دو لیست')
    # برچسبِ ردیف پیش از برگشت به لیست پایین؛ با برگشت به لیست بالا دوباره همان برچسب برمی‌گردد (none = بدون برچسب)
    category_before_move = models.CharField(max_length=12, blank=True, default='')

    submitted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='submitted_unregistered_students')
    assigned_to = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_unregistered_students',
        help_text='کارمندی که پیگیری این فرد به او سپرده شده است',
    )
    # برچسب «استرداد وجه» برای کسی که ثبت‌نام ترم قبلش برگشت خورده است
    refund_label = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(
            fields=['term', 'identity_key'],
            condition=models.Q(term__isnull=False) & ~models.Q(identity_key=''),
            name='uniq_unregistered_term_identity',
        )]

    def save(self, *args, **kwargs):
        self.identity_key = build_identity_key(self.national_code, self.phone, self.first_name, self.last_name, self.class_level)
        # هر نتیجهٔ تازهٔ دیگری وضعیت «سر کلاس است» را برمی‌دارد
        if getattr(self, 'in_class', False) and (self.contacted or self.no_answer or self.not_coming):
            self.in_class = False
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = list(kwargs['update_fields']) + ['in_class']
        super().save(*args, **kwargs)

    @property
    def latest_level(self):
        cached = self.__dict__.get('_latest_level_cache')
        if cached is None:  # در یک درخواست چندبار صدا زده می‌شود؛ فقط یک‌بار کوئری بزن
            person_key = build_person_key(self.national_code, self.phone, self.first_name, self.last_name)
            cached = type(self).objects.filter(
                term=self.term,
                identity_key__startswith=person_key + '|level:',
            ).order_by('-created_at', '-id').values_list('class_level', flat=True).first() or self.class_level
            self.__dict__['_latest_level_cache'] = cached
        return cached

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)

    @property
    def registered_at_jalali(self):
        return _jalali(self.registered_at)

    @property
    def moved_at_jalali(self):
        return _jalali(self.moved_at)

    @property
    def last_change_at_jalali(self):
        return _jalali(self.last_change_at)

    @property
    def followup_count(self):
        prefetched = getattr(self, '_prefetched_objects_cache', {}).get('followups')
        if prefetched is not None:  # prefetch_related شده: بدون کوئری اضافه
            return len(prefetched)
        return self.followups.count()

    @property
    def last_followup_at_jalali(self):
        prefetched = getattr(self, '_prefetched_objects_cache', {}).get('followups')
        if prefetched is not None:
            last = max(prefetched, key=lambda f: f.followed_up_at, default=None)
        else:
            last = self.followups.order_by('-followed_up_at').first()
        return _jalali(last.followed_up_at) if last else None

    @property
    def term_title(self):
        return self.term.title if self.term else None

    def __str__(self):
        return f"{self.first_name} {self.last_name} — {self.class_level}"


class UnregisteredStudentFollowup(models.Model):
    """هر بار که کسی روی «پیگیری» برای یک زبان‌آموز ثبت‌نام‌نشده می‌زند، یک ردیف اینجا ثبت می‌شود — بدون محدودیت تعداد"""
    student = models.ForeignKey(UnregisteredStudent, on_delete=models.CASCADE, related_name='followups')
    followed_up_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    followed_up_at = models.DateTimeField(auto_now_add=True)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-followed_up_at']

    @property
    def followed_up_at_jalali(self):
        return _jalali(self.followed_up_at)


class Debtor(models.Model):
    """بدهکاران — افرادی که مبلغی به آموزشگاه بدهکارند و باید پیگیری/تسویه شوند"""

    class Status(models.TextChoices):
        PENDING = 'pending', 'در حال پیگیری'
        SETTLED = 'settled', 'تسویه شد'
    class FollowupCategory(models.TextChoices):
        UNPAID = 'unpaid', 'فرد هنوز شهریه پرداخت نکرده است'
        DROPOUT = 'dropout', 'فرد کلاً این ترم سر کلاس نبوده'
        NONE = 'none', 'بدون برچسب'

    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=20, blank=True, default='')
    identity_key = models.CharField(max_length=255, blank=True, default='', editable=False)
    class_level = models.CharField(max_length=50, blank=True)
    debt_amount = models.PositiveIntegerField(default=0)
    description = models.TextField(blank=True)
    row_description = models.TextField(blank=True, default='', help_text='توضیح قابل ویرایش برای نمایش در ردیف پیگیری')

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    settled_at = models.DateTimeField(null=True, blank=True)
    followup_category = models.CharField(
        max_length=12, choices=FollowupCategory.choices, default=FollowupCategory.UNPAID,
        help_text='دستهٔ یکپارچهٔ وضعیت پیگیری شهریه',
    )
    not_coming = models.BooleanField(default=False, help_text='علامت‌گذاری شده که فرد کلاً نمی‌آید')
    contacted = models.BooleanField(default=False, help_text='برای این فرد تماس گرفته شده است')
    respondent = models.CharField(max_length=10, blank=True, default='', choices=[('self', 'خود فرد'), ('father', 'پدر'), ('mother', 'مادر')], help_text='فرد پاسخ‌گو در تماس')
    respondent = models.CharField(max_length=10, blank=True, default='', choices=[('self', 'خود فرد'), ('father', 'پدر'), ('mother', 'مادر')], help_text='فرد پاسخ‌گو در تماس')
    term = models.ForeignKey(
        'class_management.Term', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='ترمی که این فرد در آن ثبت شده — برای فیلتر ترمی در صفحه‌ی پیگیری',
    )

    claims_settled = models.BooleanField(
        default=False,
        help_text='فرد می‌گوید بدهی‌اش تسویه شده است — نیازمند بررسی',
    )
    claim_reviewed = models.BooleanField(default=False, help_text='ادعای تسویه بدهی بررسی شده است')

    # دانش‌آموزِ منتقل‌شده همراه «انتقال کلاس به ترم بعد» — تا ثبت‌نام قطعی، بدهکار و «منتظر ثبت‌نام» است
    student = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    awaiting_registration = models.BooleanField(
        default=False,
        help_text='دانش‌آموز انتقالی از ترم قبل — در دست بررسی و منتظر ثبت‌نام',
    )
    carried_from_term = models.ForeignKey(
        'class_management.Term', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    source_slot = models.ForeignKey(
        'class_management.ClassSlot', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='کلاس ترم جدیدی که اسم فرد در آن به‌صورت خاکستری آمده است',
    )

    assigned_to = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_debtors',
        help_text='کارمندی که پیگیری این بدهکار به او سپرده شده است',
    )
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(
            fields=['term', 'identity_key'],
            condition=models.Q(term__isnull=False) & ~models.Q(identity_key=''),
            name='uniq_debtor_term_identity',
        )]

    def save(self, *args, **kwargs):
        self.identity_key = build_identity_key('', self.phone, self.first_name, self.last_name)
        super().save(*args, **kwargs)

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)

    @property
    def settled_at_jalali(self):
        return _jalali(self.settled_at)

    @property
    def followup_count(self):
        prefetched = getattr(self, '_prefetched_objects_cache', {}).get('followups')
        if prefetched is not None:  # prefetch_related شده: بدون کوئری اضافه
            return len(prefetched)
        return self.followups.count()

    @property
    def last_followup_at_jalali(self):
        prefetched = getattr(self, '_prefetched_objects_cache', {}).get('followups')
        if prefetched is not None:
            last = max(prefetched, key=lambda f: f.followed_up_at, default=None)
        else:
            last = self.followups.order_by('-followed_up_at').first()
        return _jalali(last.followed_up_at) if last else None

    @property
    def term_title(self):
        return self.term.title if self.term else None

    def __str__(self):
        return f"{self.first_name} {self.last_name} — {self.debt_amount} تومان"


class DebtorFollowup(models.Model):
    """هر بار پیگیری بدهکار — بدون محدودیت تعداد"""
    debtor = models.ForeignKey(Debtor, on_delete=models.CASCADE, related_name='followups')
    followed_up_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    followed_up_at = models.DateTimeField(auto_now_add=True)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-followed_up_at']

    @property
    def followed_up_at_jalali(self):
        return _jalali(self.followed_up_at)


class DiscountedPerson(models.Model):
    """آرشیو افراد دارای تخفیف — نام، کد ملی، درصد و علت تخفیف، و تاریخ پایان اعتبار تخفیف"""

    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    national_code = models.CharField(max_length=20, blank=True)
    discount_percent = models.PositiveIntegerField(help_text='درصد تخفیف (۰ تا ۱۰۰)')
    reason = models.CharField(max_length=255, blank=True, help_text='علت تخفیف')
    valid_until = models.DateField(null=True, blank=True, help_text='پایان اعتبار تخفیف')

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def created_at_jalali(self):
        return _jalali(self.created_at)

    @property
    def valid_until_jalali(self):
        if not self.valid_until:
            return None
        jd = jdatetime.date.fromgregorian(date=self.valid_until)
        return jd.strftime('%Y/%m/%d')

    @property
    def is_expired(self):
        if not self.valid_until:
            return False
        return self.valid_until < timezone.localdate()

    def __str__(self):
        return f"{self.first_name} {self.last_name} — {self.discount_percent}%"


class DropoutFollowup(models.Model):
    """پیگیری نامحدود دانش‌آموزی که از یک ترم به ترم بعد ثبت‌نام نکرده است."""
    student = models.ForeignKey(User, on_delete=keep_as_archived_student, related_name='dropout_followups')
    from_term = models.ForeignKey('class_management.Term', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    to_term = models.ForeignKey('class_management.Term', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    followed_up_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    followed_up_at = models.DateTimeField(auto_now_add=True)
    note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ['-followed_up_at']

    @property
    def followed_up_at_jalali(self):
        return _jalali(self.followed_up_at)

    @property
    def followed_up_by_name(self):
        return self.followed_up_by.get_full_name() if self.followed_up_by else ''


class ExcelDropout(models.Model):
    """ریزشیِ استخراج‌شده از مقایسه‌ی اکسلِ دو ترم متوالی (برای جفت‌ترم‌هایی که «ترم اخیر و ترم قبلش» نیستند) — در بخش ریزشی‌ها نمایش داده می‌شود."""
    student = models.ForeignKey(User, on_delete=keep_as_archived_student, related_name='excel_dropouts')
    from_term = models.ForeignKey('class_management.Term', on_delete=models.CASCADE, related_name='+', null=True, blank=True)
    to_term = models.ForeignKey('class_management.Term', on_delete=models.CASCADE, related_name='+')
    level = models.CharField(max_length=50, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['student', 'from_term', 'to_term'], name='uniq_excel_dropout_pair')]


class EmployeeFollowupDeadlineRule(models.Model):
    """موعد شش عنوان پیگیری کارمندان برای یک ترم؛ هر عنوان تاریخ ثابت یا پایان هفتهٔ ترم دارد."""
    class Mode(models.TextChoices):
        DATE = 'date', 'تاریخ مشخص'
        TERM_WEEK = 'term_week', 'هفتهٔ ترم'
        TERM_SESSION = 'term_session', 'جلسهٔ ترم'

    class FollowupType(models.TextChoices):
        UNREGISTERED = 'unregistered', 'پیگیری افراد ثبت‌نام‌نشده'
        DEBTORS = 'debtors', 'پیگیری بدهکاران'
        WAITING_LIST = 'waiting-list', 'پیگیری لیست انتظار'
        CONSECUTIVE_DROPOUTS = 'consecutive-dropouts', 'پیگیری ریزشی‌های دو ترم متوالی'
        CLASS_SURVEY = 'class-survey', 'پیگیری نظرسنجی کلاس‌ها'
        GRADUATE_INFORMATION = 'graduate-information', 'ارسال و دریافت اطلاعات فارغ‌التحصیلان'
        LIBRARY = 'library', 'پیگیری کتابخانه'
        WEAK_STUDENTS = 'weak-students', 'اخذ لیست دانش‌آموزان ضعیف'
        MISSED_EXAM = 'missed-exam', 'پیگیری دانش‌آموزانی که امتحان نداده‌اند'
        LEVEL_TEST = 'level-test-unregistered', 'پیگیری افراد تعیین سطح شده و ثبت‌نام نکرده'

    NOWRUZ_GRACE_DAYS = 5

    term = models.ForeignKey(
        'class_management.Term', on_delete=models.CASCADE,
        related_name='employee_followup_deadline_rules',
    )
    followup_type = models.CharField(max_length=30, choices=FollowupType.choices, default=FollowupType.UNREGISTERED)
    enabled = models.BooleanField(default=False)
    is_recurring = models.BooleanField(default=False, help_text='این ددلاین برای همهٔ ترم‌ها و سال‌های آینده تکرار شود')
    alert_enabled = models.BooleanField(default=True, help_text='پیش از ددلاین برای آماده‌سازی پیگیری پیام تولید شود')
    alert_days_before = models.PositiveSmallIntegerField(default=2, help_text='چند روز پیش از ددلاین پیام هشدار ساخته شود')
    alert_title = models.CharField(max_length=180, blank=True, default='', help_text='عنوان سفارشی پیام هشدار؛ خالی = عنوان پیش‌فرض')
    alert_body = models.TextField(blank=True, default='', help_text='متن سفارشی پیام هشدار؛ خالی = متن پیش‌فرض')
    alert_is_starred = models.BooleanField(default=True, help_text='پیام راهنما ستاره‌دار باشد')
    alert_is_information = models.BooleanField(default=True, help_text='پیام اطلاع‌رسانی و بدون تیک انجام باشد')
    alert_show_body_with_title = models.BooleanField(default=True, help_text='متن پیام کنار عنوان نمایش داده شود')
    mode = models.CharField(max_length=12, choices=Mode.choices, default=Mode.DATE)
    deadline_date = models.DateField(null=True, blank=True, help_text='تاریخ شروع بازهٔ ددلاین')
    deadline_time = models.TimeField(default=datetime_time(23, 59), help_text='ساعت شروع ددلاین')
    deadline_end_date = models.DateField(null=True, blank=True, help_text='تاریخ پایان بازهٔ ددلاین')
    deadline_end_time = models.TimeField(default=datetime_time(23, 59), help_text='ساعت پایان ددلاین')
    deadline_week = models.PositiveSmallIntegerField(null=True, blank=True, help_text='هفتهٔ شروع ددلاین')
    deadline_end_week = models.PositiveSmallIntegerField(null=True, blank=True, help_text='هفتهٔ پایان ددلاین')
    deadline_session_number = models.PositiveSmallIntegerField(null=True, blank=True, help_text='جلسهٔ شروع ددلاین')
    deadline_end_session_number = models.PositiveSmallIntegerField(null=True, blank=True, help_text='جلسهٔ پایان ددلاین')
    reference_slot = models.ForeignKey('class_management.ClassSlot', on_delete=models.SET_NULL, null=True, blank=True, related_name='employee_followup_deadline_rules')
    assigned_employees = models.ManyToManyField(
        User, blank=True, related_name='employee_followup_deadline_rules',
    )
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['term', 'followup_type', 'is_recurring'], name='unique_employee_followup_deadline_per_scope')]

    def _date_limit(self):
        """ددلاین تاریخ‌دار تا جلسهٔ اول ترم بعد مجاز است (تعطیلات بین دو ترم هم جزو بازه است)."""
        following = type(self.term).objects.filter(start_date__gt=self.term.start_date).order_by('start_date', 'id').first()
        if following and (not self.term.end_date or following.start_date > self.term.end_date):
            return following.start_date
        return self.term.end_date

    def resolved_deadline_at(self):
        if not self.enabled:
            return None
        due_date = self.deadline_date
        if self.mode == self.Mode.TERM_WEEK and self.deadline_week and self.term_id:
            from datetime import timedelta
            due_date = self.term.start_date + timedelta(days=(int(self.deadline_week) * 7) - 1)
        elif self.mode == self.Mode.TERM_SESSION and self.deadline_session_number and self.term_id:
            # یک کلاس نماینده، تقویم واقعی جلسات ترم (ازجمله تعطیلات) را تعیین می‌کند.
            from class_management.attendance import attendance_session_dates_for_slot
            slot = self.reference_slot or self.term.class_slots.order_by('id').first()
            dates = attendance_session_dates_for_slot(slot, session_count=max(15, int(self.deadline_session_number))) if slot else []
            due_date = dates[int(self.deadline_session_number) - 1] if len(dates) >= int(self.deadline_session_number) else None
        limit = self._date_limit() if self.mode == self.Mode.DATE else self.term.end_date
        if limit and due_date and due_date > limit:
            due_date = limit
        if not due_date:
            return None
        from datetime import datetime
        naive = datetime.combine(due_date, self.deadline_time)
        return timezone.make_aware(naive, timezone.get_current_timezone()) if timezone.is_naive(naive) else naive

    def resolved_deadline_end_at(self):
        if not self.enabled:
            return None
        # تنظیمات قدیمی پایان را برابر شروع در نظر می‌گیرند.
        end_date = self.deadline_end_date or self.deadline_date
        if self.mode == self.Mode.TERM_WEEK and (self.deadline_end_week or self.deadline_week) and self.term_id:
            from datetime import timedelta
            end_date = self.term.start_date + timedelta(days=(int(self.deadline_end_week or self.deadline_week) * 7) - 1)
        elif self.mode == self.Mode.TERM_SESSION and (self.deadline_end_session_number or self.deadline_session_number) and self.term_id:
            from class_management.attendance import attendance_session_dates_for_slot
            number = int(self.deadline_end_session_number or self.deadline_session_number)
            start_number = int(self.deadline_session_number or 1)
            end_term = self.term
            # جلسهٔ پایان کوچک‌تر یعنی بازه از تعطیلات میان‌ترم عبور کرده و پایان در ترم بعد است.
            if number < start_number:
                end_term = type(self.term).objects.filter(start_date__gt=self.term.start_date).order_by('start_date', 'id').first()
            slot = (end_term.class_slots.order_by('id').first() if end_term else None)
            dates = attendance_session_dates_for_slot(slot, session_count=max(15, number)) if slot else []
            end_date = dates[number - 1] if len(dates) >= number else None
            if end_term and end_term.end_date and end_date and end_date > end_term.end_date:
                end_date = end_term.end_date
        limit = self._date_limit() if self.mode == self.Mode.DATE else self.term.end_date
        if limit and end_date and end_date > limit and self.mode != self.Mode.TERM_SESSION:
            end_date = limit
        # ترم ۸: بعد از آن تعطیلات نوروز است؛ ددلاین حداکثر تا ۵ روز پس از پایان ترم
        if self.term.term_number == 8 and self.term.end_date:
            from datetime import timedelta
            last = self.term.end_date + timedelta(days=self.NOWRUZ_GRACE_DAYS)
            wraps = (self.mode == self.Mode.TERM_SESSION and self.deadline_end_session_number
                     and self.deadline_end_session_number < int(self.deadline_session_number or 1))
            reaches_end = self.mode == self.Mode.TERM_SESSION and int(self.deadline_end_session_number or 0) >= 15
            if wraps or reaches_end or (end_date and end_date > last):
                end_date = last
        if not end_date:
            return None
        from datetime import datetime
        naive = datetime.combine(end_date, self.deadline_end_time or self.deadline_time)
        return timezone.make_aware(naive, timezone.get_current_timezone()) if timezone.is_naive(naive) else naive


class FollowupAlertEvent(models.Model):
    """رویدادهای هشدار «فرد کلاً نیامده» / «فرد در کلاس دیگری پیدا شد» برای پخش صدا و زیرنویس در اپ و پنل وب."""
    KIND_CHOICES = [('never_came', 'کلاً نیامده'), ('found_elsewhere', 'در کلاس دیگر پیدا شد')]
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    name = models.CharField(max_length=200, blank=True, default='')
    text = models.TextField(blank=True, default='')
    unregistered = models.ForeignKey('UnregisteredStudent', on_delete=models.CASCADE, null=True, blank=True, related_name='alert_events')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']



class EmployeeFollowupRound(models.Model):
    """ثبت «تمام شدن» یک عنوان پیگیری کارمندان در یک ترم؛ با «شروع پیگیری جدید» بسته می‌شود."""
    term = models.ForeignKey('class_management.Term', on_delete=models.CASCADE, related_name='employee_followup_rounds')
    followup_type = models.CharField(max_length=30, choices=EmployeeFollowupDeadlineRule.FollowupType.choices)
    employee = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE, related_name='+', help_text='خالی = تمام شدن کلِ آن عنوان؛ پر = تمام شدن پیگیری همین کارمند')
    completed_at = models.DateTimeField(default=timezone.now)
    completed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+', help_text='کاربری که تمام شدن این دور را ثبت کرده است')
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    reset_by_admin = models.BooleanField(default=False, help_text='مدیر ارجاع‌ها را برداشته؛ تابلوی اتمام کار این دور دیگر نمایش داده نمی‌شود')

    class Meta:
        ordering = ['-completed_at']


class EmployeeFollowupPause(models.Model):
    """غیرفعال‌سازی موقت یک عنوان پیگیری در یک ترم؛ تا فعال‌سازی مجدد برای کارمندان هم غیرفعال است."""
    term = models.ForeignKey('class_management.Term', on_delete=models.CASCADE, related_name='employee_followup_pauses')
    followup_type = models.CharField(max_length=30, choices=EmployeeFollowupDeadlineRule.FollowupType.choices)
    paused_at = models.DateTimeField(default=timezone.now)
    paused_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['term', 'followup_type'], name='unique_employee_followup_pause')]


class FollowupTitle(models.Model):
    """عنوان دلخواهِ هر کارت پیگیری (خالی/نبودن ردیف = عنوان پیش‌فرض)."""
    followup_type = models.CharField(max_length=30, unique=True)
    title = models.CharField(max_length=120)
    updated_at = models.DateTimeField(auto_now=True)


class CallAudit(models.Model):
    """تماسِ انتخاب‌شده برای رضایت‌سنجی تصادفی و بازخورد فرد."""
    FEEDBACK = [('satisfied', 'راضی'), ('unsatisfied', 'ناراضی'), ('not_contacted', 'تماسی گرفته نشده')]
    employee = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='+')
    category = models.CharField(max_length=30)
    source_id = models.PositiveIntegerField()
    name = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    called_at = models.DateTimeField()
    feedback = models.CharField(max_length=15, blank=True, choices=FEEDBACK)
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class FollowupNoteRequirement(models.Model):
    followup_type = models.CharField(max_length=40, unique=True)
    required = models.BooleanField(default=False)
    required_admin = models.BooleanField(default=False)
    # استثنای هر کارمند: {"شناسه": true=الزامی | false=اختیاری}؛ نبودن = طبق تنظیم کلی
    user_overrides = models.JSONField(default=dict, blank=True)


class CallNote(models.Model):
    followup_type = models.CharField(max_length=40)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='+')
    note = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)



class WaitingListFollowupSetting(models.Model):
    """تنظیم سراسری پیگیری لیست انتظار: نمایش فقط افرادی که کلاس مناسب دارند."""
    only_matching = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')


class UnregisteredFollowupStatusFilter(models.Model):
    """تنظیم مشترک وضعیت‌های قابل‌نمایش در فهرست ثبت‌نام‌نشده‌های تخصیص‌یافته."""
    selected_statuses = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')


class FollowupNoAnswerLog(models.Model):
    """هر بار ثبت «پاسخگو نبود» (در همهٔ بخش‌ها)؛ برای «بار دوم» و پیشرفت تماس مجدد."""
    kind = models.CharField(max_length=30)
    row_id = models.PositiveIntegerField()
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['kind', 'row_id'], name='fu_noanswer_kind_row')]


class StudentLevelChange(models.Model):
    """تاریخچهٔ تغییر سطح دانش‌آموز (از هر جای برنامه)؛ آخرین سطح ثبت‌شده ملاک است."""
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name='level_changes')
    level = models.CharField(max_length=50)
    changed_at = models.DateTimeField(auto_now_add=True)


class EmployeeFollowupState(models.Model):
    """تغییر دستی وضعیت «اتمام» توسط مدیر؛ فقط نمایشِ وضعیت کارت را عوض می‌کند (نه ارجاع‌ها و نتایج)."""
    term = models.ForeignKey('class_management.Term', on_delete=models.CASCADE, related_name='+')
    followup_type = models.CharField(max_length=30)
    employee = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE, related_name='+', help_text='خالی = کارت کلی')
    finished = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')


class EmployeeFollowupEmployeePause(models.Model):
    """توقف موقت یک عنوان پیگیری فقط برای یک کارمند."""
    term = models.ForeignKey('class_management.Term', on_delete=models.CASCADE, related_name='+')
    followup_type = models.CharField(max_length=30)
    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name='+')
    paused_at = models.DateTimeField(default=timezone.now)


class EmployeeFollowupArchive(models.Model):
    """برگهٔ بایگانی یک کارِ تمام‌شده (کلی یا یک کارمند)؛ فقط لاگ است و ارجاعی را برنمی‌دارد."""
    term = models.ForeignKey('class_management.Term', on_delete=models.CASCADE, related_name='+')
    followup_type = models.CharField(max_length=30)
    employee = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE, related_name='+')
    total = models.PositiveIntegerField(default=0)
    completed = models.PositiveIntegerField(default=0)
    completed_at_text = models.CharField(max_length=40, blank=True, default='')
    archived_at = models.DateTimeField(default=timezone.now)
    archived_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        ordering = ['-archived_at']
