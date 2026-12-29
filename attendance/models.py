from django.db import models
from django.utils import timezone

from assignments.models import TeacherAssignment
from accounts.models import CustomUser
from classes.models import ClassRoom
from students.models import Student


# ============================================================
# ATTENDANCE SUBMISSION
# ============================================================

class AttendanceSubmission(models.Model):

    class Status(models.TextChoices):
        DRAFT = "Draft", "Draft"
        PENDING = "Pending", "Pending Approval"
        RETURNED = "Returned", "Returned for Correction"
        APPROVED = "Approved", "Approved"

        # Legacy status retained for existing database records.
        FINAL = "Final", "Final (Legacy)"

    assignment = models.ForeignKey(
        TeacherAssignment,
        on_delete=models.CASCADE,
        related_name="attendance_submissions",
    )

    classroom = models.ForeignKey(
        ClassRoom,
        on_delete=models.CASCADE,
        related_name="attendance_submissions",
    )

    date = models.DateField(
        default=timezone.localdate,
        db_index=True,
    )

    submitted_by = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submitted_attendance",
    )

    submitted_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )

    reviewed_by = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_attendance",
    )

    reviewed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    review_note = models.TextField(
        blank=True,
        default="",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = ["-date", "classroom"]

        constraints = [
            models.UniqueConstraint(
                fields=["classroom", "date"],
                name="unique_attendance_classroom_date",
            )
        ]

    def __str__(self):
        return (
            f"{self.classroom} - "
            f"{self.date} - "
            f"{self.status}"
        )

    @property
    def is_locked(self):
        """
        Approved and legacy Final submissions are locked.
        """
        return self.status in [
            self.Status.APPROVED,
            self.Status.FINAL,
        ]


# ============================================================
# ATTENDANCE RECORD
# ============================================================

class Attendance(models.Model):

    class Status(models.TextChoices):
        PRESENT = "Present", "Present"
        ABSENT = "Absent", "Absent"
        EXCUSED = "Excused", "Excused"

    submission = models.ForeignKey(
        AttendanceSubmission,
        on_delete=models.CASCADE,
        related_name="attendance_records",
    )

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="attendance_records",
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PRESENT,
    )

    remarks = models.TextField(
        blank=True,
        null=True,
    )

    marked_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = ["student__admission_number"]

        unique_together = [
            ("submission", "student")
        ]

    def __str__(self):
        return (
            f"{self.student} - "
            f"{self.status} - "
            f"{self.submission.date}"
        )


# ============================================================
# ATTENDANCE EDIT AUDIT
# ============================================================

class AttendanceAuditLog(models.Model):

    attendance = models.ForeignKey(
        Attendance,
        on_delete=models.CASCADE,
        related_name="audit_logs",
    )

    changed_by = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_changes",
    )

    old_status = models.CharField(
        max_length=20,
    )

    new_status = models.CharField(
        max_length=20,
    )

    old_remarks = models.TextField(
        blank=True,
        default="",
    )

    new_remarks = models.TextField(
        blank=True,
        default="",
    )

    changed_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
    )

    class Meta:
        ordering = ["-changed_at"]

    def __str__(self):
        return (
            f"Attendance #{self.attendance_id}: "
            f"{self.old_status} → {self.new_status}"
        )