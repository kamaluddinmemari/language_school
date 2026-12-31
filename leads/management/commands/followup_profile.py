"""اندازه‌گیری کندیِ صفحهٔ پیگیری روی دادهٔ واقعی:  python manage.py followup_profile

هر درخواستِ صفحه جداگانه اجرا می‌شود و زمان، تعداد کوئری و کندترین تابع‌ها در followup_profile.txt نوشته می‌شود.
در گزارش نام و شمارهٔ افراد نوشته نمی‌شود (کوئری‌ها بدون مقدارند).
"""
import cProfile
import pstats
import re
import time
from collections import defaultdict

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = 'زمان‌سنجی درخواست‌های صفحهٔ پیگیری موارد توسط کارمندان'

    def add_arguments(self, parser):
        parser.add_argument('--term', type=int, help='شناسهٔ ترم (پیش‌فرض: ترم جاری)')

    def handle(self, *args, **options):
        from rest_framework.test import APIClient
        from accounts.models import User
        from class_management.models import get_current_term

        admin = User.objects.filter(role='admin', is_active=True).order_by('pk').first()
        if not admin:
            self.stderr.write('کاربر مدیر پیدا نشد')
            return
        term_id = options.get('term') or getattr(get_current_term(), 'pk', None)
        client = APIClient()
        client.force_authenticate(admin)
        lines = []

        def say(text):
            self.stdout.write(text)
            lines.append(text)

        staff = client.get('/api/leads/followup-staff/', HTTP_HOST='localhost')
        ids = [str(p['id']) for p in (staff.json() if staff.status_code == 200 else [])]
        say(f'database: {connection.vendor}   term: {term_id}   staff: {len(ids)}')
        self._counts(say)

        one = ids[0] if ids else ''
        urls = [
            f'/api/leads/employee-followup-progress/?employee_ids={",".join(ids)}&term_id={term_id}',
            f'/api/leads/employee-followup-progress/?employee_id={one}&term_id={term_id}',
            f'/api/leads/employee-followup-round/?term_id={term_id}',
            f'/api/employee-performance/today-quota/?term_id={term_id}',
            f'/api/employee-performance/today-quota/?term_id={term_id}&employee_id={one}',
            f'/api/leads/followup-outcomes/?term_id={term_id}',
            '/api/level-tests/?pulse=1',
        ]
        for url in urls:
            cache.clear()
            self._measure(client, url, say)

        path = settings.BASE_DIR / 'followup_profile.txt' if hasattr(settings.BASE_DIR, 'joinpath') else 'followup_profile.txt'
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('\n'.join(lines))
        self.stdout.write(f'\nSaved: {path}')

    def _counts(self, say):
        from django.apps import apps
        names = ('leads.NewLead', 'leads.UnregisteredStudent', 'leads.Debtor', 'class_management.DropoutExtractList',
                 'class_management.DropoutExtractFollowUp', 'class_management.ClassSurveyResponse',
                 'class_management.ClassSlotEnrollment', 'class_management.WeakStudent', 'level_tests.LevelTest',
                 'payroll.FollowupQuotaItem')
        parts = []
        for name in names:
            try:
                parts.append(f'{name.split(".")[1]}={apps.get_model(name).objects.count()}')
            except Exception as error:  # جدول ساخته نشده (migrate نشده) هم مهم است
                parts.append(f'{name.split(".")[1]}=ERROR({type(error).__name__})')
        say('rows: ' + '  '.join(parts))

    def _measure(self, client, url, say):
        queries = defaultdict(lambda: [0, 0.0])

        def record(execute, sql, params, many, context):
            began = time.perf_counter()
            try:
                return execute(sql, params, many, context)
            finally:
                entry = queries[re.sub(r'IN \([%s, ]+\)', 'IN (...)', sql)]
                entry[0] += 1
                entry[1] += time.perf_counter() - began

        profile = cProfile.Profile()
        began = time.perf_counter()
        status = 'ERROR'
        try:
            with connection.execute_wrapper(record):
                profile.enable()
                try:
                    status = client.get(url, HTTP_HOST='localhost').status_code
                finally:
                    profile.disable()
        except Exception as error:
            status = f'{type(error).__name__}: {error}'
        seconds = time.perf_counter() - began
        count = sum(v[0] for v in queries.values())
        sql_seconds = sum(v[1] for v in queries.values())
        say(f'\n=== {url}\nstatus={status}  time={seconds:.2f}s  queries={count}  sql={sql_seconds:.2f}s')

        base = str(settings.BASE_DIR)
        rows = []
        for (filename, line, func), (_cc, calls, own, total, _callers) in pstats.Stats(profile).stats.items():
            if filename.startswith(base) and 'site-packages' not in filename and 'followup_profile' not in filename:
                rows.append((total, own, calls, f'{filename[len(base):]}:{line} {func}'))
        for total, own, calls, where in sorted(rows, reverse=True)[:15]:
            say(f'  {total:8.2f}s own={own:6.2f}s calls={calls:<7} {where}')
        for sql, (times, spent) in sorted(queries.items(), key=lambda kv: -kv[1][0])[:4]:
            say(f'  SQL x{times} ({spent:.2f}s): {sql[sql.find(" FROM ") + 1:][:220] if " FROM " in sql else sql[:220]}')
