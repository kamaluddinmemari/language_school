"""«پاکسازی و افزایش سرعت»: اول بررسی و گزارش، بعد از تأیید مدیر پاک‌سازی.

فقط دادهٔ موقت و بی‌مصرف پاک می‌شود؛ هیچ اطلاعات آموزشی، مالی، پیگیری یا بکاپی دست نمی‌خورد.
"""
import datetime as dt
import tempfile
import time
from pathlib import Path

import jdatetime
from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import connection
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .slow_log import log_path

ALERT_DAYS = 90
TEMP_AGE_SECONDS = 24 * 3600


def _stamp():
    return jdatetime.datetime.fromgregorian(datetime=timezone.localtime().replace(tzinfo=None)).strftime('%Y/%m/%d %H:%M:%S')


def _size(value):
    return f'{value / 1024 / 1024:.1f} مگابایت' if value >= 1024 * 1024 else f'{value / 1024:.0f} کیلوبایت'


def _temp_files():
    """فایل‌های نیمه‌کارهٔ بکاپ که در پوشهٔ موقت سیستم جا مانده‌اند."""
    limit = time.time() - TEMP_AGE_SECONDS
    out = []
    for path in Path(tempfile.gettempdir()).glob('language_school_plain_*.zip.partial'):
        try:
            if path.is_file() and path.stat().st_mtime < limit:
                out.append((path, path.stat().st_size))
        except OSError:
            continue
    return out


def _old_alerts():
    from leads.models import FollowupAlertEvent
    return FollowupAlertEvent.objects.filter(created_at__lt=timezone.now() - dt.timedelta(days=ALERT_DAYS))


def _db_sizes():
    if connection.vendor != 'sqlite':
        return None
    path = Path(str(connection.settings_dict['NAME']))
    with connection.cursor() as cursor:
        cursor.execute('PRAGMA page_size')
        page = cursor.fetchone()[0]
        cursor.execute('PRAGMA freelist_count')
        free = cursor.fetchone()[0] * page
    total = sum(p.stat().st_size for p in (path, Path(f'{path}-wal')) if p.exists())
    return total, free


def _clean_sessions():
    return Session.objects.filter(expire_date__lt=timezone.now()).delete()[0]


def _clean_alerts():
    return _old_alerts().delete()[0]


def _clean_temp():
    removed = 0
    for path, _bytes in _temp_files():
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def scan():
    items = []

    def add(key, title, detail, count):
        items.append({'key': key, 'title': title, 'detail': detail, 'count': count})

    expired = Session.objects.filter(expire_date__lt=timezone.now()).count()
    add('sessions', 'نشست‌های ورودِ منقضی‌شده', f'{expired} رکورد', expired)
    alerts = _old_alerts().count()
    add('alerts', f'هشدارهای صوتیِ قدیمی‌تر از {ALERT_DAYS} روز', f'{alerts} رکورد', alerts)
    temp = _temp_files()
    add('temp', 'فایل‌های نیمه‌کارهٔ بکاپ در پوشهٔ موقت', f'{len(temp)} فایل، {_size(sum(b for _, b in temp))}', len(temp))
    sizes = _db_sizes()
    if sizes:
        add('database', 'بهینه‌سازی دیتابیس (بدون حذف اطلاعات)',
            f'حجم فعلی {_size(sizes[0])}، فضای خالیِ قابل آزادسازی {_size(sizes[1])}', 1)
    return items


def optimize_database():
    before = _db_sizes()[0]
    with connection.cursor() as cursor:
        cursor.execute('ANALYZE')
        cursor.execute('VACUUM')
        cursor.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    return before, _db_sizes()[0]


def slow_requests(days=7):
    """کندترین درخواست‌های چند روز اخیر، به تفکیک آدرس."""
    path = log_path()
    if not path.exists():
        return []
    since = f'{timezone.localtime() - dt.timedelta(days=days):%Y-%m-%d %H:%M:%S}'
    found = {}
    for line in path.read_text(encoding='utf-8', errors='ignore').splitlines():
        parts = line.split('\t')
        if len(parts) != 4 or parts[0] < since:
            continue
        try:
            seconds = float(parts[1])
        except ValueError:
            continue
        row = found.setdefault(f'{parts[2]} {parts[3]}', {'times': 0, 'max': 0.0, 'last': ''})
        row['times'] += 1
        row['max'] = max(row['max'], seconds)
        row['last'] = parts[0]
    return [{'path': key, **value} for key, value in sorted(found.items(), key=lambda kv: -kv[1]['max'])[:10]]


class SystemCleanupView(APIView):
    """GET = بررسی (چیزی پاک نمی‌شود) ؛ POST {keys: [...]} = پاک‌سازیِ موارد تأییدشده."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if getattr(request.user, 'role', None) != 'admin':
            return Response({'error': 'فقط مدیر دسترسی دارد'}, status=403)
        return Response({'scanned_at': _stamp(), 'items': scan(), 'slow': slow_requests()})

    def post(self, request):
        if getattr(request.user, 'role', None) != 'admin':
            return Response({'error': 'فقط مدیر دسترسی دارد'}, status=403)
        keys = request.data.get('keys')
        keys = set(keys) if isinstance(keys, list) else set()
        titles = {item['key']: item['title'] for item in scan()}
        actions = {'sessions': _clean_sessions, 'alerts': _clean_alerts, 'temp': _clean_temp}
        log = []
        # بهینه‌سازی دیتابیس آخر اجرا شود تا فضای رکوردهای حذف‌شده هم آزاد شود
        for key in ('sessions', 'alerts', 'temp', 'database'):
            if key not in keys or key not in titles:
                continue
            try:
                if key == 'database':
                    before, after = optimize_database()
                    result = f'حجم از {_size(before)} به {_size(after)} رسید'
                else:
                    result = f'{actions[key]()} مورد پاک شد'
            except Exception as error:  # مثلاً دیتابیس در همان لحظه مشغول است
                result = f'انجام نشد: {error}'
            log.append(f'{_stamp()} — {titles[key]}: {result}')
        if log:
            try:
                path = settings.BASE_DIR / 'logs' / 'cleanup.log'
                path.parent.mkdir(exist_ok=True)
                user = request.user.get_full_name() or request.user.username
                with open(path, 'a', encoding='utf-8') as handle:
                    handle.write(''.join(f'{line} ({user})\n' for line in log))
            except OSError:
                pass
        return Response({'log': log})
