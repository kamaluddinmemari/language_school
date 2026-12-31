"""ثبت درخواست‌های کند (بدون پارامتر و دادهٔ کاربر) در logs/slow_requests.log."""
import time

from django.conf import settings
from django.utils import timezone

SLOW_SECONDS = 1.5
MAX_BYTES = 512 * 1024


def log_path():
    return settings.BASE_DIR / 'logs' / 'slow_requests.log'


class SlowRequestLogMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        began = time.perf_counter()
        response = self.get_response(request)
        seconds = time.perf_counter() - began
        if seconds >= SLOW_SECONDS:
            try:
                path = log_path()
                path.parent.mkdir(exist_ok=True)
                if path.exists() and path.stat().st_size > MAX_BYTES:
                    path.write_bytes(path.read_bytes()[-MAX_BYTES // 2:])
                with open(path, 'a', encoding='utf-8') as handle:
                    handle.write(f'{timezone.localtime():%Y-%m-%d %H:%M:%S}\t{seconds:.1f}\t{request.method}\t{request.path}\n')
            except OSError:
                pass
        return response
