from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from rest_framework_simplejwt.views import TokenRefreshView
from accounts.authentication import TrackedTokenObtainPairView
from leads.views import SelectedWaitingTransferView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/token/', TrackedTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('api/leads/waiting-list/transfer-selected/', SelectedWaitingTransferView.as_view(), name='waiting_list_transfer_selected_root'),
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
