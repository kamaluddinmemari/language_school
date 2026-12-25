import datetime as dt
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
import jdatetime

from .models import LeaveBalance, LeaveRequest, MonthlyPayroll, SalaryProfile, daily_leave_usage_by_month
from . import quota


class ExcessMorningLeavePayrollTests(TestCase):
    def setUp(self):
        self.year = 1405
        self.month = 1
        self.user = get_user_model().objects.create_user(
            username='excess-morning-leave-test', password='test-password'
        )
        SalaryProfile.objects.create(
            work_year=self.year,
            base_salary=22_000_000,
            morning_leave_hours=3,
            evening_leave_hours=5,
        )
        self.balance = LeaveBalance.objects.create(
            user=self.user, jalali_year=self.year, annual_days=0
        )
        for day in (2, 3, 4):
            LeaveRequest.objects.create(
                user=self.user,
                leave_type=LeaveRequest.LeaveType.DAILY,
                leave_shift=LeaveRequest.LeaveShift.MORNING,
                start_date=jdatetime.date(self.year, self.month, day).togregorian(),
                status=LeaveRequest.Status.APPROVED,
            )

    def test_three_excess_morning_days_are_nine_hours(self):
        shortfall = self.balance.monthly_leave_shortfall[0]
        self.assertEqual(shortfall['days'], 3)
        self.assertEqual(shortfall['morning_hours'], 9)
        self.assertEqual(shortfall['hours'], 9)
        self.assertGreater(shortfall['deduction'], 0)

    def test_daily_leave_uses_annual_13_day_quota_not_monthly_allowance(self):
        self.user.leave_requests.all().delete()
        self.balance.annual_days = 13
        self.balance.monthly_hourly_allowance = 2
        self.balance.save()

        # Twelve leave days in an earlier month plus three in Aban means two
        # excess days; the unrelated monthly hourly allowance (2 hours) is ignored.
        for day in range(1, 13):
            LeaveRequest.objects.create(
                user=self.user,
                leave_type=LeaveRequest.LeaveType.DAILY,
                leave_shift=LeaveRequest.LeaveShift.MORNING,
                start_date=jdatetime.date(self.year, 1, day).togregorian(),
                status=LeaveRequest.Status.APPROVED,
            )
        for day in (1, 2, 3):
            LeaveRequest.objects.create(
                user=self.user,
                leave_type=LeaveRequest.LeaveType.DAILY,
                leave_shift=LeaveRequest.LeaveShift.MORNING,
                start_date=jdatetime.date(self.year, 8, day).togregorian(),
                status=LeaveRequest.Status.APPROVED,
            )

        shortfall = self.balance.monthly_leave_shortfall
        self.assertEqual(len(shortfall), 1)
        self.assertEqual(shortfall[0]['jalali_month'], 8)
        self.assertEqual(shortfall[0]['days'], 2)
        self.assertEqual(shortfall[0]['hours'], 6)

    def test_missing_balance_uses_default_annual_quota_of_13_days(self):
        self.balance.delete()
        self.user.leave_requests.all().delete()
        for day in range(1, 15):
            LeaveRequest.objects.create(
                user=self.user,
                leave_type=LeaveRequest.LeaveType.DAILY,
                leave_shift=LeaveRequest.LeaveShift.MORNING,
                start_date=jdatetime.date(self.year, 1, day).togregorian(),
                status=LeaveRequest.Status.APPROVED,
            )

        usage = daily_leave_usage_by_month(self.user, self.year)[1]
        self.assertEqual(usage['excess_days'], 1)
        self.assertEqual(usage['excess_hours'], 3)

    def test_excess_evening_leave_uses_five_configured_hours_per_day(self):
        for day in (5, 6):
            LeaveRequest.objects.create(
                user=self.user,
                leave_type=LeaveRequest.LeaveType.DAILY,
                leave_shift=LeaveRequest.LeaveShift.EVENING,
                start_date=jdatetime.date(self.year, self.month, day).togregorian(),
                status=LeaveRequest.Status.APPROVED,
            )
        shortfall = self.balance.monthly_leave_shortfall[0]
        self.assertEqual(shortfall['morning_hours'], 9)
        self.assertEqual(shortfall['evening_hours'], 10)
        self.assertEqual(shortfall['hours'], 19)

    def test_mixed_excess_leave_uses_three_morning_and_five_evening_hours(self):
        LeaveRequest.objects.create(
            user=self.user,
            leave_type=LeaveRequest.LeaveType.DAILY,
            leave_shift=LeaveRequest.LeaveShift.MIXED,
            start_date=jdatetime.date(self.year, self.month, 7).togregorian(),
            end_date=jdatetime.date(self.year, self.month, 8).togregorian(),
            morning_days=1,
            evening_days=1,
            status=LeaveRequest.Status.APPROVED,
        )
        shortfall = self.balance.monthly_leave_shortfall[0]
        self.assertEqual(shortfall['morning_hours'], 3)
        self.assertEqual(shortfall['evening_hours'], 5)
        self.assertEqual(shortfall['hours'], 8)

    def test_excess_leave_deduction_is_hourly_and_included_once_in_payslip(self):
        payroll = MonthlyPayroll.objects.create(
            user=self.user, jalali_year=self.year, jalali_month=self.month,
            worked_hours=0,
        )
        expected_deduction = round(payroll.hourly_wage * 9)
        self.assertEqual(payroll.excess_daily_leave_hours_this_month, 9)
        self.assertEqual(payroll.automatic_shortfall_hours, 9)
        self.assertEqual(payroll.excess_daily_leave_deduction_this_month, expected_deduction)
        self.assertEqual(payroll.undertime_deduction, expected_deduction)
        self.assertEqual(payroll.monthly_work_adjustment_deduction, expected_deduction)
        self.assertEqual(payroll.total_deductions, expected_deduction)
        # Excess leave is first paid as credited hours and then deducted once,
        # so it cannot create a duplicate charge or an unearned net payment.
        self.assertEqual(payroll.net_pay, 0)


class FollowupQuotaScoringTests(SimpleTestCase):
    def test_today_is_scored_in_current_daily_weekly_and_monthly_periods(self):
        today = dt.date(2026, 12, 24)
        periods = (
            ('روزانه', today, today),
            ('هفتگی', today - dt.timedelta(days=5), today + dt.timedelta(days=1)),
            ('ماهانه', today.replace(day=1), today + dt.timedelta(days=7)),
        )
        item = SimpleNamespace(kind='waiting-list', assigned_on=today - dt.timedelta(days=6))
        line = {
            'date': today, 'kind': 'waiting-list', 'shift': 'صبح', 'hours': 3,
            'total': 8, 'remaining': 5, 'quota': 4, 'done': 3,
            'deadline': today + dt.timedelta(days=7),
        }

        for label, start, end in periods:
            with self.subTest(period=label), \
                    patch('payroll.quota.sync_items', return_value=[item]), \
                    patch('payroll.quota._windows', return_value={'waiting-list': (start, end)}), \
                    patch('payroll.quota._paused', return_value={}), \
                    patch('payroll.quota.Shifts', return_value=object()), \
                    patch('payroll.quota.plan', return_value=[line]):
                result = quota.collect(SimpleNamespace(id=1), object(), start, end, object(), today)

            progress = result['progress']
            self.assertTrue(progress['applicable'])
            self.assertEqual(progress['metrics']['quota_total'], 4)
            self.assertEqual(progress['metrics']['quota_done'], 3)
            self.assertEqual(progress['score'], 75)
            self.assertEqual(progress['metrics']['report'][0]['date'], today.isoformat())

    def test_same_weekday_shift_overrides_the_employee_wide_fallback(self):
        day = dt.date(2026, 12, 23)  # چهارشنبه
        shifts = quota.Shifts.__new__(quota.Shifts)
        shifts.off = set()
        shifts.holidays = set()
        shifts.seen = {}
        shifts.usual_by_weekday = {day.weekday(): frozenset({'e'})}
        shifts.usual = frozenset({'m'})
        shifts.leave = {}

        hours, label = shifts.info(day)

        self.assertEqual(hours, quota.EVENING_HOURS)
        self.assertIn('شیفت عصر', label)
        self.assertIn('همین روز هفته', label)
