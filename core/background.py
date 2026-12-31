"""کارهای همگام‌سازیِ سنگین در پس‌زمینه، تا باز شدن صفحه منتظرشان نماند."""
import logging
import sys
import threading

from django.db import close_old_connections, connection

logger = logging.getLogger(__name__)
_running = set()
_lock = threading.Lock()


def run_in_background(key, task, *args):
    """اگر همین کار در حال اجرا باشد دوباره شروع نمی‌شود. در تست‌ها هم‌زمان اجرا می‌شود."""
    if 'test' in sys.argv:
        task(*args)
        return
    with _lock:
        if key in _running:
            return
        _running.add(key)

    def work():
        try:
            close_old_connections()
            task(*args)
        except Exception:
            logger.exception('background task %s failed', key)
        finally:
            connection.close()
            with _lock:
                _running.discard(key)

    threading.Thread(target=work, name=f'bg-{key}', daemon=True).start()
