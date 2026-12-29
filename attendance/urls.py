from django.urls import path

from .views import (
    AttendanceSubmissionCreateView,
    MarkAttendanceView,
    SubmitAttendanceView,
    AttendanceDetailView,
    StudentAttendanceHistoryView,
    TeacherAttendanceHistoryView,
    AttendanceReportView,
    AttendanceSubmissionListView,
    ApproveAttendanceView,
    ReturnAttendanceView,
    AttendanceAuditHistoryView,
)


urlpatterns = [
    # --------------------------------------------------
    # TEACHER ATTENDANCE
    # --------------------------------------------------
    path(
        "submissions/create/",
        AttendanceSubmissionCreateView.as_view(),
        name="attendance-submission-create",
    ),

    path(
        "mark/",
        MarkAttendanceView.as_view(),
        name="mark-attendance",
    ),

    path(
        "submit/",
        SubmitAttendanceView.as_view(),
        name="submit-attendance",
    ),

    path(
        "teacher/history/",
        TeacherAttendanceHistoryView.as_view(),
        name="teacher-attendance-history",
    ),

    # --------------------------------------------------
    # ACADEMIC COORDINATOR REVIEW
    # --------------------------------------------------
    path(
        "submissions/",
        AttendanceSubmissionListView.as_view(),
        name="attendance-submission-list",
    ),

    path(
        "detail/<int:submission_id>/",
        AttendanceDetailView.as_view(),
        name="attendance-submission-detail",
    ),

    path(
        "submissions/<int:submission_id>/approve/",
        ApproveAttendanceView.as_view(),
        name="approve-attendance-submission",
    ),

    path(
        "submissions/<int:submission_id>/return/",
        ReturnAttendanceView.as_view(),
        name="return-attendance-submission",
    ),

    path(
        "submissions/<int:submission_id>/audit/",
        AttendanceAuditHistoryView.as_view(),
        name="attendance-submission-audit",
    ),

    # --------------------------------------------------
    # STUDENT ATTENDANCE
    # --------------------------------------------------
    path(
        "student/<int:student_id>/history/",
        StudentAttendanceHistoryView.as_view(),
        name="student-attendance-history",
    ),

    # --------------------------------------------------
    # ATTENDANCE REPORTS
    # --------------------------------------------------
    path(
        "report/",
        AttendanceReportView.as_view(),
        name="attendance-report",
    ),
]