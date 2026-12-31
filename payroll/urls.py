from .recruitment import RecruitmentReportView
from django.urls import path
from .views import (
    EmployeeProfileListCreateView, EmployeeProfileDetailView,
    SalaryProfileListCreateView, SalaryProfileDetailView,
    MonthlyPayrollListCreateView, MonthlyPayrollDetailView, MonthlyPayrollAcknowledgeView,
    LeaveBalanceListCreateView, LeaveBalanceDetailView,
    LeaveRequestListCreateView, LeaveRequestDetailView, LeaveRequestDecideView,
    MyAttendanceTodayView, CheckInView, CheckOutView,
    AttendanceLogListCreateView, AttendanceLogDetailView, AttendanceSummaryView, OfficeQrGenerateView, OfficeQrAttendanceView,
    OfficialHolidayListCreateView, OfficialHolidayDetailView, HolidayWorkAssignmentListCreateView, HolidayWorkAssignmentDetailView,
    EmployeePerformanceSettingsView, EmployeePerformanceRecordListCreateView, EmployeePerformanceRecordDetailView,
    EmployeePerformanceSummaryView, FollowupTodayQuotaView, EmployeePerformanceApplyPayslipView, EmployeePerformanceRecalculateView,
    YearEndSettlementView,
)

urlpatterns = [
    path('recruitment-report/', RecruitmentReportView.as_view(), name='recruitment_report'),
    path('year-end/', YearEndSettlementView.as_view(), name='year_end_settlement'),
    path('employee-profiles/', EmployeeProfileListCreateView.as_view(), name='employee_profile_list'),
    path('employee-profiles/<int:pk>/', EmployeeProfileDetailView.as_view(), name='employee_profile_detail'),

    path('salary-profiles/', SalaryProfileListCreateView.as_view(), name='salary_profile_list'),
    path('salary-profiles/<int:pk>/', SalaryProfileDetailView.as_view(), name='salary_profile_detail'),

    path('monthly-payroll/', MonthlyPayrollListCreateView.as_view(), name='monthly_payroll_list'),
    path('monthly-payroll/<int:pk>/', MonthlyPayrollDetailView.as_view(), name='monthly_payroll_detail'),
    path('monthly-payroll/<int:pk>/acknowledge/', MonthlyPayrollAcknowledgeView.as_view(), name='monthly_payroll_acknowledge'),

    path('leave-balances/', LeaveBalanceListCreateView.as_view(), name='leave_balance_list'),
    path('leave-balances/<int:pk>/', LeaveBalanceDetailView.as_view(), name='leave_balance_detail'),

    path('leave-requests/', LeaveRequestListCreateView.as_view(), name='leave_request_list'),
    path('leave-requests/<int:pk>/', LeaveRequestDetailView.as_view(), name='leave_request_detail'),
    path('leave-requests/<int:pk>/decide/', LeaveRequestDecideView.as_view(), name='leave_request_decide'),

    # --- ثبت ساعت ورود و خروج ---
    path('attendance/my-today/', MyAttendanceTodayView.as_view(), name='attendance_my_today'),
    path('attendance/check-in/', CheckInView.as_view(), name='attendance_check_in'),
    path('attendance/check-out/', CheckOutView.as_view(), name='attendance_check_out'),
    path('attendance/', AttendanceLogListCreateView.as_view(), name='attendance_list'),
    path('attendance/<int:pk>/', AttendanceLogDetailView.as_view(), name='attendance_detail'),
    path('attendance/summary/', AttendanceSummaryView.as_view(), name='attendance_summary'),
    path('attendance/office-qr/generate/', OfficeQrGenerateView.as_view(), name='office_qr_generate'),
    path('attendance/office-qr/', OfficeQrAttendanceView.as_view(), name='office_qr_attendance'),

    path('official-holidays/', OfficialHolidayListCreateView.as_view(), name='official_holiday_list'),
    path('official-holidays/<int:pk>/', OfficialHolidayDetailView.as_view(), name='official_holiday_detail'),
    path('holiday-work-assignments/', HolidayWorkAssignmentListCreateView.as_view(), name='holiday_work_assignment_list'),
    path('holiday-work-assignments/<int:pk>/', HolidayWorkAssignmentDetailView.as_view(), name='holiday_work_assignment_detail'),

    path('employee-performance/settings/', EmployeePerformanceSettingsView.as_view(), name='employee_performance_settings'),
    path('employee-performance/records/', EmployeePerformanceRecordListCreateView.as_view(), name='employee_performance_records'),
    path('employee-performance/records/<int:pk>/', EmployeePerformanceRecordDetailView.as_view(), name='employee_performance_record_detail'),
    path('employee-performance/recalculate/', EmployeePerformanceRecalculateView.as_view(), name='employee_performance_recalculate'),
    path('employee-performance/today-quota/', FollowupTodayQuotaView.as_view(), name='followup_today_quota'),
    path('employee-performance/summary/', EmployeePerformanceSummaryView.as_view(), name='employee_performance_summary'),
    path('employee-performance/records/<int:pk>/apply-payslip/', EmployeePerformanceApplyPayslipView.as_view(), name='employee_performance_apply_payslip'),
]
