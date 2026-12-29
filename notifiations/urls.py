from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .message_views import EncryptionDeviceView, InternalMessageViewSet, UserEncryptionKeysView

from .views import (
    NotificationViewSet,
    MyNotificationsView,
    NotificationDetailView,
    MarkNotificationReadView,
    MarkAllNotificationsReadView,
    UnreadNotificationCountView,
)

router = DefaultRouter()
router.register(r"admin/notifications",NotificationViewSet,basename="admin-notifications")
router.register(r"messages", InternalMessageViewSet, basename="internal-message")
urlpatterns = [
    path("encryption/devices/", EncryptionDeviceView.as_view(), name="encryption-devices"),
    path("encryption/users/<int:user_id>/keys/", UserEncryptionKeysView.as_view(), name="user-encryption-keys"),
    # ===========================
    # Admin CRUD
    # ===========================
    path("", include(router.urls)),

    # ===========================
    # User Notifications
    # ===========================
    path("my/", MyNotificationsView.as_view(),name="my-notifications",),
    path("my/<int:pk>/",NotificationDetailView.as_view(),name="notification-detail",),
    path("my/<int:pk>/read/",MarkNotificationReadView.as_view(),name="mark-notification-read",),
    path("my/read-all/",MarkAllNotificationsReadView.as_view(),name="mark-all-notifications-read",), 
    path( "my/unread-count/", UnreadNotificationCountView.as_view(), name="unread-notification-count",),  
] 
