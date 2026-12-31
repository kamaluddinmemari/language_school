from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from class_management.models import DropoutExtractFollowUp, Term
from leads.models import (
    EmployeeFollowupCardState,
    EmployeeFollowupRound,
    NewLead,
    UnregisteredStudent,
)
from leads.views import AutoAssignWaitingListView, EmployeeFollowupCardStateView


class WaitingListDropoutReassignmentTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(
            username='waiting-reassign-admin', password='test-password', role='admin',
            first_name='مدیر', last_name='آزمایش', phone='09120009101',
        )
        self.dropout_owner = User.objects.create_user(
            username='waiting-dropout-owner', password='test-password', role='employee',
            first_name='کارمند', last_name='ریزش',
        )
        self.selected_employee = User.objects.create_user(
            username='waiting-selected-employee', password='test-password', role='employee',
            first_name='کارمند', last_name='انتخابی',
        )
        self.term = Term.objects.create(
            year=1405, term_number=1, start_date=date(2026, 3, 21), end_date=date(2026, 9, 22),
        )
        self.factory = APIRequestFactory()

    def call(self, view, method='GET', path='/', query=None, data=None):
        request = self.factory.get(path, query or {}) if method == 'GET' else self.factory.post(path, data or {}, format='json')
        force_authenticate(request, user=self.admin)
        return view.as_view()(request)

    def test_matches_pair_dropout_owner_and_splits_only_unmatched_pending_leads(self):
        matched = NewLead.objects.create(
            first_name='فرد', last_name='تطبیق', phone='09120009111', national_code='0012345678',
            term=self.term, requested_level='A1', status=NewLead.Status.PENDING,
        )
        unmatched = NewLead.objects.create(
            first_name='فرد', last_name='بی‌تطبیق', phone='09120009112', national_code='0098765432',
            term=self.term, requested_level='A1', status=NewLead.Status.PENDING,
        )
        DropoutExtractFollowUp.objects.create(
            national_code='0012345678', term=self.term, mode='pair', assigned_to=self.dropout_owner,
        )
        lower_table_row = UnregisteredStudent.objects.create(
            first_name='جدول', last_name='پایین', phone='09120009113', class_level='A1',
            term=self.term, assigned_to=self.dropout_owner,
        )

        response = self.call(AutoAssignWaitingListView, method='POST', path='/api/leads/auto-assign-waiting-list/', data={
            'dropout_reassign': True,
            'lead_ids': [matched.pk, unmatched.pk],
            # مالک سابقِ ریزشی عمداً انتخاب نشده؛ تطبیق باید مالکیت او را حفظ کند.
            'employee_ids': [self.selected_employee.pk],
        })

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['scope'], 'upper_waiting_list')
        self.assertEqual(response.data['matched'], 1)
        self.assertEqual(response.data['distributed'], 1)
        matched.refresh_from_db()
        unmatched.refresh_from_db()
        lower_table_row.refresh_from_db()
        self.assertEqual(matched.assigned_to_id, self.dropout_owner.pk)
        self.assertEqual(unmatched.assigned_to_id, self.selected_employee.pk)
        self.assertEqual(lower_table_row.assigned_to_id, self.dropout_owner.pk)


class EmployeeFollowupCardStateCycleTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(
            username='card-state-admin', password='test-password', role='admin',
            first_name='مدیر', last_name='آزمایش', phone='09120009201',
        )
        self.employee = User.objects.create_user(
            username='card-state-employee', password='test-password', role='employee',
            first_name='کارمند', last_name='پیگیری',
        )
        self.term = Term.objects.create(
            year=1405, term_number=2, start_date=date(2026, 10, 1), end_date=date(2027, 3, 20),
        )
        self.factory = APIRequestFactory()

    def post_state(self, action):
        request = self.factory.post('/api/leads/employee-followup-card-state/', {
            'term_id': self.term.pk,
            'followup_type': 'unregistered',
            'employee_id': self.employee.pk,
            'action': action,
        }, format='json')
        force_authenticate(request, user=self.admin)
        return EmployeeFollowupCardStateView.as_view()(request)

    def test_legacy_values_are_repaired_and_card_can_repeat_activate_complete(self):
        state = EmployeeFollowupCardState.objects.create(
            term=self.term, followup_type='unregistered', employee=self.employee, state='activate',
        )
        request = self.factory.get('/api/leads/employee-followup-card-state/', {'term_id': self.term.pk})
        force_authenticate(request, user=self.admin)
        response = EmployeeFollowupCardStateView.as_view()(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['states']['unregistered'][str(self.employee.pk)]['status'], 'active')
        state.refresh_from_db()
        self.assertEqual(state.state, EmployeeFollowupCardState.State.ACTIVE)

        for action, expected in (
            ('complete', EmployeeFollowupCardState.State.COMPLETED),
            ('activate', EmployeeFollowupCardState.State.ACTIVE),
            ('complete', EmployeeFollowupCardState.State.COMPLETED),
            ('activate', EmployeeFollowupCardState.State.ACTIVE),
            ('complete', EmployeeFollowupCardState.State.COMPLETED),
        ):
            result = self.post_state(action)
            self.assertEqual(result.status_code, 200, result.data)
            state.refresh_from_db()
            self.assertEqual(state.state, expected)

        self.assertEqual(EmployeeFollowupRound.objects.filter(
            term=self.term, followup_type='unregistered', employee=self.employee,
        ).count(), 3)
