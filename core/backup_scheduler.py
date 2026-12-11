"""زمان‌بند داخلی بکاپ خودکار.

مستقل از باز بودن صفحهٔ پنل و مستقل از Task Scheduler ویندوز کار می‌کند:
- هر ۳۰ ثانیه بررسی می‌کند نوبت بکاپ رسیده یا نه؛
- اگر نوبتی از دست رفته باشد (سیستم/سرور خاموش بوده، قطعی برق، فلش وصل نبوده و ...)،
  بلافاصله بعد از اولین اجرای سرور، بکاپ جبرانی گرفته می‌شود.
Task Scheduler ویندوز همچنان فعال است و هر دو از یک فایل «آخرین بکاپ موفق» استفاده می‌کنند.
"""
import logging
import os
import threading
import time
from datetime import datetime, timedelta

log = logging.getLogger(__name__)

POLL_SECONDS = 30        # فاصلهٔ بررسی
STARTUP_DELAY = 45       # صبر پس از بالا آمدن سرور (آماده‌شدن درایوها/دیتابیس)
GRACE_SECONDS = 120      # در نوبت عادی، ابتدا فرصت می‌دهیم Task Scheduler اجرا کند
RETRY_SECONDS = 600      # فاصلهٔ تلاش دوباره پس از خطا (مثلاً فلش وصل نیست)
BUSY_SECONDS = 60        # اگر عملیات دیگری در حال اجراست

_started = False
_start_lock = threading.Lock()


def _hhmm(base, value):
    hour, minute = str(value).split(":")
    return base.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)


def latest_slot(config, now):
    """آخرین نوبت برنامه‌ریزی‌شده که زمانش گذشته است (هم‌منطق با run-scheduled-backup.ps1)."""
    base = _hhmm(now, config.get("time", "02:00"))
    if config.get("frequency") == "weekly":
        sunday_based = (now.weekday() + 1) % 7  # در تنظیمات: ۰ = یک‌شنبه
        slot = base - timedelta(days=(sunday_based - int(config.get("weekday", 0))) % 7)
        return slot - timedelta(days=7) if slot > now else slot
    candidates = [base]
    if config.get("multiple_times_enabled"):
        candidates += [_hhmm(now, item) for item in (config.get("extra_times") or []) if item]
    past = [item - timedelta(days=1) if item > now else item for item in candidates]
    return max(past)


def decide(config, now, last_success, baseline):
    """None اگر کاری لازم نیست؛ وگرنه (slot, is_catch_up)."""
    if not config.get("schedule_enabled") or not config.get("destination"):
        return None
    slot = latest_slot(config, now)
    if slot <= baseline:
        return None
    if last_success and slot <= last_success <= now:
        return None
    age = (now - slot).total_seconds()
    if age < GRACE_SECONDS:
        return None
    return slot, age > 600


def _tick(state):
    from core import backup_views as bv

    now = datetime.now()
    if now < state["next_try"]:
        return
    config = bv._load_config()
    decision = decide(config, now, bv._read_last_success(), bv._schedule_baseline(config))
    if not decision:
        return
    slot, catch_up = decision
    if bv._active_backup_status().get("active"):
        state["next_try"] = now + timedelta(seconds=BUSY_SECONDS)
        return
    mode = config.get("schedule_mode") or config.get("mode") or "quick"
    mode = mode if mode in ("quick", "full") else "quick"
    note = ""
    if catch_up:
        note = f"اجرای جبرانی نوبت {slot.strftime('%Y-%m-%d %H:%M')}؛ علت: نوبت در ساعت مقرر انجام نشده بود (احتمالاً خاموشی سیستم/سرور، قطعی برق یا در دسترس نبودن مقصد)."
    try:
        destination = bv._validate_destination(config.get("destination"))
        bv._start_job(mode, destination, source="automatic", note=note)
        state["next_try"] = now + timedelta(seconds=RETRY_SECONDS)
    except RuntimeError:
        state["next_try"] = now + timedelta(seconds=BUSY_SECONDS)
    except (ValueError, OSError) as exc:
        state["next_try"] = now + timedelta(seconds=RETRY_SECONDS)
        if state.get("failed_slot") != slot:  # برای هر نوبت فقط یک بار در تاریخچه ثبت شود
            state["failed_slot"] = slot
            bv._record_history("", {"state": "failed", "mode": mode, "source": "automatic", "message": "بکاپ خودکار شروع نشد." + (f" {note}" if note else ""), "error": str(exc)}, source="automatic", destination=str(config.get("destination") or ""))


def _loop():
    time.sleep(STARTUP_DELAY)
    state = {"next_try": datetime.min, "failed_slot": None}
    while True:
        try:
            _tick(state)
        except Exception:
            log.exception("خطا در زمان‌بند داخلی بکاپ")
        time.sleep(POLL_SECONDS)


def start():
    """از wsgi.py/asgi.py صدا زده می‌شود؛ تکراری‌بودن فراخوانی بی‌اثر است."""
    global _started
    if os.name != "nt" or os.environ.get("LANGUAGE_SCHOOL_DISABLE_BACKUP_SCHEDULER"):
        return
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="backup-scheduler", daemon=True).start()
