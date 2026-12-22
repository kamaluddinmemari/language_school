"""تست قواعد خالص امتیازدهی (بدون دیتابیس): python -m pytest payroll/test_performance_scoring.py"""
import importlib.util
import pathlib
import unittest

_spec = importlib.util.spec_from_file_location('performance_scoring', pathlib.Path(__file__).with_name('performance_scoring.py'))
ps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ps)

WEIGHTS = dict(attendance_weight=25, leave_weight=10, progress_weight=20, dropout_weight=15,
               unregistered_debtor_weight=15, speed_weight=10, satisfaction_weight=5)


class AttendanceTests(unittest.TestCase):
    def test_full_coverage_is_100(self):
        r = ps.score_attendance(expected_hours=80, covered_hours=80, workdays=10)
        self.assertEqual(r['score'], 100)

    def test_shortfall_and_incomplete_logs(self):
        r = ps.score_attendance(80, 60, 10, incomplete_logs=2)
        self.assertAlmostEqual(r['score'], 75 - 10)

    def test_overtime_does_not_exceed_100(self):
        r = ps.score_attendance(80, 80, 10, incomplete_logs=0)
        self.assertLessEqual(r['score'], 100)

    def test_no_workdays_is_not_applicable(self):
        r = ps.score_attendance(0, 0, 0)
        self.assertFalse(r['applicable'])
        self.assertIsNone(r['score'])

    def test_lateness_penalty(self):
        r = ps.score_attendance(80, 80, 10, late_days=5, present_days=10, late_enabled=True)
        self.assertAlmostEqual(r['score'], 85)


class LeaveTests(unittest.TestCase):
    def test_within_share_is_100(self):
        self.assertEqual(ps.score_leave(1, 13 / 12, 0, 0, 0)['score'], 100)

    def test_excess_days_penalty(self):
        self.assertEqual(ps.score_leave(1, 13 / 12, 2, 0, 0)['score'], 50)

    def test_hourly_over_allowance(self):
        self.assertAlmostEqual(ps.score_leave(0, 1, 0, 3, 2)['score'], 50)


class ProgressTests(unittest.TestCase):
    def test_not_applicable_without_items(self):
        self.assertFalse(ps.score_progress([], [])['applicable'])

    def test_completion_only(self):
        r = ps.score_progress([{'label': 'a', 'total': 10, 'done': 5}], [])
        self.assertEqual(r['score'], 50)

    def test_deadline_mixture(self):
        r = ps.score_progress([{'label': 'a', 'total': 10, 'done': 10}],
                              [{'label': 'x', 'status': 'late', 'days_late': 3, 'percent_done': 100}])
        self.assertAlmostEqual(r['score'], (100 + 70) / 2)

    def test_open_deadline_ignored(self):
        r = ps.score_progress([], [{'label': 'x', 'status': 'open'}])
        self.assertFalse(r['applicable'])

    def test_missed_scales_with_progress(self):
        self.assertAlmostEqual(ps.deadline_item_score('missed', percent_done=50), 30)


class OtherFactorTests(unittest.TestCase):
    def test_dropout(self):
        r = ps.score_dropout(total=10, contacted=8, no_answer=2, recovered=4)
        self.assertAlmostEqual(r['score'], 0.7 * 92 + 0.3 * 40)
        self.assertFalse(ps.score_dropout(0, 0, 0, 0)['applicable'])

    def test_unregistered_debtor(self):
        r = ps.score_unregistered_debtor(10, 10, 10, 0, 0, 0)
        self.assertEqual(r['score'], 100)
        r = ps.score_unregistered_debtor(10, 5, 0, 10, 10, 10)
        self.assertAlmostEqual(r['score'], (0.65 * 50 * 10 + 100 * 10) / 20)

    def test_speed_items(self):
        self.assertEqual(ps.speed_item_score('missed'), 0)
        self.assertAlmostEqual(ps.speed_item_score('done', delay_minutes=120), 50)
        self.assertEqual(ps.speed_item_score('done', elapsed_fraction=0, elapsed_hours=0), 100)
        self.assertEqual(ps.speed_item_score('done', elapsed_fraction=1), 60)
        self.assertEqual(ps.speed_item_score('done', elapsed_hours=1), 100)
        self.assertEqual(ps.speed_item_score('done', elapsed_hours=30), 60)

    def test_speed_aggregate(self):
        r = ps.score_speed([100, 0], 1, 0, 1, 1)
        self.assertEqual(r['score'], 50)
        self.assertFalse(ps.score_speed([], 0, 0, 0, None)['applicable'])

    def test_satisfaction_optional(self):
        self.assertFalse(ps.score_satisfaction(0, False)['applicable'])
        self.assertEqual(ps.score_satisfaction(80, True)['score'], 80)


class TotalTests(unittest.TestCase):
    def _res(self, **scores):
        out = {}
        for key in ps.SCORE_KEYS:
            if key in scores and scores[key] is not None:
                out[key] = {'applicable': True, 'score': scores[key], 'advice': ['x']}
            else:
                out[key] = {'applicable': False, 'score': None, 'advice': []}
        return out

    def test_weights_redistribute_when_factor_missing(self):
        res = self._res(attendance_score=100, leave_score=100, progress_score=50)
        total, eff = ps.weighted_total(res, WEIGHTS)
        # وزن‌ها: ۲۵ + ۱۰ + ۲۰ = ۵۵ → (۲۵*۱۰۰ + ۱۰*۱۰۰ + ۲۰*۵۰) / ۵۵
        self.assertAlmostEqual(total, round((2500 + 1000 + 1000) / 55, 2))
        self.assertAlmostEqual(sum(eff.values()), 100, places=1)

    def test_all_full_is_100(self):
        res = self._res(**{k: 100 for k in ps.SCORE_KEYS})
        self.assertEqual(ps.weighted_total(res, WEIGHTS)[0], 100)

    def test_nothing_applicable_returns_none(self):
        self.assertIsNone(ps.weighted_total(self._res(), WEIGHTS)[0])

    def test_zero_weight_factor_ignored(self):
        res = self._res(attendance_score=100, leave_score=0)
        total, _ = ps.weighted_total(res, {**WEIGHTS, 'leave_weight': 0})
        self.assertEqual(total, 100)

    def test_bonus(self):
        self.assertEqual(ps.bonus_for(89.99, 90, 10), 0)
        self.assertEqual(ps.bonus_for(95, 90, 10), 9.5)
        self.assertEqual(ps.bonus_for(None, 90, 10), 0)

    def test_coaching_orders_by_lost_points(self):
        res = self._res(attendance_score=60, progress_score=95, speed_score=70)
        total, eff = ps.weighted_total(res, WEIGHTS)
        c = ps.build_coaching(res, eff, total, 90)
        self.assertEqual(c['top_priority'], ps.TITLES['attendance_score'])
        self.assertEqual([s['factor'] for s in c['strengths']], ['progress_score'])
        self.assertGreater(c['points_to_threshold'], 0)

    def test_fa_digits(self):
        self.assertEqual(ps.fa(12.5), '۱۲٫۵'.replace('٫', '.'))


if __name__ == '__main__':
    unittest.main()
