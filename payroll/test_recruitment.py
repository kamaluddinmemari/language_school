"""تست‌های گزارش جذب/امتیاز کارمندان و حفظ سابقهٔ تماس.

قواعد تأییدشده: کل = ارجاع اولیه (با سابقهٔ ارجاع ثابت می‌ماند)؛ گفتگوی موفق تجمعی
و فقط تماسِ پاسخ‌داده‌شدهٔ خود کارمند؛ جذب زیرمجموعهٔ گفتگوی موفق و همیشه ≤ آن؛
ثبت‌نام بدون گفتگوی موفق جداگانه («self»)؛ ریزشی و ثبت‌نام‌نشدهٔ لیست بالا یک
فهرست‌اند (هر دو ردیف یکسان، در جمع و امتیاز فقط یک‌بار).
"""
import datetime as dt

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from class_management.models import Term
from leads.models import UnregisteredStudent, UnregisteredStudentFollowup
from payroll import recruitment
from payroll.models import FollowupQuotaItem

User = get_user_model()
BASE = dt.date(2026, 12, 1)


def at(day, hour=10):
    return timezone.make_aware(dt.datetime.combine(BASE + dt.timedelta(days=day), dt.time(hour)))


def cat(result, user_id, key):
    emp = next(e for e in result[0] if e['id'] == user_id)
    return next(c for c in emp['categories'] if c['key'] == key), emp


class RecruitmentReportTests(TestCase):
    def setUp(self):
        self.term = Term.objects.create(year=1405, term_number=1,
                                        start_date=BASE, end_date=BASE + dt.timedelta(days=90))
        self.emp = User.objects.create_user(username='emp1', password='x', role='employee')
        self.emp2 = User.objects.create_user(username='emp2', password='x', role='employee')
        self.counter = 0

    def person(self, **kw):
        self.counter += 1
        defaults = dict(first_name='علی', last_name=f'تست{self.counter}',
                        class_level='A1', national_code=f'{self.counter:010d}',
                        phone=f'091200000{self.counter:02d}', term=self.term,
                        assigned_to=self.emp)
        defaults.update(kw)
        return UnregisteredStudent.objects.create(**defaults)

    def call(self, student, when, note='پیگیری شد', by=None):
        f = UnregisteredStudentFollowup.objects.create(
            student=student, followed_up_by=by or self.emp, note=note)
        UnregisteredStudentFollowup.objects.filter(pk=f.pk).update(followed_up_at=when)
        return f

    def test_successful_call_then_registration_counts_as_recruited(self):
        s = self.person()
        self.call(s, at(1))
        s.registered_at = at(3)
        s.save(update_fields=['registered_at', 'status'])
        s.status = UnregisteredStudent.Status.REGISTERED
        s.save(update_fields=['status'])
        c, _ = cat(recruitment.build([self.term]), self.emp.id, 'unregistered')
        self.assertEqual(c['total'], 1)
        self.assertEqual(c['reached'], 1)
        self.assertEqual(c['count'], 1)
        self.assertEqual(c['self'], 0)
        self.assertLessEqual(c['count'], c['reached'])

    def test_no_answer_then_answered_counts_once(self):
        s = self.person()
        self.call(s, at(1), note='جواب نداد')
        self.call(s, at(2))
        s.registered_at = at(4)
        s.status = UnregisteredStudent.Status.REGISTERED
        s.save(update_fields=['registered_at', 'status'])
        c, _ = cat(recruitment.build([self.term]), self.emp.id, 'unregistered')
        self.assertEqual(c['reached'], 1)
        self.assertEqual(c['count'], 1)

    def test_registration_before_call_is_self_not_recruited(self):
        s = self.person()
        s.registered_at = at(1)
        s.status = UnregisteredStudent.Status.REGISTERED
        s.save(update_fields=['registered_at', 'status'])
        self.call(s, at(3))  # تماس بعد از ثبت‌نام: جذب حساب نمی‌شود
        c, _ = cat(recruitment.build([self.term]), self.emp.id, 'unregistered')
        self.assertEqual(c['count'], 0)
        self.assertEqual(c['self'], 1)
        self.assertEqual(c['reached'], 1)  # گفتگوی موفق ثبت شده ولی جذب نشده

    def test_registration_without_any_call_is_self(self):
        s = self.person()
        s.registered_at = at(1)
        s.status = UnregisteredStudent.Status.REGISTERED
        s.save(update_fields=['registered_at', 'status'])
        c, _ = cat(recruitment.build([self.term]), self.emp.id, 'unregistered')
        self.assertEqual(c['reached'], 0)
        self.assertEqual(c['count'], 0)
        self.assertEqual(c['self'], 1)
        self.assertEqual(c['total'], 1)

    def test_not_coming_without_successful_call_not_reached(self):
        s = self.person(not_coming=True)
        c, _ = cat(recruitment.build([self.term]), self.emp.id, 'unregistered')
        self.assertEqual(c['total'], 1)
        self.assertEqual(c['reached'], 0)
        self.assertEqual(c['count'], 0)

    def test_successful_call_not_erased_by_later_no_answer(self):
        s = self.person()
        self.call(s, at(1))
        self.call(s, at(2), note='پاسخگو نبود')
        s.no_answer = True
        s.save(update_fields=['no_answer'])
        c, _ = cat(recruitment.build([self.term]), self.emp.id, 'unregistered')
        self.assertEqual(c['reached'], 1)

    def test_other_employee_call_not_credited_to_owner(self):
        s = self.person()
        self.call(s, at(1), by=self.emp2)
        s.registered_at = at(3)
        s.status = UnregisteredStudent.Status.REGISTERED
        s.save(update_fields=['registered_at', 'status'])
        mine, _ = cat(recruitment.build([self.term]), self.emp.id, 'unregistered')
        other, _ = cat(recruitment.build([self.term]), self.emp2.id, 'unregistered')
        self.assertEqual(mine['reached'], 0)
        self.assertEqual(mine['count'], 0)
        self.assertEqual(other['count'], 0)  # تماس‌گیرنده مالک فهرست نیست → جذب او هم نیست

    def test_total_survives_unassign_via_history(self):
        s = self.person()
        FollowupQuotaItem.objects.create(user=self.emp, term=self.term, kind='unregistered',
                                         item_id=s.pk, assigned_on=BASE)
        s.assigned_to = None
        s.save(update_fields=['assigned_to'])
        c, _ = cat(recruitment.build([self.term]), self.emp.id, 'unregistered')
        self.assertGreaterEqual(c['total'], 1)

    def test_pair_rows_identical_and_counted_once(self):
        s = self.person()
        self.call(s, at(1))
        s.registered_at = at(3)
        s.status = UnregisteredStudent.Status.REGISTERED
        s.save(update_fields=['registered_at', 'status'])
        result = recruitment.build([self.term])
        d, emp = cat(result, self.emp.id, 'dropout')
        u, _ = cat(result, self.emp.id, 'unregistered')
        for field in ('total', 'reached', 'count', 'percent'):
            self.assertEqual(d[field], u[field], field)
        self.assertEqual(emp['count'], d['count'])  # فقط یک‌بار در جمع کل
        self.assertEqual(emp['score'], d['score'])  # فقط یک‌بار در امتیاز کل (دسته‌های دیگر صفرند)
        self.assertLessEqual(d['count'], d['reached'])


class FollowupSyncAnsweredTests(TestCase):
    """sync: تماس موفقِ ثبت‌نام‌نشده در ریزشی هم answered_at می‌گیرد و پاک نمی‌شود."""

    def setUp(self):
        from class_management.models import DropoutExtractList
        self.term = Term.objects.create(year=1405, term_number=2,
                                        start_date=BASE, end_date=BASE + dt.timedelta(days=90))
        self.emp = User.objects.create_user(username='sync-emp', password='x', role='employee')
        self.saved = DropoutExtractList.objects.create(
            term=self.term, mode='pair', name='لیست تست',
            rows=[{'key': '0012345678', 'first_name': 'رضا', 'last_name': 'رضایی',
                   'national_code': '0012345678', 'phone': '09121111111'}])
        self.student = UnregisteredStudent.objects.create(
            first_name='رضا', last_name='رضایی', class_level='A1', national_code='0012345678',
            phone='09121111111', term=self.term, assigned_to=self.emp)

    def test_answered_sync_sets_dropout_answered_and_survives_no_answer(self):
        from class_management.models import DropoutExtractFollowUp
        from leads.followup_sync import sync_from_unregistered
        self.student.contacted, self.student.no_answer = True, False
        sync_from_unregistered(self.student, self.emp)
        item = DropoutExtractFollowUp.objects.get(term=self.term, national_code='0012345678')
        self.assertIsNotNone(item.answered_at)
        self.assertEqual(item.answered_by_id, self.emp.id)
        first_answered = item.answered_at
        # تماس ناموفق بعدی answered_at را پاک نمی‌کند
        self.student.no_answer = True
        sync_from_unregistered(self.student, self.emp)
        item.refresh_from_db()
        self.assertEqual(item.answered_at, first_answered)
        self.assertEqual(item.answered_by_id, self.emp.id)
