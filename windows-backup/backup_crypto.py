"""Encryption helpers for Language School backup archives.

Encrypted archive format: LSBACKUPENC1 header + PBKDF2 parameters + AES-256-GCM.
The passphrase itself is protected at rest with Windows DPAPI (current user scope).
"""
from __future__ import annotations

import base64
import ctypes
import os
import struct
from ctypes import wintypes
from pathlib import Path

MAGIC = b"LSBACKUPENC1\n"
SALT_SIZE = 16
NONCE_SIZE = 12
TAG_SIZE = 16
DEFAULT_ITERATIONS = 600_000
MIN_ITERATIONS = 100_000
MAX_ITERATIONS = 2_000_000
CHUNK_SIZE = 1024 * 1024


def _crypto():
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    except ImportError as exc:
        raise RuntimeError(
            "برای رمزگذاری/بازیابی رمزدار، کتابخانهٔ cryptography نصب نیست. "
            "در محیط Python مربوط به Django اجرا کنید: python -m pip install -r windows-backup/requirements-encryption.txt"
        ) from exc
    return hashes, Cipher, algorithms, modes, PBKDF2HMAC


def is_encrypted(path: Path) -> bool:
    try:
        with Path(path).open("rb") as stream:
            return stream.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def encrypt_file(source: Path, destination: Path, password: str, cancel_check=None) -> None:
    if not password:
        raise ValueError("برای ساخت بکاپ رمزگذاری‌شده، گذرواژه لازم است.")
    hashes, Cipher, algorithms, modes, PBKDF2HMAC = _crypto()
    salt = os.urandom(SALT_SIZE)
    nonce = os.urandom(NONCE_SIZE)
    iterations = DEFAULT_ITERATIONS
    header = MAGIC + struct.pack(">I", iterations) + salt + nonce
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations).derive(password.encode("utf-8"))
    encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(header)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with Path(source).open("rb") as inp, destination.open("wb") as out:
            out.write(header)
            for chunk in iter(lambda: inp.read(CHUNK_SIZE), b""):
                if cancel_check:
                    cancel_check()
                out.write(encryptor.update(chunk))
            out.write(encryptor.finalize())
            out.write(encryptor.tag)
            out.flush()
            os.fsync(out.fileno())
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def decrypt_file(source: Path, destination: Path, password: str, cancel_check=None) -> None:
    if not password:
        raise ValueError("برای بازیابی این بکاپ، گذرواژه لازم است.")
    hashes, Cipher, algorithms, modes, PBKDF2HMAC = _crypto()
    source = Path(source)
    destination = Path(destination)
    header_size = len(MAGIC) + 4 + SALT_SIZE + NONCE_SIZE
    file_size = source.stat().st_size
    if file_size < header_size + TAG_SIZE:
        raise ValueError("فایل رمزگذاری‌شده ناقص یا خراب است.")
    with source.open("rb") as inp:
        header = inp.read(header_size)
        if len(header) != header_size or not header.startswith(MAGIC):
            raise ValueError("قالب فایل رمزگذاری‌شده پشتیبانی نمی‌شود.")
        offset = len(MAGIC)
        iterations = struct.unpack(">I", header[offset:offset + 4])[0]
        if not MIN_ITERATIONS <= iterations <= MAX_ITERATIONS:
            raise ValueError("پارامترهای رمزگذاری فایل معتبر نیست.")
        offset += 4
        salt = header[offset:offset + SALT_SIZE]
        offset += SALT_SIZE
        nonce = header[offset:offset + NONCE_SIZE]
        cipher_size = file_size - header_size - TAG_SIZE
        inp.seek(file_size - TAG_SIZE)
        tag = inp.read(TAG_SIZE)
        inp.seek(header_size)
        key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations).derive(password.encode("utf-8"))
        decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(header)
        destination.parent.mkdir(parents=True, exist_ok=True)
        remaining = cipher_size
        try:
            with destination.open("wb") as out:
                while remaining:
                    if cancel_check:
                        cancel_check()
                    chunk = inp.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        raise ValueError("فایل رمزگذاری‌شده در میانه ناقص است.")
                    remaining -= len(chunk)
                    out.write(decryptor.update(chunk))
                out.write(decryptor.finalize())
                out.flush()
                os.fsync(out.fileno())
        except Exception as exc:
            destination.unlink(missing_ok=True)
            try:
                from cryptography.exceptions import InvalidTag
            except ImportError:
                InvalidTag = ()
            if InvalidTag and isinstance(exc, InvalidTag):
                raise ValueError("گذرواژه اشتباه است یا فایل رمزگذاری‌شده دستکاری/خراب شده است.") from exc
            raise


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _to_blob(value: bytes):
    buffer = ctypes.create_string_buffer(value)
    return _DataBlob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer


def _dpapi_transform(value: bytes, protect: bool) -> bytes:
    if os.name != "nt":
        raise RuntimeError("ذخیرهٔ امن گذرواژه برای بکاپ خودکار فقط روی ویندوز پشتیبانی می‌شود.")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    blob_pointer = ctypes.POINTER(_DataBlob)
    crypt32.CryptProtectData.argtypes = [blob_pointer, wintypes.LPCWSTR, blob_pointer, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, blob_pointer]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [blob_pointer, ctypes.POINTER(wintypes.LPWSTR), blob_pointer, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, blob_pointer]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    source, source_buffer = _to_blob(value)
    output = _DataBlob()
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(source), "Language School backup passphrase", None, None, None, 1, ctypes.byref(output))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output))
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel32.LocalFree(output.pbData)
        del source_buffer


def protect_secret(password: str) -> str:
    if not password:
        raise ValueError("گذرواژهٔ رمزگذاری خالی است.")
    protected = _dpapi_transform(password.encode("utf-8"), True)
    return base64.b64encode(protected).decode("ascii")


def unprotect_secret(value: str) -> str:
    try:
        protected = base64.b64decode(value, validate=True)
        return _dpapi_transform(protected, False).decode("utf-8")
    except Exception as exc:
        raise RuntimeError("گذرواژهٔ ذخیره‌شده با حساب فعلی ویندوز قابل‌بازیابی نیست؛ رمز را در تنظیمات دوباره ثبت کنید.") from exc
