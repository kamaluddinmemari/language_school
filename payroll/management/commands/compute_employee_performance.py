import datetime as dt

from django.core.management.base import BaseCommand
from django.utils import timezone

from payroll import performance_engine as engine
from payroll.models import EmployeePerformanceRecord


class Command(BaseCommand):
    help = 'امتیاز عملکرد کارکنان را محاسبه و دوره‌های تمام‌شده را قفل می‌کند. پیشنهاد: هر شب ساعت ۰۰:۱۰ اجرا شود.'

    def add_arguments(self, parser):
        parser.add_argument('--months', type=int, default=3, help='تعداد ماه‌های تمام‌شدهٔ اخیر برای ساخت/نهایی‌سازی')
        parser.add_argument('--recalculate-final', action='store_true', help='رکوردهای قفل‌شده را هم دوباره محاسبه کن')

    def handle(self, *args, **options):
        today = timezone.localdate()
        count = 0
        for user in engine.staff_users():
            engine.refresh_user(user, today=today, finalize_months=options['months'])
            # دیروز را قطعی کن (حتی اگر کسی صفحه را باز نکرده باشد)
            yesterday = today - dt.timedelta(days=1)
            engine.refresh_record(user, 'daily', yesterday, yesterday)
            if options['recalculate_final']:
                for record in EmployeePerformanceRecord.objects.filter(user=user, source='auto', is_final=True):
                    engine.refresh_record(user, record.period_type, record.period_start, record.period_end, force=True)
            count += 1
        self.stdout.write(self.style.SUCCESS(f'امتیاز {count} کارمند محاسبه شد.'))
