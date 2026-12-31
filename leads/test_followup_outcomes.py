"""تست شمارنده‌های زندهٔ بالای صفحهٔ کارمند: سبز / پاسخ نداده / اصلاً نمی‌آید."""
import datetime as dt

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from class_management.models import DropoutExtractFollowUp, Term, TermWithdrawal
from leads.followup_outcomes import FollowupOutcomesView
from leads.models import UnregisteredStudent
from leads.views import _unregistered_followup_qs

User = get_user_model()
BASE = dt.date(2026, 12, 1)


def at(day, hour=10):
    return timezone.make_aware(dt.datetime.combine(BASE + dt.timedelta(days=day), dt.time(hour)))


class FollowupOutcomesCountsTests(TestCase):
    def setUp(self):
        self.term = Term.objects.create(year=1405, term_number=3,
                                        start_date=BASE, end_date=BASE + dt.timedelta(days=90))
        self.emp = User.objects.create_user(username='cnt-emp', password='x', role='employee')
        self.other = User.objects.create_user(username='cnt-other', password='x', role='employee')
        self.admin = User.objects.create_user(username='cnt-admin', password='x', role='admin')
        self.n = 0

    def student(self, **kw):
        self.n += 1
        defaults = dict(first_name='تست', last_name=f'شمارنده{self.n}', class_level='A1',
                        national_code=f'{1000000000 + self.n}', phone=f'091200000{self.n:02d}',
                        term=self.term, assigned_to=self.emp)
        defaults.update(kw)
        return UnregisteredStudent.objects.create(**defaults)

    def get(self, **params):
        factory = APIRequestFactory()
        request = factory.get('/api/leads/followup-outcomes/', params)
        force_authenticate(request, user=self.admin)
        return FollowupOutcomesView.as_view()(request).data

    def test_counts_green_no_answer_not_coming_for_employee(self):
        self.student(contacted=True, no_answer=False)          # سبز
        self.student(no_answer=True)                            # پاسخ نداده
        self.student(not_coming=True)                           # اصلاً نمی‌آید
        self.student()                                          # بدون تماس: هیچ‌کدام
        self.student(contacted=True, no_answer=False, assigned_to=self.other)  # مال دیگری
        data = self.get(kinds='unregistered', employee_id=self.emp.pk, term_id=self.term.pk)
        self.assertEqual(data['counts'], {'answered': 1, 'no_answer': 1, 'not_coming': 1})
        # جمع کل همهٔ کارمندان جدا می‌ماند
        self.assertEqual(data['totals']['answered'], 2)

    def test_not_coming_without_answered_is_red_not_green(self):
        s = self.student(not_coming=True)
        DropoutExtractFollowUp.objects.create(
            national_code=s.national_code, term=self.term, mode='pair',
            assigned_to=self.emp, not_coming=True)
        data = self.get(kinds='consecutive-dropouts', employee_id=self.emp.pk, term_id=self.term.pk)
        self.assertEqual(data['counts']['not_coming'], 1)
        self.assertEqual(data['counts']['answered'], 0)

    def test_latest_no_answer_dropout_is_counted_as_no_answer(self):
        # تماس بی‌پاسخِ جدیدتر باید وضعیت فعلی را تعیین کند، حتی اگر قبلاً تماس موفقی بوده است
        item = DropoutExtractFollowUp.objects.create(
            national_code='0098765432', term=self.term, mode='pair',
            assigned_to=self.emp, contacted=True, no_answer=True,
            contacted_at=at(2), answered_at=at(1), answered_by=self.emp)
        data = self.get(kinds='consecutive-dropouts', employee_id=self.emp.pk, term_id=self.term.pk)
        self.assertEqual(data['counts']['answered'], 0)
        self.assertEqual(data['counts']['no_answer'], 1)
        self.assertEqual(item.answered_by_id, self.emp.id)

    def test_refunded_unregistered_student_is_excluded_from_employee_progress(self):
        code = '1234567890'
        refunded = self.student(national_code=code, contacted=True)
        learner = User.objects.create_user(
            username='refund-learner', password='x', role='student',
            national_code=code, phone='09120000099',
        )
        TermWithdrawal.objects.create(
            student=learner, term=self.term, reason=TermWithdrawal.Reason.REFUND,
        )
        active = self.student()

        progress_rows = _unregistered_followup_qs(
            self.term.pk, {'assigned_to_id': self.emp.pk},
        )

        self.assertEqual(set(progress_rows.values_list('pk', flat=True)), {active.pk})
        refunded.refresh_from_db()
        self.assertTrue(refunded.contacted)  # ثبت واقعی تماس پاک یا بازنویسی نمی‌شود
