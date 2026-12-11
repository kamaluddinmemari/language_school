"""Admin-only Windows backup settings and progress endpoints."""
import json
import hashlib
import importlib.util
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from django.conf import settings
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

TASK_NAME = "Language School - Automatic Backup"
_LOCK = threading.Lock()
_LOCK_HISTORY = threading.Lock()


def _backup_crypto():
    _, script, *_ = _tool_paths()
    module_path = script.with_name("backup_crypto.py")
    spec = importlib.util.spec_from_file_location("language_school_backup_crypto", module_path)
    if not spec or not spec.loader:
        raise RuntimeError(f"ماژول رمزگذاری پیدا نشد: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _project_root():
    base = Path(settings.BASE_DIR).resolve()
    return base.parent if base.name.lower() == "language-school" else base


def _tool_paths():
    root = _project_root()
    base = Path(settings.BASE_DIR).resolve()
    candidates = [base / "windows-backup", root / "language-school" / "windows-backup", root / "windows-backup"]
    tool_dir = next((candidate for candidate in candidates if candidate.is_dir()), candidates[0])
    return root, tool_dir / "backup.py", tool_dir / "apply-schedule.ps1", tool_dir / "run-scheduled-backup.ps1"


def _admin(request):
    return bool(request.user.is_authenticated and getattr(request.user, "role", "") == "admin")


def _config_path():
    _, script, *_ = _tool_paths()
    return script.parent / "backup-config.json"


def _default_config():
    root, *_ = _tool_paths()
    return {"destination": "", "mode": "quick", "schedule_mode": "quick", "schedule_enabled": False, "frequency": "daily", "time": "02:00", "multiple_times_enabled": False, "extra_times": [], "weekday": 0, "schedule_since": "", "encryption_enabled": False, "encryption_secret_protected": "", "project_root": str(root), "python_executable": sys.executable}


def _public_config(config):
    value = {**config}
    value["has_encryption_password"] = bool(value.pop("encryption_secret_protected", ""))
    value.pop("python_executable", None)
    return value


def _load_config():
    path = _config_path()
    if not path.is_file():
        return _default_config()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        config = {**_default_config(), **raw}
        config["schedule_mode"] = raw.get("schedule_mode", config.get("mode", "quick"))
        config["project_root"] = str(_project_root())
        config["python_executable"] = sys.executable
        return config
    except Exception:
        return _default_config()


def _write_config(config):
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _schedule_baseline(config):
    """نوبت‌های قبل از این لحظه «ازدست‌رفته» حساب نمی‌شوند (مثلاً لحظهٔ فعال‌سازی/تغییر زمان‌بندی)."""
    try:
        value = datetime.fromisoformat(str(config.get("schedule_since") or ""))
        return value.astimezone().replace(tzinfo=None) if value.tzinfo else value
    except ValueError:
        pass
    try:
        return datetime.fromtimestamp(_config_path().stat().st_mtime)
    except OSError:
        return datetime.now()


def _last_success_paths():
    paths = [_job_dir() / "scheduled-last-success.txt"]
    local = os.environ.get("LOCALAPPDATA")
    if local:  # فایلی که اسکریپت PowerShell قدیمی/فعلی می‌نویسد
        paths.append(Path(local) / "LanguageSchoolBackup" / "last-success.txt")
    return paths


def _read_last_success():
    """زمان شروع آخرین بکاپ خودکار موفق (ساعت محلی)؛ در نبود هیچ سابقه‌ای None."""
    found = []
    for path in _last_success_paths():
        try:
            found.append(datetime.strptime(path.read_text(encoding="utf-8-sig").strip(), "%Y-%m-%dT%H:%M:%S"))
        except (OSError, ValueError):
            pass
    return max(found) if found else None


def _write_last_success(moment):
    path = _job_dir() / "scheduled-last-success.txt"
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(moment.strftime("%Y-%m-%dT%H:%M:%S"), encoding="ascii")
    os.replace(tmp, path)


def _validate_destination(value, create=True):
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("مسیر مقصد بکاپ را وارد کنید؛ نمونه: D:\\SchoolBackups")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise ValueError("مسیر باید کامل و مطلق باشد؛ نمونه: D:\\SchoolBackups یا F:\\Backup")
    if os.name != "nt":
        raise ValueError("تنظیم مسیر درایو/فلش فقط روی ویندوزی که Django روی آن اجرا می‌شود امکان‌پذیر است.")
    if create:
        candidate.mkdir(parents=True, exist_ok=True)
    if not candidate.is_dir():
        raise ValueError("پوشهٔ مقصد در دسترس نیست؛ اتصال فلش و حرف درایو را بررسی کنید.")
    probe = candidate / f".backup-write-test-{uuid.uuid4().hex}"
    try:
        probe.write_text("ok", encoding="ascii")
        probe.unlink()
    except Exception as exc:
        raise ValueError(f"در مسیر مقصد اجازهٔ نوشتن ندارید: {candidate}") from exc
    return str(candidate.resolve())


def _job_dir():
    # Keep live job state outside the project tree: a full restore atomically replaces that tree.
    path = _project_root().parent / ".system_backup_jobs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _cleanup_restore_previews(max_age_seconds=30 * 60):
    jobs = _job_dir()
    cutoff = time.time() - max_age_seconds
    active_archive_names = set()
    for job_path in jobs.glob("*.json"):
        if job_path.name.startswith("restore-preview-"):
            continue
        try:
            job = json.loads(job_path.read_text(encoding="utf-8"))
            if job.get("action") in ("preview", "restore") and job.get("state") in ("queued", "running"):
                archive_name = str(job.get("archive_name", ""))
                if archive_name and Path(archive_name).name == archive_name:
                    active_archive_names.add(archive_name)
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    for metadata_path in jobs.glob("restore-preview-*.json"):
        try:
            if metadata_path.stat().st_mtime >= cutoff:
                continue
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            preview_job = _read_job(metadata.get("job_id", ""))
            if preview_job and preview_job.get("state") in ("queued", "running"):
                continue
            archive_name = str(metadata.get("archive_name", ""))
            if archive_name.startswith("restore-preview-") and Path(archive_name).name == archive_name:
                (jobs / archive_name).unlink(missing_ok=True)
            metadata_path.unlink(missing_ok=True)
        except (OSError, ValueError, json.JSONDecodeError):
            try:
                if metadata_path.stat().st_mtime < cutoff:
                    metadata_path.unlink(missing_ok=True)
            except OSError:
                pass
    for archive_path in jobs.glob("restore-preview-*"):
        try:
            if archive_path.name not in active_archive_names and archive_path.is_file() and archive_path.suffix.lower() in (".zip", ".enc") and archive_path.stat().st_mtime < cutoff:
                archive_path.unlink(missing_ok=True)
        except OSError:
            pass


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_job(job_id):
    try:
        uuid.UUID(str(job_id))
    except ValueError:
        return None
    path = _job_dir() / f"{job_id}.json"
    for attempt in range(6):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (PermissionError, json.JSONDecodeError):
            if attempt == 5:
                return None
            time.sleep(0.04)
    return None


def _write_job(job_id, value):
    path = _job_dir() / f"{job_id}.json"
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    payload = json.dumps(value, ensure_ascii=False)
    tmp.write_text(payload, encoding="utf-8")
    try:
        for attempt in range(8):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


_RUNNING_JOBS = set()  # عملیاتی که thread آن در همین پردازهٔ Django زنده است
_ACTIVE_STATES = ("queued", "running")


def _timestamp(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _pid_alive(pid, seen_at=None):
    """بررسی امن زنده‌بودن پردازه. seen_at آخرین زمانی است که مطمئنیم پردازهٔ اصلی وجود داشته؛
    اگر پردازهٔ فعلی بعد از آن ساخته شده باشد، فقط شمارهٔ PID دوباره استفاده شده است."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except OSError:
            return False
    # در ویندوز os.kill(pid, 0) بررسی وجود پردازه نیست (سیگنال Ctrl+C می‌فرستد).
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 5 and seen_at is None  # Access denied
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return False
        times = [wintypes.FILETIME() for _ in range(4)]
        if seen_at is not None and kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            created = ((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime) / 1e7 - 11644473600
            if created > seen_at + 5:
                return False
        return True
    finally:
        kernel32.CloseHandle(handle)


def _child_alive(job):
    updated = _timestamp(job.get("updated_at"))
    return bool(job.get("pid")) and updated is not None and _pid_alive(job.get("pid"), updated)


def _job_alive(job_id, job):
    if job_id in _RUNNING_JOBS or _child_alive(job):
        return True
    created = _timestamp(job.get("created_at"))
    owner = job.get("server_pid")
    if not owner:
        try:
            locked_id, locked_pid = (_job_dir() / "active.lock").read_text(encoding="ascii").strip().split("|", 1)
            owner = locked_pid if locked_id == job_id else None
        except (OSError, ValueError):
            owner = None
    if owner and str(owner) != str(os.getpid()) and _pid_alive(owner, created):
        return True
    # وضعیت‌های نسخهٔ قبلی PID موتور را ندارند؛ تا وقتی تازه به‌روز می‌شوند زنده فرض می‌شوند.
    updated = _timestamp(job.get("updated_at"))
    return not job.get("pid") and updated is not None and time.time() - updated < 60


def _release_lock(job_id):
    lock_path = _job_dir() / "active.lock"
    try:
        if lock_path.read_text(encoding="ascii").strip().startswith(job_id + "|"):
            lock_path.unlink()
    except (OSError, ValueError):
        pass


def _remove_partials(job):
    for value in job.get("partial_paths") or []:
        path = Path(str(value))
        if path.name.endswith(".partial"):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def _finish_dead_job(job_id, job, cancelled):
    """بستن قطعی عملیاتی که دیگر هیچ پردازه‌ای آن را اجرا نمی‌کند."""
    if cancelled:
        message = "عملیات لغو شد."
    else:
        message = "عملیات قبلی به‌دلیل بسته‌شدن برنامه یا سیستم نیمه‌کاره ماند و متوقف شد."
    final = {**job, "state": "cancelled" if cancelled else "failed", "message": message, "completed_at": datetime.now().astimezone().isoformat()}
    if not cancelled:
        final["error_detail"] = message
        if job.get("action") == "restore":
            final["error_detail"] += " بازیابی ناتمام بوده است؛ پیش از ادامهٔ کار، سلامت داده‌ها را بررسی کنید."
    _write_job(job_id, final)
    if job.get("action", "backup") == "backup":
        _record_history(job_id, final)
    _remove_partials(job)
    try:
        (_job_dir() / f"{job_id}.json.cancel").unlink(missing_ok=True)
    except OSError:
        pass
    _release_lock(job_id)
    return final


def _refresh_job(job_id):
    job = _read_job(job_id)
    if not job or job.get("state") not in _ACTIVE_STATES or _job_alive(job_id, job):
        return job
    job = _read_job(job_id)  # ممکن است همین لحظه به‌طور عادی تمام شده باشد
    if not job or job.get("state") not in _ACTIVE_STATES:
        return job
    cancelled = bool(job.get("cancel_requested")) or (_job_dir() / f"{job_id}.json.cancel").exists()
    return _finish_dead_job(job_id, job, cancelled)


def _history_path():
    return _job_dir() / "backup-history.jsonl"


def _record_history(job_id, job, source="manual", destination=""):
    """ثبت نتیجهٔ نهایی هر بکاپ؛ خطای ثبت تاریخچه نباید خود عملیات را خراب کند."""
    try:
        log = _log_tail(_job_dir() / f"{job_id}.log", 200000) if job_id else ""
        lines = log.splitlines()
        progress = [line for line in lines if line.startswith("[[PROGRESS]]")]
        output_lines = [line for line in lines if not line.startswith("[[PROGRESS]]")]
        now = datetime.now().astimezone()
        started = _timestamp(job.get("created_at"))
        state = job.get("state", "failed")
        entry = {
            "time": now.isoformat(timespec="seconds"),
            "started_at": job.get("created_at"),
            "duration_seconds": max(0, round(now.timestamp() - started)) if started else None,
            "source": job.get("source") or source,
            "state": state,
            "mode": job.get("mode"),
            "destination": job.get("destination") or destination,
            "output": job.get("output"),
            "output_size": job.get("output_size"),
            "message": " ".join(part for part in (job.get("message"), job.get("note")) if part),
            "error": "" if state == "completed" else str(job.get("error") or job.get("error_detail") or ""),
            "details": "" if state == "completed" else "\n".join(progress[-15:] + output_lines[-300:])[-20000:],
            "return_code": job.get("return_code"),
            "job_id": job_id,
            "computer": os.environ.get("COMPUTERNAME", ""),
            "windows_user": os.environ.get("USERNAME", ""),
        }
        with _LOCK_HISTORY:
            with _history_path().open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        logging.getLogger(__name__).exception("ثبت تاریخچهٔ بکاپ ناموفق بود")


def _read_history(limit=300):
    try:
        lines = _history_path().read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except FileNotFoundError:
        return []
    entries = []
    for line in reversed(lines):
        try:
            value = json.loads(line.lstrip("\ufeff"))
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            entries.append(value)
        if len(entries) >= limit:
            break
    return entries


def _active_backup_status():
    jobs = _job_dir()
    try:
        job_id = (jobs / "active.lock").read_text(encoding="ascii").strip().split("|", 1)[0]
    except (OSError, ValueError):
        job_id = ""
    if job_id:
        try:
            job = _refresh_job(job_id)
            if job and job.get("state") in _ACTIVE_STATES:
                return {"active": True, "id": job_id, "action": job.get("action", "backup"), "percent": job.get("percent", 0), "message": job.get("message", "در حال انجام عملیات"), "cancel_requested": bool(job.get("cancel_requested"))}
        except OSError:
            pass
    automatic_path = jobs / "automatic.json"
    try:
        job = json.loads(automatic_path.read_text(encoding="utf-8"))
        if job.get("state") in ("queued", "running"):
            updated = _timestamp(job.get("updated_at"))
            alive = _child_alive(job) if job.get("pid") else (updated is not None and time.time() - updated < 600)
            if alive:
                return {"active": True, "id": "automatic", "action": "backup", "percent": job.get("percent", 0), "message": job.get("message", "در حال پشتیبان‌گیری خودکار")}
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return {"active": False}


def _log_tail(path, limit=6000):
    try:
        with path.open("rb") as log:
            log.seek(0, os.SEEK_END)
            size = log.tell()
            log.seek(max(0, size - limit), os.SEEK_SET)
            return log.read(limit).decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


def _start_job(mode, destination, action="backup", archive_path=None, password=None, cleanup_archive=False, preview_id=None, expected_archive_sha256=None, source="manual", note=""):
    if os.name != "nt":
        raise ValueError("اجرای بکاپ به مسیر محلی ویندوز فقط روی Windows فعال است.")
    root, script, *_ = _tool_paths()
    if not script.is_file():
        raise ValueError(f"فایل موتور بکاپ پیدا نشد: {script}")
    jobs = _job_dir()
    lock_path = jobs / "active.lock"
    with _LOCK:
        if lock_path.exists():
            try:
                active_id = lock_path.read_text(encoding="ascii").strip().split("|", 1)[0]
                active = _refresh_job(active_id)
            except (OSError, ValueError):
                active = None
            if active and active.get("state") in _ACTIVE_STATES:
                raise RuntimeError("یک عملیات بکاپ/بازیابی دیگر در حال اجراست؛ ابتدا صبر کنید.")
            lock_path.unlink(missing_ok=True)
        job_id = str(uuid.uuid4())
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="ascii") as lock_file:
                lock_file.write(f"{job_id}|{os.getpid()}")
        except FileExistsError as exc:
            raise RuntimeError("یک عملیات بکاپ/بازیابی دیگر در حال شروع است؛ کمی بعد دوباره تلاش کنید.") from exc
        progress_path = jobs / f"{job_id}.json"
        state = {"id": job_id, "state": "queued", "percent": 0, "message": "در صف اجرا", "mode": mode, "created_at": datetime.now().isoformat(), "action": action, "server_pid": os.getpid(), "destination": destination}
        if source != "manual":
            state["source"] = source
        if note:
            state["note"] = note
        if preview_id:
            state["preview_id"] = preview_id
        if archive_path:
            state["archive_name"] = Path(archive_path).name
        _RUNNING_JOBS.add(job_id)
        _write_job(job_id, state)

    def worker():
        log_path = jobs / f"{job_id}.log"
        cancel_path = jobs / f"{job_id}.json.cancel"
        try:
            _write_job(job_id, {**state, "state": "running", "percent": 1, "message": "در حال آماده‌سازی"})
            environment = os.environ.copy()
            if password:
                environment["LANGUAGE_SCHOOL_RESTORE_PASSWORD"] = password
            if action == "backup":
                command = [sys.executable, str(script), "backup", "--project-root", str(root), "--destination", destination, "--mode", mode, "--config-path", str(_config_path()), "--progress-file", str(progress_path)]
            elif action == "preview":
                if expected_archive_sha256 and _sha256_file(archive_path) != expected_archive_sha256:
                    raise RuntimeError("فایل موقت پیش از شروع اعتبارسنجی تغییر کرده است؛ دوباره بارگذاری کنید.")
                preview_output = progress_path.with_suffix(".preview.json")
                command = [sys.executable, str(script), "inspect", "--project-root", str(root), "--archive", str(archive_path), "--output-json", str(preview_output), "--progress-file", str(progress_path)]
            else:
                command = [sys.executable, str(script), "restore", "--project-root", str(root), "--archive", str(archive_path), "--yes", "--progress-file", str(progress_path)]
            with log_path.open("ab") as log:
                process = subprocess.Popen(command, cwd=str(root), stdout=log, stderr=subprocess.STDOUT, env=environment)
                started = time.monotonic()
                cancel_seen = None
                while process.poll() is None:
                    if time.monotonic() - started > 60 * 60 * 6:
                        process.terminate()
                        try: process.wait(timeout=10)
                        except subprocess.TimeoutExpired: process.kill()
                        raise TimeoutError("حداکثر زمان اجرای عملیات (۶ ساعت) تمام شد.")
                    current = _read_job(job_id) or {}
                    if current.get("state") == "cancelled":
                        process.wait(timeout=30)
                        break
                    if cancel_path.exists() and action == "restore" and int(current.get("percent", 0) or 0) >= 70:
                        cancel_path.unlink(missing_ok=True)
                        current["cancel_unavailable"] = True
                        current["message"] = "جایگزینی فایل‌ها آغاز شده؛ برای جلوگیری از ناقص‌ماندن داده‌ها، توقف در این مرحله ایمن نیست."
                        _write_job(job_id, current)
                    # اگر موتور خودش ظرف چند ثانیه متوقف نشد (اسکن طولانی، فلش کند و ...)، اجباری بسته می‌شود.
                    if action in ("backup", "preview") and cancel_path.exists():
                        cancel_seen = cancel_seen or time.monotonic()
                        if time.monotonic() - cancel_seen > 8:
                            process.kill()
                            process.wait(timeout=30)
                            latest = _read_job(job_id) or current
                            if latest.get("state") != "completed":
                                _write_job(job_id, {**latest, "state": "cancelled", "message": "عملیات لغو شد."})
                                _remove_partials(latest)
                            break
                    time.sleep(.35)
                class Result:
                    returncode = process.returncode
                result = Result()
            if action == "preview" and result.returncode == 0 and expected_archive_sha256 and _sha256_file(archive_path) != expected_archive_sha256:
                raise RuntimeError("فایل در زمان اعتبارسنجی تغییر کرده است؛ پیش‌نمایش رد شد و باید دوباره بارگذاری شود.")
            final = {**state, **(_read_job(job_id) or {})}
            if result.returncode != 0 and final.get("state") == "cancelled":
                _write_job(job_id, {**final, "state": "cancelled", "percent": int(final.get("percent", 0) or 0), "completed_at": datetime.now().astimezone().isoformat(), "return_code": result.returncode, "log_path": str(log_path)})
            elif result.returncode != 0:
                detail = str(final.get("error") or _log_tail(log_path) or f"فرایند بکاپ با کد {result.returncode} پایان یافت.")
                _write_job(job_id, {**final, "state": "failed", "percent": 100, "message": f"عملیات با خطا متوقف شد (کد {result.returncode}).", "error_detail": detail[-6000:], "return_code": result.returncode, "completed_at": datetime.now().astimezone().isoformat(), "log_path": str(log_path)})
            else:
                extra = {}
                if action == "preview":
                    preview_data = json.loads(preview_output.read_text(encoding="utf-8"))
                    extra["preview"] = preview_data
                    extra["message"] = "فایل سالم است؛ جزئیات تغییرات آمادهٔ بررسی است و هنوز چیزی جایگزین نشده است."
                _write_job(job_id, {**final, **extra, "state": "completed", "percent": 100, "message": extra.get("message", "عملیات با موفقیت کامل شد."), "return_code": 0, "completed_at": datetime.now().astimezone().isoformat(), "log_path": str(log_path)})
        except Exception as exc:
            current = {**state, **(_read_job(job_id) or {})}
            detail = str(exc) or _log_tail(log_path)
            _write_job(job_id, {**current, "state": "failed", "percent": 100, "message": "عملیات با خطا متوقف شد.", "error_detail": detail[-6000:], "completed_at": datetime.now().astimezone().isoformat(), "log_path": str(log_path)})
        finally:
            try:
                cancel_path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                if lock_path.exists() and lock_path.read_text(encoding="ascii").strip().startswith(job_id + "|"):
                    lock_path.unlink()
            except Exception:
                pass
            if action == "backup":
                final_job = _read_job(job_id) or {**state, "state": "failed"}
                _record_history(job_id, final_job)
                if source == "automatic" and final_job.get("state") == "completed":
                    try:
                        _write_last_success(datetime.fromisoformat(state["created_at"]))
                    except Exception:
                        logging.getLogger(__name__).exception("ثبت زمان آخرین بکاپ خودکار موفق ناموفق بود")
            _RUNNING_JOBS.discard(job_id)
            current_job = _read_job(job_id) or {}
            if archive_path and (cleanup_archive or (action == "preview" and current_job.get("state") in ("failed", "cancelled"))):
                try:
                    Path(archive_path).unlink(missing_ok=True)
                except OSError:
                    pass

    threading.Thread(target=worker, name=f"system-backup-{job_id[:8]}", daemon=True).start()
    return job_id


class SystemBackupConfigView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _admin(request):
            return Response({"error": "فقط مدیر کل می‌تواند تنظیمات بکاپ را ببیند."}, status=status.HTTP_403_FORBIDDEN)
        return Response(_public_config(_load_config()))

    def put(self, request):
        if not _admin(request):
            return Response({"error": "فقط مدیر کل می‌تواند تنظیمات بکاپ را تغییر دهد."}, status=status.HTTP_403_FORBIDDEN)
        old = _load_config()
        try:
            config = {**old}
            enabled = request.data.get("schedule_enabled", False)
            if not isinstance(enabled, bool):
                raise ValueError("فعال‌بودن زمان‌بندی باید true یا false باشد.")
            raw_destination = str(request.data.get("destination", old.get("destination", "")) or "").strip()
            if enabled:
                config["destination"] = _validate_destination(raw_destination)
            elif raw_destination:
                if os.name != "nt":
                    raise ValueError("تنظیم مسیر درایو/فلش فقط روی ویندوزی که Django روی آن اجرا می‌شود امکان‌پذیر است.")
                candidate = Path(raw_destination).expanduser()
                if not candidate.is_absolute():
                    raise ValueError("مسیر باید کامل و مطلق باشد؛ نمونه: D:\\SchoolBackups یا F:\\Backup")
                config["destination"] = str(candidate)
            else:
                config["destination"] = ""
            config["mode"] = str(request.data.get("mode", old.get("mode", "quick")))
            if config["mode"] not in ("quick", "full"):
                raise ValueError("نوع بکاپ باید سریع یا کامل باشد.")
            config["schedule_mode"] = str(request.data.get("schedule_mode", old.get("schedule_mode", config["mode"])))
            if config["schedule_mode"] not in ("quick", "full"):
                raise ValueError("نوع بکاپ زمان‌بندی‌شده باید سریع یا کامل باشد.")
            encryption_enabled = request.data.get("encryption_enabled", old.get("encryption_enabled", False))
            if not isinstance(encryption_enabled, bool):
                raise ValueError("فعال‌بودن رمزگذاری باید true یا false باشد.")
            supplied_password = str(request.data.get("encryption_password", "") or "")
            confirmed_password = str(request.data.get("encryption_password_confirm", "") or "")
            config["encryption_enabled"] = encryption_enabled
            if encryption_enabled:
                try:
                    import cryptography  # noqa: F401
                except ImportError as exc:
                    raise ValueError("برای رمزگذاری، در همان Python که Django را اجرا می‌کند دستور python -m pip install -r windows-backup/requirements-encryption.txt را اجرا و Django را دوباره راه‌اندازی کنید.") from exc
                if supplied_password:
                    if len(supplied_password) < 12:
                        raise ValueError("گذرواژهٔ رمزگذاری باید دست‌کم ۱۲ نویسه باشد.")
                    if supplied_password != confirmed_password:
                        raise ValueError("گذرواژه و تکرار آن یکسان نیستند.")
                    config["encryption_secret_protected"] = _backup_crypto().protect_secret(supplied_password)
                elif not config.get("encryption_secret_protected"):
                    raise ValueError("برای فعال‌کردن رمزگذاری، یک گذرواژهٔ حداقل ۱۲ نویسه‌ای وارد و تکرار کنید.")
            else:
                config["encryption_secret_protected"] = ""
            config["frequency"] = str(request.data.get("frequency", old.get("frequency", "daily")))
            if config["frequency"] not in ("daily", "weekly"):
                raise ValueError("تناوب باید روزانه یا هفتگی باشد.")
            config["time"] = str(request.data.get("time", old.get("time", "02:00")))
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", config["time"]):
                raise ValueError("ساعت را در قالب 24 ساعته مثل 02:30 وارد کنید.")
            multiple = request.data.get("multiple_times_enabled", old.get("multiple_times_enabled", False))
            if not isinstance(multiple, bool):
                raise ValueError("فعال‌بودن چند نوبت در روز باید true یا false باشد.")
            multiple = multiple and config["frequency"] == "daily"
            extra_times = request.data.get("extra_times", old.get("extra_times", [])) if multiple else []
            if multiple:
                if not isinstance(extra_times, list) or not 1 <= len(extra_times) <= 11:
                    raise ValueError("تعداد دفعات بکاپ در روز باید بین ۲ تا ۱۲ باشد.")
                extra_times = [str(item) for item in extra_times]
                if not all(re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", item) for item in extra_times):
                    raise ValueError("ساعت همهٔ نوبت‌های بکاپ را وارد کنید.")
                if len({config["time"], *extra_times}) != len(extra_times) + 1:
                    raise ValueError("ساعت نوبت‌های بکاپ نباید تکراری باشد.")
            config["multiple_times_enabled"] = multiple
            config["extra_times"] = sorted(extra_times)
            config["weekday"] = int(request.data.get("weekday", old.get("weekday", 0)))
            if not 0 <= config["weekday"] <= 6:
                raise ValueError("روز هفته معتبر نیست.")
            config["schedule_enabled"] = enabled
            config["project_root"] = str(_project_root())
            schedule_keys = ("schedule_enabled", "frequency", "time", "weekday", "multiple_times_enabled", "extra_times")
            if enabled and any(config.get(key) != old.get(key) for key in schedule_keys):
                # نوبت‌های قبل از لحظهٔ فعال‌سازی/تغییر زمان‌بندی نباید «ازدست‌رفته» تلقی و فوراً اجرا شوند.
                config["schedule_since"] = datetime.now().isoformat(timespec="seconds")
            _write_config(config)
            if os.name == "nt":
                _, _, apply_script, _ = _tool_paths()
                if not apply_script.is_file():
                    raise ValueError("فایل تنظیم زمان‌بندی ویندوز پیدا نشد.")
                result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(apply_script), "-ConfigPath", str(_config_path()), "-TaskName", TASK_NAME], capture_output=True, text=True, timeout=45, check=False)
                if result.returncode != 0:
                    raise ValueError((result.stderr or result.stdout or "ثبت Task Scheduler ناموفق بود.")[-1500:])
            return Response(_public_config(config))
        except (ValueError, TypeError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            _write_config(old)
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class SystemBackupStartView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not _admin(request):
            return Response({"error": "فقط مدیر کل اجازهٔ تهیهٔ بکاپ دارد."}, status=status.HTTP_403_FORBIDDEN)
        config = _load_config()

        def failed_to_start(exc):
            _record_history("", {"state": "failed", "mode": request.data.get("mode", config.get("mode")), "message": "بکاپ دستی شروع نشد.", "error": str(exc)}, destination=str(request.data.get("destination", config.get("destination")) or ""))

        try:
            mode = str(request.data.get("mode", config.get("mode", "quick")))
            if mode not in ("quick", "full"):
                raise ValueError("نوع بکاپ نامعتبر است.")
            destination = _validate_destination(request.data.get("destination", config.get("destination")))
            job_id = _start_job(mode, destination)
            return Response({"job_id": job_id, "state": "queued"}, status=status.HTTP_202_ACCEPTED)
        except RuntimeError as exc:
            failed_to_start(exc)
            return Response({"error": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (ValueError, OSError) as exc:
            failed_to_start(exc)
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class SystemBackupHistoryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _admin(request):
            return Response({"error": "فقط مدیر کل اجازهٔ مشاهدهٔ تاریخچهٔ بکاپ را دارد."}, status=status.HTTP_403_FORBIDDEN)
        try:
            return Response({"entries": _read_history(), "file": str(_history_path())})
        except OSError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class SystemBackupJobView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id):
        if not _admin(request):
            return Response({"error": "فقط مدیر کل اجازهٔ مشاهدهٔ وضعیت بکاپ را دارد."}, status=status.HTTP_403_FORBIDDEN)
        job = _refresh_job(job_id) if _read_job(job_id) else None
        if not job:
            return Response({"error": "شناسهٔ عملیات پیدا نشد."}, status=status.HTTP_404_NOT_FOUND)
        for private_key in ("pid", "server_pid", "partial_paths"):
            job.pop(private_key, None)
        # مسیر فایل log سرور به کلاینت ارسال نمی‌شود.
        job.pop("log_path", None)
        job.pop("archive_name", None)
        return Response(job)


class SystemBackupStatusView(APIView):
    """Minimal live status for the blocking progress overlay in the admin application."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(_active_backup_status())


class SystemBackupRestoreView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        if not _admin(request):
            return Response({"error": "فقط مدیر کل اجازهٔ بازیابی بکاپ را دارد."}, status=status.HTTP_403_FORBIDDEN)
        _cleanup_restore_previews()
        uploaded = request.FILES.get("file")
        if not uploaded:
            return Response({"error": "فایل ZIP پشتیبان را انتخاب کنید."}, status=status.HTTP_400_BAD_REQUEST)
        filename = str(uploaded.name or "").lower()
        if not filename.endswith((".zip", ".enc")):
            return Response({"error": "فقط فایل بکاپ با پسوند ZIP یا ENC پذیرفته می‌شود."}, status=status.HTTP_400_BAD_REQUEST)
        suffix = ".zip.enc" if filename.endswith(".zip.enc") else (".enc" if filename.endswith(".enc") else ".zip")
        preview_id = str(uuid.uuid4())
        jobs = _job_dir()
        archive_path = jobs / f"restore-preview-{preview_id}{suffix}"
        try:
            digest = hashlib.sha256()
            with archive_path.open("xb") as target:
                for chunk in uploaded.chunks():
                    target.write(chunk)
                    digest.update(chunk)
            crypto = _backup_crypto()
            if not crypto.is_encrypted(archive_path) and not zipfile.is_zipfile(archive_path):
                raise ValueError("فایل انتخاب‌شده ZIP قابل‌خواندن یا بکاپ رمزگذاری‌شدهٔ معتبر نیست.")
            password = str(request.data.get("password", "") or "")
            if crypto.is_encrypted(archive_path) and not password:
                raise ValueError("برای اعتبارسنجی فایل رمزگذاری‌شده، گذرواژه را وارد کنید.")
            archive_sha256 = digest.hexdigest()
            job_id = _start_job("preview", "", action="preview", archive_path=archive_path, password=password, preview_id=preview_id, expected_archive_sha256=archive_sha256)
            metadata = {"preview_id": preview_id, "job_id": job_id, "archive_name": archive_path.name, "archive_sha256": archive_sha256, "created_at": datetime.now().astimezone().isoformat()}
            (jobs / f"restore-preview-{preview_id}.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
            return Response({"job_id": job_id, "preview_id": preview_id, "state": "queued"}, status=status.HTTP_202_ACCEPTED)
        except RuntimeError as exc:
            archive_path.unlink(missing_ok=True)
            return Response({"error": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (OSError, ValueError) as exc:
            archive_path.unlink(missing_ok=True)
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class SystemBackupRestoreConfirmView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not _admin(request):
            return Response({"error": "فقط مدیر کل اجازهٔ تأیید بازیابی بکاپ را دارد."}, status=status.HTTP_403_FORBIDDEN)
        preview_id = str(request.data.get("preview_id", ""))
        try:
            uuid.UUID(preview_id)
        except (ValueError, TypeError):
            return Response({"error": "شناسهٔ پیش‌نمایش نامعتبر است؛ فایل را دوباره اعتبارسنجی کنید."}, status=status.HTTP_400_BAD_REQUEST)
        _cleanup_restore_previews()
        jobs = _job_dir()
        metadata_path = jobs / f"restore-preview-{preview_id}.json"
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            archive_name = str(metadata.get("archive_name", ""))
            if not archive_name.startswith(f"restore-preview-{preview_id}.") or Path(archive_name).name != archive_name:
                raise ValueError("ارجاع فایل پیش‌نمایش معتبر نیست.")
            archive_path = jobs / archive_name
            if _sha256_file(archive_path) != metadata.get("archive_sha256"):
                raise ValueError("محتوای فایل پس از پیش‌نمایش تغییر کرده است؛ فایل را دوباره انتخاب و اعتبارسنجی کنید.")
            preview_job = _read_job(metadata.get("job_id", ""))
            if not preview_job or preview_job.get("state") != "completed" or preview_job.get("action") != "preview" or not preview_job.get("preview", {}).get("valid"):
                raise ValueError("فایل هنوز با موفقیت اعتبارسنجی نشده است؛ ابتدا پیش‌نمایش را کامل کنید.")
            if not archive_path.is_file():
                raise ValueError("فایل موقت منقضی یا پاک شده است؛ فایل را دوباره انتخاب و اعتبارسنجی کنید.")
            password = str(request.data.get("password", "") or "")
            if archive_path.suffix.lower() == ".enc" and not password:
                raise ValueError("برای بازیابی فایل رمزگذاری‌شده، گذرواژه را دوباره وارد کنید.")
            job_id = _start_job(preview_job.get("preview", {}).get("mode", "quick"), "", action="restore", archive_path=archive_path, password=password, cleanup_archive=True)
            metadata_path.unlink(missing_ok=True)
            return Response({"job_id": job_id, "state": "queued", "action": "restore"}, status=status.HTTP_202_ACCEPTED)
        except FileNotFoundError:
            return Response({"error": "پیش‌نمایش پیدا نشد یا منقضی شده است؛ فایل را دوباره اعتبارسنجی کنید."}, status=status.HTTP_410_GONE)
        except RuntimeError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class SystemBackupCancelView(APIView):
    permission_classes = [IsAuthenticated]
    def post(self, request, job_id):
        if not _admin(request):
            return Response({"error": "فقط مدیر کل اجازهٔ توقف عملیات بکاپ را دارد."}, status=status.HTTP_403_FORBIDDEN)
        job = _read_job(job_id)
        if not job:
            return Response({"error": "شناسهٔ عملیات پیدا نشد."}, status=status.HTTP_404_NOT_FOUND)
        if job.get("state") not in ("queued", "running"):
            return Response({"error": "این عملیات فعال نیست یا قبلاً پایان یافته است."}, status=status.HTTP_409_CONFLICT)
        if job.get("action") == "restore" and int(job.get("percent", 0) or 0) >= 70:
            return Response({"error": "جایگزینی فایل‌ها آغاز شده و توقف در این مرحله ممکن است داده‌ها را ناقص کند. اجازهٔ توقف داده نشد.", "cancel_unavailable": True}, status=status.HTTP_409_CONFLICT)
        # عملیات مرده (مثلاً برنامه بسته شده) همین حالا لغو می‌شود؛ کسی نیست که فایل لغو را بخواند.
        if not _job_alive(job_id, job):
            _finish_dead_job(job_id, job, cancelled=True)
            return Response({"requested": True, "message": "عملیات لغو شد."}, status=status.HTTP_202_ACCEPTED)
        (_job_dir() / f"{job_id}.json.cancel").write_text("cancel", encoding="ascii")
        # پردازهٔ یتیم (Django دوباره اجرا شده) ناظر ندارد؛ بکاپ/اعتبارسنجی آن مستقیم بسته می‌شود.
        if job_id not in _RUNNING_JOBS and job.get("action") in ("backup", "preview") and _child_alive(job):
            owner = job.get("server_pid")
            if not (owner and str(owner) != str(os.getpid()) and _pid_alive(owner, _timestamp(job.get("created_at")))):
                try:
                    os.kill(int(job["pid"]), signal.SIGTERM)
                    time.sleep(0.5)
                    _finish_dead_job(job_id, job, cancelled=True)
                    return Response({"requested": True, "message": "عملیات لغو شد."}, status=status.HTTP_202_ACCEPTED)
                except OSError:
                    pass
        job["cancel_requested"] = True
        job["message"] = "درخواست لغو دریافت شد؛ عملیات در اولین نقطهٔ امن متوقف می‌شود."
        _write_job(job_id, job)
        return Response({"requested": True, "message": job["message"]}, status=status.HTTP_202_ACCEPTED)
