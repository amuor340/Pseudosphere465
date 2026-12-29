
from django.urls import path

from .views import (
    ExamCreateView,
    ExamListView,
    ExamDetailView,
    ExamUpdateView,
    ExamDeleteView,
)


urlpatterns = [
    path("", ExamListView.as_view(), name="exam-list"),

    path("create/", ExamCreateView.as_view(), name="exam-create"),

    path(
        "<int:pk>/",
        ExamDetailView.as_view(),
        name="exam-detail",
    ),

    path(
        "update/<int:pk>/",
        ExamUpdateView.as_view(),
        name="exam-update",
    ),

    path(
        "delete/<int:pk>/",
        ExamDeleteView.as_view(),
        name="exam-delete",
    ),
]
