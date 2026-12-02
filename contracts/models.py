from django.conf import settings as django_settings
from django.db import models


class StaffContract(models.Model):
    """قرارداد کارمند (اداری) یا استاد (مدرس) — متن بندها و مشخصات هر قرارداد همراه خودش ذخیره می‌شود
    تا تغییر بعدیِ «بندهای پیش‌فرض» روی قراردادهای قبلاً صادرشده اثر نگذارد.
    """

    class Kind(models.TextChoices):
        EMPLOYEE = "employee", "کارمند (اداری)"
        TEACHER = "teacher", "استاد (مدرس)"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    number = models.CharField(max_length=40)
    contract_date_jalali = models.CharField(max_length=10, blank=True, default="")
    start_date_jalali = models.CharField(max_length=10, blank=True, default="")
    end_date_jalali = models.CharField(max_length=10, blank=True, default="")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True, db_index=True)
    alert_days = models.PositiveSmallIntegerField(
        default=30,
        help_text="چند روز مانده به پایان قرارداد هشدار داده شود",
    )
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    person_name = models.CharField(max_length=200, blank=True, default="")
    national_code = models.CharField(max_length=20, blank=True, default="")
    data = models.JSONField(
        default=dict,
        blank=True,
        help_text="همهٔ مشخصات فرم و بندهای همین قرارداد",
    )
    signed = models.BooleanField(
        default=False,
        help_text="نسخهٔ امضاشده دریافت شده است",
    )
    signed_at = models.DateTimeField(null=True, blank=True)
    image = models.ImageField(
        upload_to="staff_contracts/images/%Y/%m/",
        null=True,
        blank=True,
    )
    pdf = models.FileField(
        upload_to="staff_contracts/pdf/%Y/%m/",
        null=True,
        blank=True,
    )
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "number"],
                name="uniq_staff_contract_kind_number",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.number} — {self.person_name}"

    def delete(self, *args, **kwargs):
        for field in (self.image, self.pdf):
            if field:
                field.delete(save=False)
        for doc in list(self.documents.all()):
            if doc.file:
                doc.file.delete(save=False)
        return super().delete(*args, **kwargs)


class StaffContractDocument(models.Model):
    """عکس/PDF مدارک پروندهٔ فیزیکی (شناسنامه، کارت ملی، مدرک تحصیلی و…) با عنوان قابل‌ویرایش."""

    contract = models.ForeignKey(
        StaffContract,
        on_delete=models.CASCADE,
        related_name="documents",
    )
    title = models.CharField(max_length=200)
    file = models.FileField(upload_to="staff_contracts/docs/%Y/%m/")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def delete(self, *args, **kwargs):
        if self.file:
            self.file.delete(save=False)
        return super().delete(*args, **kwargs)


class StaffDocumentCheck(models.Model):
    """تیک تحویل هر مدرک برای هر فرد — مستقل از قرارداد، تا با نبودن/تمدید قرارداد از بین نرود."""

    kind = models.CharField(max_length=10, choices=StaffContract.Kind.choices)
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="+",
    )
    title = models.CharField(max_length=500)
    checked = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["kind", "user", "title"], name="uniq_staff_doc_check"),
        ]


class ContractTemplate(models.Model):
    """بندهای پیش‌فرض و مقادیر پیش‌فرض قابل‌ویرایش (برای هر نوع قرارداد یک رکورد).
    خالی بودن یعنی از متن پیش‌فرض داخل برنامه استفاده شود.
    """

    kind = models.CharField(max_length=10, choices=StaffContract.Kind.choices, unique=True)
    clauses = models.JSONField(null=True, blank=True)
    settings = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    def __str__(self):
        return f"پیش‌فرض قرارداد {self.get_kind_display()}"
