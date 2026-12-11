"""
ASGI config for core project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

application = get_asgi_application()

# زمان‌بند داخلی بکاپ خودکار (بدون نیاز به باز بودن پنل؛ نوبت‌های ازدست‌رفته را بعد از روشن‌شدن جبران می‌کند)
try:
    from core.backup_scheduler import start as _start_backup_scheduler
    _start_backup_scheduler()
except Exception:  # شروع سرور نباید به‌خاطر زمان‌بند بکاپ متوقف شود
    import logging
    logging.getLogger(__name__).exception('راه‌اندازی زمان‌بند بکاپ ناموفق بود')

