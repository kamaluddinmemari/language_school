from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from rest_framework_simplejwt.views import TokenRefreshView
from accounts.authentication import TrackedTokenObtainPairView
from leads.views import SelectedWaitingTransferView
from core.cleanup_views import SystemCleanupView
from core.backup_views import SystemBackupConfigView, SystemBackupStartView, SystemBackupJobView, SystemBackupStatusView, SystemBackupRestoreView, SystemBackupRestoreConfirmView, SystemBackupCancelView, SystemBackupHistoryView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/token/', TrackedTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('api/leads/waiting-list/transfer-selected/', SelectedWaitingTransferView.as_view(), name='waiting_list_transfer_selected_root'),
    path('api/system-cleanup/', SystemCleanupView.as_view(), name='system_cleanup'),
    path('api/system-backup/config/', SystemBackupConfigView.as_view(), name='system_backup_config'),
    path('api/system-backup/jobs/', SystemBackupStartView.as_view(), name='system_backup_start'),
    path('api/system-backup/jobs/<str:job_id>/', SystemBackupJobView.as_view(), name='system_backup_job'),
    path('api/system-backup/jobs/<str:job_id>/cancel/', SystemBackupCancelView.as_view(), name='system_backup_cancel'),
    path('api/system-backup/history/', SystemBackupHistoryView.as_view(), name='system_backup_history'),
    path('api/system-backup/status/', SystemBackupStatusView.as_view(), name='system_backup_status'),
    path('api/system-backup/restore/', SystemBackupRestoreView.as_view(), name='system_backup_restore'),
    path('api/system-backup/restore/confirm/', SystemBackupRestoreConfirmView.as_view(), name='system_backup_restore_confirm'),
    path('api/', include('accounts.urls')),
    path('api/', include('classes.urls')),
    path('api/', include('notifications.urls')),
    path('api/', include('group_classes.urls')),
    path('api/', include('level_tests.urls')),
    path('api/', include('staff_messages.urls')),
    path('api/', include('library.urls')),
    path('api/', include('leads.urls')),
    path('api/', include('class_management.urls')),
    path('api/', include('grading.urls')),
    path('api/', include('payroll.urls')),
    path('api/', include('contracts.urls')),
    path('api/', include('reports.urls')),
    path('api/', include('teacher_priority.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
