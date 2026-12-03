#!/usr/bin/env python3
"""Integrity-checked SQLite/media and full-source backup/restore utility."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import traceback
import zipfile
import getpass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from backup_crypto import decrypt_file, encrypt_file, is_encrypted, unprotect_secret


def configure_redirected_output() -> None:
    """Use UTF-8 for redirected Windows logs so Persian progress/errors never crash a job."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            if not stream.isatty() and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (OSError, ValueError):
            pass


configure_redirected_output()

MANIFEST_NAME = "manifest.json"
DB_ARCHIVE_NAME = "data/db.sqlite3"
MEDIA_PREFIX = "media/"
SOURCE_PREFIX = "source/"
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "env", ".expo", "build", "dist", "coverage", ".next", ".system_backup_jobs"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".partial"}
SKIP_FILES = {"backup-config.json", "backup-config.json.tmp"}


def now_stamp() -> str:
    return datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")


def sha256_file(path: Path, cancel_check=None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            if cancel_check:
                cancel_check()
            digest.update(chunk)
    return digest.hexdigest()


class BackupCancelled(RuntimeError):
    """Raised at safe checkpoints when an operator cancels a running job."""


class Progress:
    def __init__(self, path: Path | None):
        self.path = path

    def check_cancelled(self) -> None:
        if self.path and Path(str(self.path) + ".cancel").exists():
            raise BackupCancelled("عملیات به درخواست کاربر لغو شد؛ فایل نهایی ثبت نشده است.")

    def report(self, percent: int, message: str, state: str = "running", **extra) -> None:
        if state not in ("cancelled", "failed", "completed"):
            self.check_cancelled()
        value = {"percent": max(0, min(100, int(percent))), "message": message, "state": state, "updated_at": datetime.now(timezone.utc).isoformat(), "pid": os.getpid(), **extra}
        if self.path:
            try:
                previous = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(previous, dict):
                    value = {**previous, **value}
            except (OSError, json.JSONDecodeError):
                pass
            payload = json.dumps(value, ensure_ascii=False)
            tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(payload, encoding="utf-8")
                for attempt in range(8):
                    try:
                        os.replace(tmp, self.path)
                        break
                    except PermissionError:
                        if attempt == 7:
                            raise
                        time.sleep(0.05 * (attempt + 1))
            except OSError:
                # وضعیت پیشرفت best-effort است؛ قفل کوتاه Windows/آنتی‌ویروس
                # نباید فرایند اصلی بکاپ و ZIP را متوقف کند.
                try:
                    self.path.write_text(payload, encoding="utf-8")
                except OSError:
                    pass
            finally:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
        print(f"[[PROGRESS]] {value['percent']} {message}", flush=True)


def resolve_roots(project_root: Path) -> tuple[Path, Path, str]:
    root = project_root.expanduser().resolve()
    if (root / "language-school" / "db.sqlite3").is_file():
        return root, root / "language-school", "language-school"
    if (root / "db.sqlite3").is_file():
        if root.name.lower() == "language-school":
            return root.parent, root, "language-school"
        return root, root, ""
    raise FileNotFoundError(f"فایل db.sqlite3 پیدا نشد. پوشهٔ پروژه باید شامل language-school\\db.sqlite3 یا خود دیتابیس باشد: {root}")


def target_roots(project_root: Path, django_relative: str) -> tuple[Path, Path]:
    root = project_root.expanduser().resolve()
    relative = PurePosixPath(django_relative) if django_relative else PurePosixPath()
    if django_relative and root.name.lower() == relative.name.lower():
        root = root.parent
    django_root = root.joinpath(*relative.parts) if django_relative else root
    return root, django_root


def sqlite_snapshot(source: Path, destination: Path) -> None:
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True, timeout=60)
    dst = sqlite3.connect(destination, timeout=60)
    try:
        src.backup(dst, pages=256, sleep=0.05)
        integrity = dst.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError(f"بررسی سلامت SQLite ناموفق بود: {integrity}")
    finally:
        dst.close()
        src.close()


def iter_media_files(media_root: Path):
    if not media_root.is_dir():
        return
    for path in sorted(media_root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            yield path


def iter_source_files(project_root: Path, django_relative: str, destination: Path):
    db_relative = PurePosixPath(django_relative) / "db.sqlite3" if django_relative else PurePosixPath("db.sqlite3")
    media_relative = PurePosixPath(django_relative) / "media" if django_relative else PurePosixPath("media")
    for path in sorted(project_root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(project_root)
        if any(part in SKIP_DIRS for part in relative.parts) or path.suffix.lower() in SKIP_SUFFIXES or path.name in SKIP_FILES:
            continue
        posix = PurePosixPath(relative.as_posix())
        if posix == db_relative or posix.parts[:len(media_relative.parts)] == media_relative.parts:
            continue  # دیتابیس و media با snapshot اختصاصی وارد می‌شوند
        try:
            if path.resolve().is_relative_to(destination):
                continue  # محل بکاپ، به‌خصوص اگر روی دیسک اصلی باشد، دوباره وارد ZIP نشود
        except (OSError, ValueError):
            pass
        if path.name in {"db.sqlite3-wal", "db.sqlite3-shm"}:
            continue
        yield path


def write_member(archive: zipfile.ZipFile, source: Path, archive_name: str, start: int, end: int, progress: Progress, total_bytes: int, completed_bytes: int, label: str) -> tuple[dict, int]:
    digest = hashlib.sha256()
    written = 0
    with source.open("rb") as inp, archive.open(archive_name, "w", force_zip64=True) as out:
        for chunk in iter(lambda: inp.read(1024 * 1024), b""):
            out.write(chunk)
            digest.update(chunk)
            written += len(chunk)
            if total_bytes:
                current = start + int((end - start) * min(total_bytes, completed_bytes + written) / total_bytes)
                progress.report(current, f"در حال فشرده‌سازی: {label}")
    return {"path": archive_name, "size": written, "sha256": digest.hexdigest()}, written


def verify_zip_crc(archive: zipfile.ZipFile, progress: Progress, start: int, end: int, stage_label: str) -> None:
    """Read every ZIP member in cancellable chunks; ZipExtFile validates CRC at EOF."""
    members = [info for info in archive.infolist() if not info.is_dir()]
    total_bytes = sum(info.file_size for info in members) or 1
    checked = 0
    for info in members:
        with archive.open(info, "r") as source:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                checked += len(chunk)
                percent = start + int((end - start) * min(total_bytes, checked) / total_bytes)
                progress.report(percent, f"{stage_label}: {info.filename}")
        if info.file_size == 0:
            progress.report(start + int((end - start) * min(total_bytes, checked) / total_bytes), f"{stage_label}: {info.filename}")


def create_backup(project_root: Path, destination: Path, mode: str = "quick", progress_file: Path | None = None, encrypt: bool = False, password: str | None = None) -> Path:
    if mode not in ("quick", "full"):
        raise ValueError("نوع بکاپ باید quick یا full باشد")
    if encrypt and not password:
        raise ValueError("رمزگذاری فعال است اما گذرواژه تنظیم نشده؛ رمز را در صفحهٔ تنظیمات بکاپ ثبت کنید.")
    root, django_root, django_relative = resolve_roots(project_root)
    database = django_root / "db.sqlite3"
    media_root = django_root / "media"
    destination = destination.expanduser().resolve()
    if mode == "full" and destination == root:
        raise ValueError("برای بکاپ کامل، مقصد را خود پوشهٔ پروژه انتخاب نکنید؛ یک زیرپوشه یا درایو دیگر برگزینید.")
    destination.mkdir(parents=True, exist_ok=True)
    base_output = destination / f"language-school-{mode}-backup_{now_stamp()}.zip"
    output = Path(str(base_output) + ".enc") if encrypt else base_output
    if output.exists() or base_output.exists():
        stamp = now_stamp()
        base_output = destination / f"language-school-{mode}-backup_{stamp}_{os.getpid()}.zip"
        output = Path(str(base_output) + ".enc") if encrypt else base_output
    if encrypt:
        fd, plain_temp_name = tempfile.mkstemp(prefix="language_school_plain_", suffix=".zip.partial")
        os.close(fd)
        temp_output = Path(plain_temp_name)
    else:
        temp_output = base_output.with_suffix(base_output.suffix + ".partial")
    temp_encrypted = output.with_suffix(output.suffix + ".partial") if encrypt else None
    progress = Progress(progress_file)
    progress.report(1, "آماده‌سازی و بررسی مسیرها", partial_paths=[str(item) for item in (temp_output, temp_encrypted) if item])

    with tempfile.TemporaryDirectory(prefix="language_school_backup_") as tmp:
        snapshot = Path(tmp) / "db.sqlite3"
        progress.report(4, "ساخت snapshot سازگار از SQLite")
        sqlite_snapshot(database, snapshot)
        media_files = list(iter_media_files(media_root) or [])
        source_files = list(iter_source_files(root, django_relative, destination) or []) if mode == "full" else []
        if mode == "full" and not source_files:
            raise RuntimeError("هیچ فایل سورس قابل‌بازیابی برای بکاپ کامل پیدا نشد؛ مقصد را بیرون از ریشهٔ پروژه انتخاب کنید.")
        source_directories = []
        if mode == "full":
            media_relative = (PurePosixPath(django_relative) / "media") if django_relative else PurePosixPath("media")
            for item in sorted(root.rglob("*")):
                if not item.is_dir() or item.is_symlink():
                    continue
                relative = item.relative_to(root)
                if any(part in SKIP_DIRS for part in relative.parts):
                    continue
                posix = PurePosixPath(relative.as_posix())
                if posix == media_relative or posix.parts[:len(media_relative.parts)] == media_relative.parts:
                    continue
                try:
                    if item.resolve().is_relative_to(destination):
                        continue
                except (OSError, ValueError):
                    pass
                source_directories.append(f"{SOURCE_PREFIX}{posix.as_posix()}/")
        entries: list[tuple[Path, str, str]] = [(snapshot, DB_ARCHIVE_NAME, "SQLite")]
        entries.extend((item, MEDIA_PREFIX + item.relative_to(media_root).as_posix(), item.name) for item in media_files)
        entries.extend((item, SOURCE_PREFIX + item.relative_to(root).as_posix(), item.name) for item in source_files)
        total_bytes = sum(item.stat().st_size for item, _, _ in entries) or 1
        completed_bytes = 0
        files = []
        progress.report(8, f"آمادهٔ افزودن {len(media_files)} فایل رسانه و {len(source_files)} فایل سورس")
        try:
            with zipfile.ZipFile(temp_output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
                for directory in source_directories:
                    archive.writestr(directory, b"")
                for index, (item, archive_name, label) in enumerate(entries):
                    start = 8 + int(82 * completed_bytes / total_bytes)
                    end = 8 + int(82 * (completed_bytes + item.stat().st_size) / total_bytes)
                    entry, written = write_member(archive, item, archive_name, start, max(start, end), progress, total_bytes, completed_bytes, label)
                    files.append(entry)
                    completed_bytes += written
                    if item.stat().st_size == 0:
                        progress.report(end, f"افزوده شد ({index + 1}/{len(entries)}): {label}")
                manifest = {
                    "format": "language-school-backup-v3",
                    "mode": mode,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "project_root_name": root.name,
                    "django_relative": django_relative,
                    "source_roots": sorted(
                        {PurePosixPath(entry[1][len(SOURCE_PREFIX):]).parts[0] for entry in entries if entry[1].startswith(SOURCE_PREFIX) and len(PurePosixPath(entry[1][len(SOURCE_PREFIX):]).parts) > 1}
                        | {PurePosixPath(directory.rstrip("/")).parts[1] for directory in source_directories if len(PurePosixPath(directory.rstrip("/")).parts) > 1}
                    ),
                    "source_directories": source_directories,
                    "database": "SQLite; snapshotted through sqlite3.Connection.backup",
                    "media_file_count": len(media_files),
                    "source_file_count": len(source_files),
                    "files": files,
                    "integrity": "SHA-256 per file; SQLite PRAGMA integrity_check=ok",
                }
                archive.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
            progress.report(92, "بررسی ZIP و checksumها")
            with zipfile.ZipFile(temp_output, "r") as archive:
                verify_zip_crc(archive, progress, 92, 95, "آزمون سلامت ZIP")
                check_manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
                hash_total = sum(max(0, int(entry.get("size", 0))) for entry in check_manifest["files"]) or 1
                hash_checked = 0
                for entry in check_manifest["files"]:
                    digest = hashlib.sha256()
                    size = 0
                    with archive.open(entry["path"]) as source:
                        for chunk in iter(lambda: source.read(1024 * 1024), b""):
                            progress.check_cancelled()
                            digest.update(chunk)
                            size += len(chunk)
                            hash_checked += len(chunk)
                            percent = 95 + int(4 * min(hash_total, hash_checked) / hash_total)
                            progress.report(percent, f"تأیید checksum: {entry['path']}")
                    if size != int(entry["size"]) or digest.hexdigest() != entry["sha256"]:
                        raise RuntimeError(f"بررسی checksum بعد از ساخت ناموفق بود: {entry['path']}")
            progress.report(99, "اعتبارسنجی کامل شد؛ آمادهٔ ثبت فایل نهایی")
            if encrypt:
                progress.report(96, "رمزگذاری AES-256-GCM و محافظت از آرشیو")
                encrypt_file(temp_output, temp_encrypted, password, cancel_check=progress.check_cancelled)
                progress.report(98, "آزمون صحت فایل رمزگذاری‌شده")
                with tempfile.TemporaryDirectory(prefix="language_school_verify_encrypted_") as verify_dir:
                    verified_plain = Path(verify_dir) / "verified.zip"
                    decrypt_file(temp_encrypted, verified_plain, password, cancel_check=progress.check_cancelled)
                    if sha256_file(temp_output, progress.check_cancelled) != sha256_file(verified_plain, progress.check_cancelled):
                        raise RuntimeError("آزمون صحت پس از رمزگذاری موفق نبود؛ فایل نهایی ثبت نشد.")
                progress.check_cancelled()
                os.replace(temp_encrypted, output)
                temp_output.unlink(missing_ok=True)
            else:
                progress.check_cancelled()
                os.replace(temp_output, output)
        except Exception:
            temp_output.unlink(missing_ok=True)
            if temp_encrypted:
                temp_encrypted.unlink(missing_ok=True)
            raise

    progress.report(100, "بکاپ کامل شد و تمام checksumها صحیح است", state="completed", output=str(output), output_size=output.stat().st_size)
    print(f"بکاپ سالم ({mode}) ساخته شد: {output}")
    print(f"حجم فایل: {output.stat().st_size:,} بایت؛ رسانه: {len(media_files):,}؛ سورس: {len(source_files):,}")
    print("فایل با AES-256-GCM رمزگذاری شده است؛ برای بازیابی گذرواژه لازم است." if encrypt else "ZIP رمزگذاری نشده است؛ آن را در مسیر خصوصی/فلش امن نگه دارید.")
    return output


def safe_archive_path(name: str) -> PurePosixPath:
    value = PurePosixPath(name)
    if "\\" in name or "\x00" in name or value.is_absolute() or not value.parts or str(value) != name or any(part in ("..", "") or ":" in part for part in value.parts):
        raise ValueError(f"مسیر ناامن داخل ZIP: {name}")
    if name != DB_ARCHIVE_NAME and not name.startswith(MEDIA_PREFIX) and not name.startswith(SOURCE_PREFIX):
        raise ValueError(f"عضو ناشناخته در ZIP پشتیبان: {name}")
    return value


def verify_and_stage(archive_path: Path, stage: Path, progress: Progress) -> tuple[Path, Path, Path, dict]:
    progress.report(2, "بررسی ZIP پشتیبان")
    with zipfile.ZipFile(archive_path, "r") as archive:
        verify_zip_crc(archive, progress, 2, 5, "آزمون سلامت ZIP پشتیبان")
        try:
            manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
        except Exception as exc:
            raise RuntimeError("manifest.json موجود یا قابل‌خواندن نیست") from exc
        if manifest.get("format") not in ("language-school-backup-v1", "language-school-backup-v2", "language-school-backup-v3") or not isinstance(manifest.get("files"), list):
            raise RuntimeError("نسخه/ساختار فایل پشتیبان پشتیبانی نمی‌شود")
        members = set(archive.namelist())
        declared = set()
        declared_directories = set()
        for entry in manifest["files"]:
            name = str(entry.get("path", ""))
            safe_archive_path(name)
            if name in declared or name not in members:
                raise RuntimeError(f"مسیر تکراری یا فایل مفقود در پشتیبان: {name}")
            declared.add(name)
        for name in declared:
            parts = PurePosixPath(name).parts
            for index in range(1, len(parts)):
                parent = "/".join(parts[:index])
                if parent in declared:
                    raise RuntimeError(f"تداخل مسیر فایل در manifest بکاپ: {parent} و {name}")
        for directory_name in manifest.get("source_directories", []):
            directory_name = str(directory_name)
            if not directory_name.endswith("/") or not directory_name.startswith(SOURCE_PREFIX):
                raise RuntimeError(f"مسیر پوشهٔ نامعتبر در manifest بکاپ: {directory_name}")
            directory_path = directory_name[:-1]
            safe_archive_path(directory_path)
            if directory_name in declared_directories or directory_path in declared or directory_name not in members or not archive.getinfo(directory_name).is_dir():
                raise RuntimeError(f"پوشهٔ اعلام‌شده مفقود یا تکراری در بکاپ: {directory_name}")
            if any(directory_path.startswith(filename + "/") for filename in declared):
                raise RuntimeError(f"تداخل فایل و پوشه در manifest بکاپ: {directory_path}")
            declared_directories.add(directory_name)
        if DB_ARCHIVE_NAME not in declared:
            raise RuntimeError("فایل پایگاه‌داده در پشتیبان پیدا نشد")
        if members - declared - declared_directories - {MANIFEST_NAME}:
            raise RuntimeError("ZIP حاوی فایل‌های اعلام‌نشده است؛ بازیابی متوقف شد")
        total = sum(max(0, int(item.get("size", 0))) for item in manifest["files"]) or 1
        copied = 0
        staged_db = stage / DB_ARCHIVE_NAME
        staged_media = stage / "media"
        staged_source = stage / "source"
        for directory_name in declared_directories:
            rel_dir = PurePosixPath(directory_name.rstrip("/"))
            target_dir = stage.joinpath(*rel_dir.parts)
            try:
                target_dir.resolve().relative_to(stage.resolve())
            except (OSError, ValueError) as exc:
                raise ValueError(f"مسیر پوشه از پوشهٔ موقت بازیابی خارج می‌شود: {directory_name}") from exc
            target_dir.mkdir(parents=True, exist_ok=True)
        for entry in manifest["files"]:
            name = entry["path"]
            rel = PurePosixPath(name)
            target = stage.joinpath(*rel.parts)
            try:
                target.resolve().relative_to(stage.resolve())
            except (OSError, ValueError) as exc:
                raise ValueError(f"مسیر فایل از پوشهٔ موقت بازیابی خارج می‌شود: {name}") from exc
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            size = 0
            with archive.open(name, "r") as src, target.open("wb") as dst:
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    dst.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
                    pct = 5 + int(60 * min(total, copied + size) / total)
                    progress.report(pct, f"تأیید و آماده‌سازی: {rel.name or name}")
            if size != int(entry.get("size", -1)) or digest.hexdigest() != entry.get("sha256"):
                raise RuntimeError(f"اندازه یا checksum فایل با manifest تطابق ندارد: {name}")
            copied += size
    con = sqlite3.connect(f"file:{staged_db.as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        result = con.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise RuntimeError(f"دیتابیس پشتیبان سالم نیست: {result}")
    finally:
        con.close()
    if manifest.get("mode") == "full" and not any(item["path"].startswith(SOURCE_PREFIX) for item in manifest["files"]):
        raise RuntimeError("بکاپ کامل است اما فایل‌های سورس در آن پیدا نشد")
    return staged_db, staged_media, staged_source, manifest


def _current_source_inventory(root: Path, django_relative: str):
    db_relative = (PurePosixPath(django_relative) / "db.sqlite3").as_posix() if django_relative else "db.sqlite3"
    media_relative = (PurePosixPath(django_relative) / "media").as_posix() if django_relative else "media"
    files = {}
    excluded_files = []
    excluded_directories = []
    directories_found = []
    for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        relative_dir = current_path.relative_to(root)
        kept = []
        for dirname in directories:
            directory_path = current_path / dirname
            relative = (relative_dir / dirname).as_posix()
            if directory_path.is_symlink():
                continue
            if dirname in SKIP_DIRS:
                excluded_directories.append(relative)
                continue
            if relative == media_relative:
                continue
            directories_found.append(relative)
            kept.append(dirname)
        directories[:] = kept
        for filename in filenames:
            path = current_path / filename
            if path.is_symlink() or not path.is_file():
                continue
            relative = (relative_dir / filename).as_posix()
            if relative == db_relative or relative.startswith(media_relative + "/") or filename in {"db.sqlite3-wal", "db.sqlite3-shm"}:
                continue
            if path.suffix.lower() in SKIP_SUFFIXES or filename in SKIP_FILES:
                excluded_files.append(relative)
                continue
            files[relative] = path
    return files, excluded_files, excluded_directories, directories_found


def _compare_manifest_files(archive_files: dict, current_files: dict, progress: Progress, start_percent: int = 70, span: int = 20):
    added, modified, unchanged = [], [], []
    total = max(1, len(archive_files))
    for index, (relative, entry) in enumerate(sorted(archive_files.items()), 1):
        current_path = current_files.get(relative)
        record = {"path": relative, "size": int(entry.get("size", 0))}
        if not current_path:
            added.append(record)
        elif sha256_file(current_path) == entry.get("sha256"):
            unchanged.append(record)
        else:
            modified.append(record)
        if index % 50 == 0 or index == total:
            progress.report(start_percent + int(span * index / total), f"مقایسهٔ تغییرات: {index} از {len(archive_files)} فایل")
    removed = [{"path": relative} for relative in sorted(set(current_files) - set(archive_files))]
    details_limit = 200
    by_root = {}
    for category, records in (("added", added), ("modified", modified), ("unchanged", unchanged), ("removed", removed)):
        for record in records:
            relative = str(record["path"])
            folder = relative.split("/", 1)[0] if "/" in relative else "(فایل‌های ریشه)"
            group = by_root.setdefault(folder, {"counts": {"added": 0, "modified": 0, "unchanged": 0, "removed": 0}, "details": {"added": [], "modified": [], "unchanged": [], "removed": []}, "details_truncated": {"added": 0, "modified": 0, "unchanged": 0, "removed": 0}})
            group["counts"][category] += 1
            if len(group["details"][category]) < details_limit:
                group["details"][category].append(record)
            else:
                group["details_truncated"][category] += 1
    return {
        "counts": {"added": len(added), "modified": len(modified), "unchanged": len(unchanged), "removed": len(removed)},
        "details": {
            "added": added[:details_limit],
            "modified": modified[:details_limit],
            "unchanged": unchanged[:details_limit],
            "removed": removed[:details_limit],
        },
        "details_truncated": {name: max(0, len(items) - details_limit) for name, items in (("added", added), ("modified", modified), ("unchanged", unchanged), ("removed", removed))},
        "by_root": by_root,
    }


def inspect_backup(archive_path: Path, project_root: Path, progress_file: Path | None = None, password: str | None = None) -> dict:
    """Fully validate an archive and report its impact without applying any changes."""
    archive_path = archive_path.expanduser().resolve()
    if not archive_path.is_file():
        raise FileNotFoundError(f"فایل پشتیبان پیدا نشد: {archive_path}")
    if is_encrypted(archive_path):
        if not password:
            raise RuntimeError("فایل بکاپ رمزگذاری شده است؛ گذرواژهٔ آن را وارد کنید.")
        with tempfile.TemporaryDirectory(prefix="language_school_inspect_decrypt_") as tmp:
            decrypted = Path(tmp) / "backup.zip"
            decrypt_file(archive_path, decrypted, password, cancel_check=lambda: Progress(progress_file).check_cancelled())
            return inspect_backup(decrypted, project_root, progress_file, password=None)

    root, current_django_root, current_django_relative = resolve_roots(project_root)
    progress = Progress(progress_file)
    with tempfile.TemporaryDirectory(prefix="language_school_preview_", dir=root.parent) as temp_dir:
        staged_db, staged_media, staged_source, manifest = verify_and_stage(archive_path, Path(temp_dir), progress)
        mode = str(manifest.get("mode", "quick"))
        if mode not in ("quick", "full"):
            raise RuntimeError("نوع بکاپ داخل manifest معتبر نیست.")
        django_relative = str(manifest.get("django_relative", "language-school"))
        if django_relative not in ("", "language-school") or django_relative != current_django_relative:
            raise RuntimeError("ساختار پوشهٔ Django در این بکاپ با پروژهٔ جاری سازگار نیست.")

        manifest_files = {str(item["path"]): item for item in manifest["files"]}
        source_changes = None
        source_directory_changes = None
        roots = set(str(item) for item in manifest.get("source_roots", []) if item)
        roots.update(PurePosixPath(name[len(SOURCE_PREFIX):]).parts[0] for name in manifest_files if name.startswith(SOURCE_PREFIX) and len(PurePosixPath(name[len(SOURCE_PREFIX):]).parts) > 1)
        roots.update(PurePosixPath(name.rstrip("/")).parts[1] for name in manifest.get("source_directories", []) if name and len(PurePosixPath(name.rstrip("/")).parts) > 1)
        excluded_files, excluded_directories = [], []
        if mode == "full":
            current_sources, excluded_files, excluded_directories, current_directories = _current_source_inventory(root, django_relative)
            source_entries = {name[len(SOURCE_PREFIX):]: item for name, item in manifest_files.items() if name.startswith(SOURCE_PREFIX)}
            source_changes = _compare_manifest_files(source_entries, current_sources, progress, start_percent=68, span=12)
            target_directories = {str(name)[len(SOURCE_PREFIX):-1] for name in manifest.get("source_directories", []) if str(name).startswith(SOURCE_PREFIX) and str(name).endswith("/")}
            if not target_directories:  # Older full archives did not list ZIP directory entries.
                for relative in source_entries:
                    parts = PurePosixPath(relative).parts
                    target_directories.update("/".join(parts[:index]) for index in range(1, len(parts)))
            current_directory_set = set(current_directories)
            source_directory_changes = {
                "counts": {"added": len(target_directories - current_directory_set), "removed": len(current_directory_set - target_directories), "unchanged": len(target_directories & current_directory_set)},
                "details": {"added": sorted(target_directories - current_directory_set)[:200], "removed": sorted(current_directory_set - target_directories)[:200], "unchanged": sorted(target_directories & current_directory_set)[:200]},
                "details_truncated": {"added": max(0, len(target_directories - current_directory_set) - 200), "removed": max(0, len(current_directory_set - target_directories) - 200), "unchanged": max(0, len(target_directories & current_directory_set) - 200)},
            }

        media_entries = {name[len(MEDIA_PREFIX):]: item for name, item in manifest_files.items() if name.startswith(MEDIA_PREFIX)}
        current_media_root = current_django_root / "media"
        current_media_files = {path.relative_to(current_media_root).as_posix(): path for path in current_media_root.rglob("*") if path.is_file() and not path.is_symlink()} if current_media_root.is_dir() else {}
        media_changes = _compare_manifest_files(media_entries, current_media_files, progress, start_percent=84, span=12)

        total_bytes = sum(int(item.get("size", 0)) for item in manifest["files"])
        result = {
            "valid": True,
            "mode": mode,
            "created_at": manifest.get("created_at"),
            "project_root_name": manifest.get("project_root_name", root.name),
            "source_roots": sorted(roots),
            "file_count": len(manifest["files"]),
            "size_bytes": total_bytes,
            "database": {"target": f"{django_relative + '/' if django_relative else ''}db.sqlite3", "will_replace": True},
            "media": media_changes,
            "source": source_changes,
            "source_directories": source_directory_changes,
            "full_restore_warning": "بازیابی کامل کل پوشهٔ پروژه را با محتوای آرشیو جایگزین می‌کند؛ فایل‌ها و پوشه‌های فعلی که در ZIP نیستند نیز از محل فعال کنار می‌روند. نسخهٔ فعلی به‌صورت pre-restore نگه‌داری می‌شود." if mode == "full" else None,
            "excluded_current_files": excluded_files[:100],
            "excluded_current_directories": excluded_directories[:100],
            "excluded_details_truncated": {"files": max(0, len(excluded_files) - 100), "directories": max(0, len(excluded_directories) - 100)},
        }
        progress.report(98, "اعتبارسنجی ZIP کامل شد؛ هنوز هیچ فایلی جایگزین نشده است", state="completed")
        return result


def unique_previous_path(parent: Path, base_name: str, stamp: str) -> Path:
    path = parent / f"{base_name}.pre-restore_{stamp}"
    index = 1
    while path.exists():
        path = parent / f"{base_name}.pre-restore_{stamp}_{index}"
        index += 1
    return path


def restore_backup(archive_path: Path, project_root: Path, progress_file: Path | None = None, password: str | None = None) -> None:
    archive_path = archive_path.expanduser().resolve()
    if not archive_path.is_file():
        raise FileNotFoundError(f"فایل پشتیبان پیدا نشد: {archive_path}")
    if is_encrypted(archive_path):
        if password is None:
            if not sys.stdin.isatty():
                raise RuntimeError("این فایل بکاپ رمزگذاری شده است؛ گذرواژهٔ آن را در پنجرهٔ بازیابی وارد کنید.")
            password = getpass.getpass("گذرواژهٔ بکاپ رمزگذاری‌شده را وارد کنید: ")
        with tempfile.TemporaryDirectory(prefix="language_school_decrypt_") as tmp:
            decrypted = Path(tmp) / "backup.zip"
            decrypt_file(archive_path, decrypted, password, cancel_check=lambda: Progress(progress_file).check_cancelled())
            restore_backup(decrypted, project_root, progress_file, password=None)
        return
    with zipfile.ZipFile(archive_path, "r") as archive:
        try:
            first_manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
        except Exception as exc:
            raise RuntimeError("manifest.json موجود یا قابل‌خواندن نیست") from exc
    django_relative = str(first_manifest.get("django_relative", "language-school"))
    if django_relative not in ("", "language-school"):
        raise RuntimeError("مسیر Django در manifest معتبر نیست؛ بازیابی متوقف شد.")
    root, django_root = target_roots(project_root, django_relative)
    root.parent.mkdir(parents=True, exist_ok=True)
    stamp = now_stamp()
    progress = Progress(progress_file)
    with tempfile.TemporaryDirectory(prefix="language_school_restore_", dir=root.parent) as tmp:
        stage = Path(tmp)
        staged_db, staged_media, staged_source, manifest = verify_and_stage(archive_path, stage, progress)
        mode = manifest.get("mode", "quick")
        progress.report(70, "اعتبارسنجی فایل‌ها و دیتابیس پایان یافت؛ آمادهٔ جایگزینی")
        previous_root = None
        previous_db = None
        previous_media = None
        installed_root = installed_db = installed_media = False
        if mode == "full":
            previous_root = unique_previous_path(root.parent, root.name, stamp)
            moved_old_root = False
            try:
                if root.exists():
                    os.replace(root, previous_root)
                    moved_old_root = True
                os.replace(staged_source, root)
                installed_root = True
                _, django_root = target_roots(root, django_relative)
                django_root.mkdir(parents=True, exist_ok=True)
                previous_db = unique_previous_path(django_root, "db.sqlite3", stamp)
                previous_media = unique_previous_path(django_root.parent, "media", stamp)
                db_path = django_root / "db.sqlite3"
                media_path = django_root / "media"
                if db_path.exists():
                    os.replace(db_path, previous_db)
                os.replace(staged_db, db_path)
                installed_db = True
                if media_path.exists():
                    os.replace(media_path, previous_media)
                if staged_media.exists():
                    os.replace(staged_media, media_path)
                else:
                    media_path.mkdir(parents=True, exist_ok=True)
                installed_media = True
            except Exception:
                if installed_root and root.exists():
                    failed_root = unique_previous_path(root.parent, root.name + ".failed", stamp)
                    os.replace(root, failed_root)
                if moved_old_root and previous_root and previous_root.exists():
                    os.replace(previous_root, root)
                raise
        else:
            django_root.mkdir(parents=True, exist_ok=True)
            db_path = django_root / "db.sqlite3"
            media_path = django_root / "media"
            previous_db = unique_previous_path(django_root, "db.sqlite3", stamp)
            previous_media = unique_previous_path(django_root.parent, "media", stamp)
            try:
                if db_path.exists():
                    os.replace(db_path, previous_db)
                os.replace(staged_db, db_path)
                installed_db = True
                if media_path.exists():
                    os.replace(media_path, previous_media)
                if staged_media.exists():
                    os.replace(staged_media, media_path)
                else:
                    media_path.mkdir(parents=True, exist_ok=True)
                installed_media = True
            except Exception:
                if installed_media and media_path.exists():
                    shutil.rmtree(media_path, ignore_errors=True)
                if previous_media and previous_media.exists():
                    os.replace(previous_media, media_path)
                if installed_db and db_path.exists():
                    db_path.unlink()
                if previous_db and previous_db.exists():
                    os.replace(previous_db, db_path)
                raise
    progress.report(100, "بازیابی کامل شد؛ نسخه‌های قبلی برای بازگشت نگه‌داری شدند", state="completed", restored_mode=mode)
    print(f"بازیابی ({mode}) با موفقیت انجام شد: {archive_path}")
    print(f"نسخهٔ قبلی پروژه/دیتابیس/media: {previous_root or previous_db or 'موجود نبود'}")
    print("سرویس Django را در صورت بازیابی کامل، با نسخهٔ کد جدید دوباره راه‌اندازی کنید.")


def main() -> int:
    parser = argparse.ArgumentParser(description="تهیه و بازیابی بکاپ سریع یا کامل سامانه")
    sub = parser.add_subparsers(dest="command", required=True)
    backup = sub.add_parser("backup", help="تهیهٔ بکاپ سریع یا کامل")
    backup.add_argument("--project-root", required=True, type=Path, help="پوشهٔ اصلی پروژه یا پوشهٔ language-school")
    backup.add_argument("--destination", required=True, type=Path, help="پوشهٔ مقصد بکاپ")
    backup.add_argument("--mode", choices=("quick", "full"), default="quick")
    backup.add_argument("--progress-file", type=Path)
    backup.add_argument("--config-path", type=Path, help="فایل تنظیمات بکاپ؛ برای خواندن حالت رمزگذاری ذخیره‌شده در ویندوز")
    restore = sub.add_parser("restore", help="بازیابی کامل از ZIP")
    restore.add_argument("--project-root", required=True, type=Path)
    restore.add_argument("--archive", required=True, type=Path)
    restore.add_argument("--yes", action="store_true", help="تأیید صریح جایگزینی داده‌ها")
    restore.add_argument("--progress-file", type=Path)
    inspect = sub.add_parser("inspect", help="اعتبارسنجی ZIP و نمایش تغییرات بدون جایگزینی")
    inspect.add_argument("--project-root", required=True, type=Path)
    inspect.add_argument("--archive", required=True, type=Path)
    inspect.add_argument("--output-json", required=True, type=Path)
    inspect.add_argument("--progress-file", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "backup":
            encrypt = False
            password = None
            if args.config_path and args.config_path.is_file():
                config = json.loads(args.config_path.read_text(encoding="utf-8"))
                encrypt = bool(config.get("encryption_enabled", False))
                if encrypt:
                    protected = str(config.get("encryption_secret_protected", ""))
                    if not protected:
                        raise RuntimeError("رمزگذاری فعال است ولی گذرواژهٔ محافظت‌شده پیدا نشد؛ تنظیمات رمزگذاری را دوباره ذخیره کنید.")
                    password = unprotect_secret(protected)
            create_backup(args.project_root, args.destination, args.mode, args.progress_file, encrypt=encrypt, password=password)
        elif args.command == "inspect":
            inspect_password = os.environ.pop("LANGUAGE_SCHOOL_RESTORE_PASSWORD", None)
            result = inspect_backup(args.archive, args.project_root, args.progress_file, password=inspect_password)
            args.output_json.parent.mkdir(parents=True, exist_ok=True)
            temp_output = args.output_json.with_name(args.output_json.name + ".tmp")
            temp_output.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            os.replace(temp_output, args.output_json)
            print(f"پیش‌نمایش معتبر ساخته شد: {args.output_json}")
        else:
            if not args.yes:
                raise RuntimeError("بازیابی داده‌ها را جایگزین می‌کند؛ توقف سرور و تأیید صریح لازم است.")
            restore_password = os.environ.pop("LANGUAGE_SCHOOL_RESTORE_PASSWORD", None)
            restore_backup(args.archive, args.project_root, args.progress_file, password=restore_password)
        return 0
    except Exception as exc:
        cancelled = isinstance(exc, BackupCancelled)
        if getattr(args, "progress_file", None):
            Progress(args.progress_file).report(100, str(exc), state="cancelled" if cancelled else "failed", error=str(exc))
        if not cancelled:
            traceback.print_exc()
        print(f"لغو شد: {exc}" if cancelled else f"خطا: {exc}", file=sys.stderr)
        return 2 if cancelled else 1


if __name__ == "__main__":
    raise SystemExit(main())
