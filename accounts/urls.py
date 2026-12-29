from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .portal import SwitchPortalView
from .user_profile import UserProfileDetailView
from .password_reset import PasswordResetConfirmView, PasswordResetRequestView
from .views import (
    ChangePassword, DeleteUser, Login, ProfilePictureUpload, Logout,
    ParentList, Register, ResetPassword, RestoreUser, StudentProfileView,
    UpdateUser, UserDetail, test, UserList, UserDirectory,
    AcademicCoordinatorProfileView, TeacherProfileView, AccountantProfileView,
    ParentProfileView, TeacherProfilesListView,
)

urlpatterns = [
    path("refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("switch-portal/", SwitchPortalView.as_view(), name="switch-portal"),
    path("profile-picture/", ProfilePictureUpload, name="profile-picture-upload"),
    path("login/", Login, name="login"),
    path("logout/", Logout, name="logout"),
    path("test/", test, name="test"),
    path("password/reset/", PasswordResetRequestView.as_view(), name="password-reset"),
    path("password/reset/confirm/", PasswordResetConfirmView.as_view(), name="password-reset-confirm"),
    path("register/", Register, name="register"),
    path("parents/", ParentList, name="parent-list"),
    path("directory/", UserDirectory, name="user-directory"),
    path("users/<int:pk>/profile/", UserProfileDetailView.as_view(), name="user-profile-detail"),
    path("users/", UserList, name="user-list"),
    path("users/<int:id>/", UserDetail, name="user-detail"),
    path("users/<int:id>/update/", UpdateUser, name="update-user"),
    path("users/<int:id>/delete/", DeleteUser, name="delete-user"),
    path("users/<int:id>/restore/", RestoreUser, name="restore-user"),
    path("change-password/", ChangePassword, name="change-password"),
    path("reset-password/<int:id>/", ResetPassword, name="reset-password"),
    path("coordinator-profile/", AcademicCoordinatorProfileView.as_view(), name="coordinator-profile"),
    path("teacher-profile/", TeacherProfileView.as_view(), name="teacher-profile"),
    path("accountant-profile/", AccountantProfileView.as_view(), name="accountant-profile"),
    path("parent-profile/", ParentProfileView.as_view(), name="parent-profile"),
    # Correct endpoint plus legacy typo retained for compatibility.
    path("student-profile/", StudentProfileView.as_view(), name="student-profile"),
    path("student-profilesmoan/", StudentProfileView.as_view(), name="student-profile-legacy"),
    path("student-profile/<int:pk>/", StudentProfileView.as_view(), name="student-profile-detail"),
    path("teacher-profiles/", TeacherProfilesListView.as_view(), name="teacher-profiles-list"),
]
