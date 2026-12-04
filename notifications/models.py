from django.db import models
from django.utils import timezone
from accounts.models import User


class Notification(models.Model):
    class NotifType(models.TextChoices):
        CLASS_APPROVED = 'class_approved', 'کلاس تایید شد'
        CLASS_ACCEPTED = 'class_accepted', 'کلاس پذیرفته شد'
        CLASS_REJECTED = 'class_rejected', 'کلاس رد شد'
        GENERAL = 'general', 'عمومی'
    sender = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='sent_notifications')
    recipients = models.ManyToManyField(User, related_name='notifications')
    title = models.CharField(max_length=100)
    body = models.TextField()
    notif_type = models.CharField(max_length=20, choices=NotifType.choices, default=NotifType.GENERAL)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    def __str__(self):
        return f"{self.title} ({self.notif_type})"


class ContactFeedback(models.Model):
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name='contact_feedbacks')
    subject = models.CharField(max_length=150, blank=True)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    admin_reply = models.TextField(blank=True)
    replied_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    replied_at = models.DateTimeField(null=True, blank=True)
    seen_by_admin = models.BooleanField(default=False, help_text='برای نمایش نشان جدید تا وقتی مدیر بازش نکرده')
    class Meta:
        ordering = ['-created_at']
    @property
    def created_at_jalali(self):
        import jdatetime
        return jdatetime.datetime.fromgregorian(datetime=timezone.localtime(self.created_at)).strftime('%Y/%m/%d - %H:%M')
    @property
    def replied_at_jalali(self):
        if not self.replied_at:
            return None
        import jdatetime
        return jdatetime.datetime.fromgregorian(datetime=timezone.localtime(self.replied_at)).strftime('%Y/%m/%d - %H:%M')
    def __str__(self):
        return f"{self.sender.get_full_name()} — {self.subject or self.message[:30]}"


class WebPushSubscription(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='web_push_subscriptions')
    endpoint = models.URLField(max_length=500, unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=200)
    user_agent = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    def __str__(self):
        return f"اشتراک push {self.user} — {self.endpoint[:40]}..."


import datetime as _dt
# دستور «تکرار روزانه» = تاریخ پایانِ نمادین (بدون ستون جدید در دیتابیس)؛ تا وقتی خودمان خاموش کنیم هر روز فعال است.
REPEAT_FOREVER_DATE = _dt.date(2999, 12, 31)


class DailyTask(models.Model):
    """دستور روزانه یا بازه‌ای برای یک یا همهٔ کارکنان اداری."""
    class AudienceMode(models.TextChoices):
        NORMAL = 'normal', 'عادی'
        CONFIDENTIAL = 'confidential', 'محرمانه'
    title = models.CharField(max_length=180)
    body = models.TextField()
    link_label = models.CharField(max_length=80, blank=True, default='اینجا')
    link_url = models.CharField(max_length=300, blank=True, default='')
    start_date = models.DateField(default=timezone.localdate)
    start_time = models.TimeField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    assigned_to = models.ManyToManyField(User, blank=True, related_name='daily_tasks', help_text='خالی = مشترک برای همه کارکنان')
    audience_mode = models.CharField(max_length=20, choices=AudienceMode.choices, default=AudienceMode.NORMAL)
    is_information = models.BooleanField(default=False, help_text='دستور اطلاع‌رسانی است و تیک انجام ندارد')
    show_body_with_title = models.BooleanField(default=False, help_text='متن پیام در کنار عنوان تسک نمایش داده شود')
    archived_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    source_key = models.CharField(max_length=80, blank=True, default='', db_index=True, help_text='کلید دستورهای خودکارِ پیگیری کارمندان؛ برای دستور دستی خالی است')
    is_starred = models.BooleanField(default=False, help_text='ستارهٔ همیشگیِ دستور خودکار برای همه')
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_daily_tasks')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        ordering = ['start_date', 'created_at', 'id']
        constraints = [
            models.UniqueConstraint(fields=['source_key'], condition=models.Q(source_key__startswith='recurrence:'), name='unique_recurring_daily_task_source_key'),
        ]
    def __str__(self):
        return self.title


    @property
    def deadline_at(self):
        """زمان پایان مهلت (aware) یا None. دستور «هر روز تکرار» ددلاین ندارد؛ اگر فقط تاریخ پایان باشد، پایان همان روز."""
        if not self.end_date or self.end_date == REPEAT_FOREVER_DATE:
            return None
        import datetime as _dt
        return timezone.make_aware(_dt.datetime.combine(self.end_date, self.end_time or _dt.time(23, 59, 59)))
    @property
    def created_at_jalali(self):
        import jdatetime
        return jdatetime.datetime.fromgregorian(datetime=timezone.localtime(self.created_at)).strftime('%Y/%m/%d - %H:%M')


class RecurringDailyTask(models.Model):
    """A task template repeated at session-number intervals over a same-year slot chain."""
    task = models.OneToOneField(DailyTask, on_delete=models.CASCADE, related_name='recurrence')
    reference_slot = models.ForeignKey(
        'class_management.ClassSlot', on_delete=models.CASCADE, related_name='daily_task_recurrences'
    )
    cadence_sessions = models.PositiveSmallIntegerField(help_text='Repeat every N attendance sessions')
    first_session_number = models.PositiveSmallIntegerField(default=1)
    session_count = models.PositiveSmallIntegerField(default=15)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(cadence_sessions__gte=1), name='recurring_task_cadence_positive'),
            models.CheckConstraint(condition=models.Q(first_session_number__gte=1), name='recurring_task_first_session_positive'),
            models.CheckConstraint(condition=models.Q(session_count__gte=1), name='recurring_task_session_count_positive'),
        ]

    def __str__(self):
        return f'{self.task} — every {self.cadence_sessions} sessions'


class DailyTaskCompletion(models.Model):
    task = models.ForeignKey(DailyTask, on_delete=models.CASCADE, related_name='completions')
    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name='daily_task_completions')
    completed_on = models.DateField(default=timezone.localdate)
    note = models.TextField(blank=True, default='')
    completed_at = models.DateTimeField(auto_now_add=True)
    delay_minutes = models.PositiveIntegerField(default=0, help_text='مدت تأخیر نسبت به ددلاین (دقیقه)؛ ۰ = به‌موقع یا بدون ددلاین')
    class Meta:
        constraints = [models.UniqueConstraint(fields=['task', 'employee', 'completed_on'], name='unique_daily_task_employee_day_completion')]
        ordering = ['-completed_at']
    @property
    def completed_at_jalali(self):
        import jdatetime
        return jdatetime.datetime.fromgregorian(datetime=timezone.localtime(self.completed_at)).strftime('%Y/%m/%d - %H:%M')


class DailyTaskReply(models.Model):
    """پاسخ/توضیح روی یک دستور کاری (به‌صورت ریپلای؛ parent = پاسخی که به آن جواب داده شده)."""
    task = models.ForeignKey(DailyTask, on_delete=models.CASCADE, related_name='replies')
    author = models.ForeignKey(User, on_delete=models.CASCADE, related_name='daily_task_replies')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='children')
    body = models.TextField()
    attachment = models.FileField(upload_to='daily-task-replies/%Y/%m/', null=True, blank=True)
    scheduled_at = models.DateTimeField(null=True, blank=True)
    created_on = models.DateField(default=timezone.localdate)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        ordering = ['created_at', 'id']
    @property
    def created_at_jalali(self):
        import jdatetime
        return jdatetime.datetime.fromgregorian(datetime=timezone.localtime(self.created_at)).strftime('%Y/%m/%d - %H:%M')
