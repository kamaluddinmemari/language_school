"""تست شمارندهٔ قرمز دکمهٔ صفحهٔ اصلی: موارد فعال واقعی، نه فقط داخل بازهٔ موعد."""
import datetime as dt

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from class_management.models import Term
from leads.followup_auto import active_followup_count, due_followups
from leads.models import EmployeeFollowupDeadlineRule, EmployeeFollowupPause, EmployeeFollowupRound, UnregisteredStudent
from leads.views import EmployeeFollowupActiveView

User = get_user_model()
BASE = dt.date(2026, 12, 1)


def at(day, hour=10):
    return timezone.make_aware(dt.datetime.combine(BASE + dt.timedelta(days=day), dt.time(hour)))


class FollowupActiveCountTests(TestCase):
    def setUp(self):
        self.term = Term.objects.create(year=1405, term_number=3,
                                        start_date=BASE, end_date=BASE + dt.timedelta(days=90))
        self.emp = User.objects.create_user(username='active-emp', password='x', role='employee',
                                            first_name='کارمند', last_name='فعال')
        self.other = User.objects.create_user(username='active-other', password='x', role='employee',
                                              first_name='کارمند', last_name='دیگر')
        self.admin = User.objects.create_user(username='active-admin', password='x', role='admin',
                                              first_name='مدیر', last_name='آزمایش')
        self.n = 0

    def student(self, **kw):
        self.n += 1
        defaults = dict(first_name='تست', last_name=f'فعال{self.n}', class_level='A1',
                        national_code=f'{2000000000 + self.n}', phone=f'091300000{self.n:02d}',
                        term=self.term, assigned_to=self.emp)
        defaults.update(kw)
        return UnregisteredStudent.objects.create(**defaults)

    def rule(self, ftype='unregistered', start_day=1, end_day=3, enabled=True):
        return EmployeeFollowupDeadlineRule.objects.create(
            term=self.term, followup_type=ftype, enabled=enabled, mode='date',
            deadline_date=BASE + dt.timedelta(days=start_day),
            deadline_end_date=BASE + dt.timedelta(days=end_day),
            deadline_time=dt.time(0, 0), deadline_end_time=dt.time(23, 59))

    def get(self, user):
        factory = APIRequestFactory()
        request = factory.get('/api/leads/employee-followup-active/')
        force_authenticate(request, user=user)
        return EmployeeFollowupActiveView.as_view()(request).data

    def test_overdue_unfinished_still_counts(self):
        # موعد گذشته و هنوز داخل بازه نیست، ولی ردیفِ انجام‌نشده باقی است → شمارنده روشن می‌ماند
        self.rule(start_day=1, end_day=2)
        self.student()
        now = at(20)
        self.assertEqual(due_followups(now), [])
        count, pairs = active_followup_count(self.emp)
        self.assertGreaterEqual(count, 1)
        self.assertIn((self.term.id, 'unregistered'), pairs)

    def test_assigned_rows_without_deadline_count_for_owner_only(self):
        # ارجاع دستی بدون ددلاین فعال هم برای صاحبش شمارنده می‌سازد، برای دیگری نه
        self.student()
        self.assertIn((self.term.id, 'unregistered'), active_followup_count(self.emp)[1])
        self.assertNotIn((self.term.id, 'unregistered'), active_followup_count(self.other)[1])

    def test_finished_or_paused_or_completed_rows_do_not_count(self):
        self.rule(start_day=1, end_day=30)
        self.student(contacted=True)  # انجام‌شده
        EmployeeFollowupRound.objects.create(term=self.term, followup_type='unregistered', employee=self.emp)
        self.assertNotIn((self.term.id, 'unregistered'), active_followup_count(self.emp)[1])

        EmployeeFollowupRound.objects.filter(term=self.term, followup_type='unregistered', employee=self.emp).delete()
        self.student()
        EmployeeFollowupPause.objects.create(term=self.term, followup_type='unregistered', paused_by=self.admin)
        self.assertNotIn((self.term.id, 'unregistered'), active_followup_count(self.emp)[1])

    def test_view_returns_count_for_dashboard_badge(self):
        self.rule(start_day=1, end_day=2)
        self.student()
        data = self.get(self.emp)
        self.assertGreaterEqual(data['count'], 1)
        self.assertTrue(any(i['followup_type'] == 'unregistered' for i in data['items']))
        admin_data = self.get(self.admin)
        self.assertGreaterEqual(admin_data['count'], 1)
