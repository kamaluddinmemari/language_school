from django.urls import path
from .views import (
    FollowupNoticeView,
    NotificationListView,
    SendNotificationView,
    MarkAsReadView,
    ContactFeedbackCreateView, MyContactFeedbackListView,
    AdminContactFeedbackListView, AdminContactFeedbackDetailView, MarkContactFeedbackSeenView,
    WebPushPublicKeyView, WebPushSubscribeView, WebPushUnsubscribeView,
    DailyTaskListCreateView, DailyTaskDetailView, DailyTaskStaffView, DailyTaskCompleteView, DailyTaskArchiveView,
    DailyTaskReplyCreateView, DailyTaskReplyDetailView, FollowupDeadlineAlertView,
)

urlpatterns = [
    path('notifications/', NotificationListView.as_view(), name='notification_list'),
    path('notifications/send/', SendNotificationView.as_view(), name='send_notification'),
    path('notifications/<int:pk>/read/', MarkAsReadView.as_view(), name='mark_as_read'),

    path('feedback/', ContactFeedbackCreateView.as_view(), name='feedback_create'),
    path('feedback/mine/', MyContactFeedbackListView.as_view(), name='feedback_mine'),
    path('feedback/admin/', AdminContactFeedbackListView.as_view(), name='feedback_admin_list'),
    path('feedback/admin/<int:pk>/', AdminContactFeedbackDetailView.as_view(), name='feedback_admin_detail'),
    path('feedback/admin/<int:pk>/seen/', MarkContactFeedbackSeenView.as_view(), name='feedback_admin_seen'),

    path('web-push/public-key/', WebPushPublicKeyView.as_view(), name='web_push_public_key'),
    path('web-push/subscribe/', WebPushSubscribeView.as_view(), name='web_push_subscribe'),
    path('web-push/unsubscribe/', WebPushUnsubscribeView.as_view(), name='web_push_unsubscribe'),
    path('daily-tasks/followup-notice/', FollowupNoticeView.as_view(), name='daily_task_followup_notice'),
    path('daily-tasks/followup-deadline-alerts/', FollowupDeadlineAlertView.as_view(), name='followup_deadline_alerts'),
    path('daily-tasks/staff/', DailyTaskStaffView.as_view(), name='daily_task_staff'),
    path('daily-tasks/archive/', DailyTaskArchiveView.as_view(), name='daily_task_archive'),
    path('daily-tasks/', DailyTaskListCreateView.as_view(), name='daily_task_list_create'),
    path('daily-tasks/<int:pk>/', DailyTaskDetailView.as_view(), name='daily_task_detail'),
    path('daily-tasks/<int:pk>/replies/', DailyTaskReplyCreateView.as_view(), name='daily_task_reply_create'),
    path('daily-task-replies/<int:pk>/', DailyTaskReplyDetailView.as_view(), name='daily_task_reply_detail'),
    path('daily-tasks/<int:pk>/complete/', DailyTaskCompleteView.as_view(), name='daily_task_complete'),
]