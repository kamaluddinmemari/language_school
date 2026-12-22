"""تست قواعد آمار جلسه‌ای (بدون دیتابیس): python -m pytest class_management/test_session_stats.py"""
import datetime as dt
import importlib.util
import pathlib
import unittest

_spec = importlib.util.spec_from_file_location('session_stats', pathlib.Path(__file__).with_name('session_stats.py'))
ss = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ss)

START, END = dt.date(2026, 9, 26), dt.date(2026, 11, 13)  # شنبه تا جمعه، هفت هفته


class CalendarTests(unittest.TestCase):
    def test_weekdays(self):
        for group, days in ss.WEEKDAYS.items():
            dates = ss.calendar_for(group, START, END)
            self.assertTrue(dates)
            self.assertTrue(all(d.weekday() in days for d in dates))

    def test_one_day_has_three_sessions_per_date(self):
        dates = ss.calendar_for('thursday', START, END)
        self.assertEqual(len(dates), 15)
        self.assertEqual(len(set(dates)), 5)
        self.assertEqual(dates[0], dates[2])
        self.assertLess(dates[2], dates[3])

    def test_holiday_is_skipped(self):
        first = ss.calendar_for('even', START, END)[0]
        self.assertNotIn(first, ss.calendar_for('even', START, END, [first]))

    def test_groups(self):
        self.assertEqual(ss.group_of('odd'), 'odd')
        self.assertEqual(ss.group_of('friday_evening'), 'friday')
        self.assertEqual(ss.group_of('two_day', ['شنبه', 'دوشنبه']), 'even')
        self.assertEqual(ss.group_of('two_day', ['شنبه', 'یکشنبه']), 'other')


class BucketTests(unittest.TestCase):
    def setUp(self):
        self.dates = ss.calendar_for('even', START, END)

    def test_between_sessions_goes_to_next_session(self):
        day = self.dates[0] + dt.timedelta(days=1)  # بین جلسهٔ ۱ و ۲
        self.assertEqual(ss.bucket_of(day, self.dates, START, START - dt.timedelta(days=3)), 1)

    def test_pre_after_undated(self):
        self.assertEqual(ss.bucket_of(START - dt.timedelta(days=5), self.dates, START), 'pre')
        self.assertEqual(ss.bucket_of(END + dt.timedelta(days=30), self.dates, START), 'after')
        self.assertEqual(ss.bucket_of(None, self.dates, START), 'undated')

    def test_every_person_counted_exactly_once(self):
        calendars = {g: ss.calendar_for(g, START, END) for g in ss.WEEKDAYS}
        people = [{'group': g, 'gender': ['female', 'male', ''][i % 3], 'level': 'A' if i % 2 else 'B',
                   'date': None if i % 17 == 0 else START - dt.timedelta(days=10) + dt.timedelta(days=i)}
                  for i, g in enumerate(list(ss.GROUPS) * 20)]
        cube = ss.aggregate(people, calendars, START, START - dt.timedelta(days=1))

        def count(level):
            return sum(sum(c['pre']) + sum(c['after']) + sum(c['undated']) + sum(map(sum, c['s'])) for c in cube[level].values())

        self.assertEqual(count('*'), len(people))
        self.assertEqual(count('A') + count('B'), len(people))


class PreWindowTests(unittest.TestCase):
    def test_window_before_and_after(self):
        def person(offset):
            return {'group': 'even', 'gender': 'female', 'level': 'A', 'date': START + dt.timedelta(days=offset)}
        cell = ss.aggregate_pre_window([person(-2), person(0), person(6), person(7)], START)['*']['even']
        self.assertEqual(sum(map(sum, cell['days'])), 2)
        self.assertEqual(sum(cell['before']), 1)
        self.assertEqual(ss.aggregate_pre_window([person(0)], None), {'*': {}})


if __name__ == '__main__':
    unittest.main()
