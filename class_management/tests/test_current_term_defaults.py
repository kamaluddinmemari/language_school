from datetime import date

from django.test import TestCase

from ..models import Term, TermSetting, get_current_term, get_latest_term_for_pre_registration


class CurrentTermDefaultTests(TestCase):
    def setUp(self):
        self.current = Term.objects.create(
            year=1405, term_number=1, start_date=date(2026, 3, 21),
            end_date=date(2026, 6, 20),
        )
        self.upcoming = Term.objects.create(
            year=1405, term_number=2, start_date=date(2026, 6, 21),
            end_date=date(2026, 9, 21), pre_registration_start=date(2026, 6, 1),
        )

    def test_current_term_does_not_advance_at_preregistration(self):
        self.assertEqual(get_current_term(date(2026, 6, 10)), self.current)
        self.assertEqual(get_latest_term_for_pre_registration(date(2026, 6, 10)), self.upcoming)

    def test_current_term_ignores_force_latest_before_start_date(self):
        TermSetting.objects.create(force_latest_term=True)
        self.assertEqual(get_current_term(date(2026, 6, 10)), self.current)

    def test_current_term_advances_on_actual_start_date(self):
        self.assertEqual(get_current_term(date(2026, 6, 21)), self.upcoming)

    def test_when_no_term_has_started_earliest_upcoming_term_is_fallback(self):
        self.assertEqual(get_current_term(date(2026, 1, 1)), self.current)
