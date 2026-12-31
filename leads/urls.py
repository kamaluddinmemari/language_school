from django.urls import path
from .views import (
    EmployeeFollowupActiveView,
    PersonFinanceStatusView,
    WaitingListFollowupSettingView, UnregisteredFollowupStatusFilterView, NewLeadListView, NewLeadTermStatsView, NewLeadDetailView, NewLeadActionView, NewLeadRegisterView, NewLeadRegisterOptionsView,
    UnregisteredStudentListView, UnregisteredStudentDetailView, WaitingTransferView, ClearFollowupLabelsView,
    UnregisteredStudentFollowupView, UnregisteredStudentRegisterView, UnregisteredStudentRegisterOptionsView, UnregisteredStudentStatsView,
    DropoutStudentListView, DropoutStudentFollowupView,
    DebtorListView, DebtorDetailView, DebtorFollowupView, DebtorSettleView, DebtorRegisterView, DebtorRegisterOptionsView, DebtorStatsView,
    DiscountedPersonListView, DiscountedPersonDetailView, FollowupStaffListView, AutoAssignWaitingListView, EmployeeFollowupDeadlineView,
    EmployeeFollowupTermListView, EmployeeFollowupProgressView, EmployeeFollowupRoundView, EmployeeFollowupPauseView, EmployeeFollowupArchiveView,
    UnregisteredMoveOptionsView, UnregisteredMoveView,
    StudentStatusRegisterOptionsView, StudentStatusRegisterView,
)
from .level_test_followup import LevelTestFollowupView
from .followup_outcomes import FollowupOutcomesView
from .deadline_bulk import FollowupDeadlineBulkView, FollowupTitleView
from .followup_workload import FollowupWorkloadView

from .call_audit import CallAuditView
from .note_required import FollowupNoteSettingView

urlpatterns = [
    path('leads/level-test-followups/', LevelTestFollowupView.as_view(), name='level-test-followups'),
    path('leads/students/<int:student_id>/register-options/', StudentStatusRegisterOptionsView.as_view(), name='student_status_register_options'),
    path('leads/students/<int:student_id>/register/', StudentStatusRegisterView.as_view(), name='student_status_register'),
    path('leads/new-lead-register/<int:pk>/', NewLeadRegisterView.as_view(), name='new_lead_register'),
    path('leads/new-lead-register-options/<int:pk>/', NewLeadRegisterOptionsView.as_view(), name='new_lead_register_options'),
    path('leads/new-leads/', NewLeadListView.as_view(), name='new_lead_list'),
    path('leads/followup-outcomes/', FollowupOutcomesView.as_view(), name='followup_outcomes'),
    path('leads/waiting-list-followup-setting/', WaitingListFollowupSettingView.as_view(), name='waiting_list_followup_setting'),
    path('leads/unregistered-followup-status-filter/', UnregisteredFollowupStatusFilterView.as_view(), name='unregistered_followup_status_filter'),
    path('leads/new-leads-term-stats/', NewLeadTermStatsView.as_view(), name='new_lead_term_stats'),
    path('leads/new-leads/<int:pk>/', NewLeadDetailView.as_view(), name='new_lead_detail'),
    path('leads/new-leads/<int:pk>/<str:action>/', NewLeadActionView.as_view(), name='new_lead_action'),

    path('leads/unregistered-students/from-waiting/', WaitingTransferView.as_view(), name='unregistered_from_waiting'),
    path('leads/followup-labels/clear/', ClearFollowupLabelsView.as_view(), name='followup_labels_clear'),
    path('leads/unregistered-students/', UnregisteredStudentListView.as_view(), name='unregistered_student_list'),
    path('leads/unregistered-students/<int:pk>/', UnregisteredStudentDetailView.as_view(), name='unregistered_student_detail'),
    path('leads/unregistered-students/<int:pk>/followup/', UnregisteredStudentFollowupView.as_view(), name='unregistered_student_followup'),
    path('leads/unregistered-students/<int:pk>/register/', UnregisteredStudentRegisterView.as_view(), name='unregistered_student_register'),
    path('leads/unregistered-students/<int:pk>/register-options/', UnregisteredStudentRegisterOptionsView.as_view(), name='unregistered_student_register_options'),
    path('leads/unregistered-students/<int:pk>/move-options/', UnregisteredMoveOptionsView.as_view(), name='unregistered_student_move_options'),
    path('leads/unregistered-students/<int:pk>/move/', UnregisteredMoveView.as_view(), name='unregistered_student_move'),
    path('leads/unregistered-students/stats/', UnregisteredStudentStatsView.as_view(), name='unregistered_student_stats'),
    path('leads/dropout-students/', DropoutStudentListView.as_view(), name='dropout_student_list'),
    path('leads/dropout-students/<int:student_id>/followup/', DropoutStudentFollowupView.as_view(), name='dropout_student_followup'),

    path('leads/person-finance-status/', PersonFinanceStatusView.as_view(), name='person_finance_status'),
    path('leads/debtors/', DebtorListView.as_view(), name='debtor_list'),
    path('leads/debtors/<int:pk>/', DebtorDetailView.as_view(), name='debtor_detail'),
    path('leads/debtors/<int:pk>/followup/', DebtorFollowupView.as_view(), name='debtor_followup'),
    path('leads/debtors/<int:pk>/settle/', DebtorSettleView.as_view(), name='debtor_settle'),
    path('leads/debtors/<int:pk>/register/', DebtorRegisterView.as_view(), name='debtor_register'),
    path('leads/debtors/<int:pk>/register-options/', DebtorRegisterOptionsView.as_view(), name='debtor_register_options'),
    path('leads/debtors/stats/', DebtorStatsView.as_view(), name='debtor_stats'),

    path('leads/followup-note-setting/', FollowupNoteSettingView.as_view(), name='followup_note_setting'),
    path('leads/call-audit/', CallAuditView.as_view(), name='call_audit'),
    path('leads/followup-staff/', FollowupStaffListView.as_view(), name='followup_staff_list'),
    path('leads/auto-assign-waiting-list/', AutoAssignWaitingListView.as_view(), name='auto_assign_waiting_list'),
    path('leads/employee-followup-deadline/', EmployeeFollowupDeadlineView.as_view(), name='employee_followup_deadline'),
    path('leads/followup-workload/', FollowupWorkloadView.as_view(), name='followup_workload'),
    path('leads/employee-followup-deadline/bulk/', FollowupDeadlineBulkView.as_view(), name='employee_followup_deadline_bulk'),
    path('leads/followup-titles/', FollowupTitleView.as_view(), name='followup_titles'),
    path('leads/employee-followup-active/', EmployeeFollowupActiveView.as_view(), name='employee_followup_active'),
    path('leads/employee-followup-round/', EmployeeFollowupRoundView.as_view(), name='employee_followup_round'),
    path('leads/employee-followup-progress/', EmployeeFollowupProgressView.as_view(), name='employee_followup_progress'),
    path('leads/employee-followup-pause/', EmployeeFollowupPauseView.as_view(), name='employee_followup_pause'),
    path('leads/employee-followup-archive/', EmployeeFollowupArchiveView.as_view(), name='employee_followup_archive'),
    path('leads/employee-followup-terms/', EmployeeFollowupTermListView.as_view(), name='employee_followup_terms'),
    path('leads/discounts/', DiscountedPersonListView.as_view(), name='discounted_person_list'),
    path('leads/discounts/<int:pk>/', DiscountedPersonDetailView.as_view(), name='discounted_person_detail'),
]
