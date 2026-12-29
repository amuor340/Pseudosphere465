from rest_framework import serializers

from .models import (
    Attendance,
    AttendanceSubmission,
    AttendanceAuditLog,
)


# ============================================================
# ATTENDANCE RECORD
# ============================================================

class AttendanceSerializer(serializers.ModelSerializer):
    student_name = serializers.SerializerMethodField()
    admission_number = serializers.CharField(
        source="student.admission_number",
        read_only=True,
    )

    class Meta:
        model = Attendance
        fields = [
            "id",
            "submission",
            "student",
            "student_name",
            "admission_number",
            "status",
            "remarks",
            "marked_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "marked_at",
            "updated_at",
        ]

    def get_student_name(self, obj):
        return (
            f"{obj.student.first_name} "
            f"{obj.student.last_name}"
        ).strip()


# ============================================================
# ATTENDANCE SUBMISSION
# ============================================================

class AttendanceSubmissionSerializer(
    serializers.ModelSerializer
):
    classroom_name = serializers.CharField(
        source="classroom.__str__",
        read_only=True,
    )
    teacher_name = serializers.SerializerMethodField()
    reviewed_by_name = serializers.SerializerMethodField()
    is_locked = serializers.BooleanField(read_only=True)

    class Meta:
        model = AttendanceSubmission
        fields = [
            "id",
            "assignment",
            "classroom",
            "classroom_name",
            "date",
            "submitted_by",
            "submitted_at",
            "status",
            "reviewed_by",
            "reviewed_by_name",
            "reviewed_at",
            "review_note",
            "teacher_name",
            "is_locked",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "submitted_by",
            "submitted_at",
            "reviewed_by",
            "reviewed_at",
            "created_at",
            "updated_at",
        ]

    def get_teacher_name(self, obj):
        try:
            teacher = obj.assignment.teacher
            user = teacher.user
            return (
                user.get_full_name()
                or user.username
            )
        except Exception:
            return "Unknown"

    def get_reviewed_by_name(self, obj):
        if not obj.reviewed_by:
            return None

        return (
            obj.reviewed_by.get_full_name()
            or obj.reviewed_by.username
        )


# ============================================================
# SINGLE ATTENDANCE RECORD VALIDATION
# ============================================================

class AttendanceRecordSerializer(
    serializers.Serializer
):
    student = serializers.IntegerField()

    status = serializers.ChoiceField(
        choices=Attendance.Status.choices
    )

    remarks = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
    )

    def validate(self, attrs):
        attendance_status = attrs.get("status")
        remarks = attrs.get("remarks", "").strip()

        if attendance_status in [
            Attendance.Status.ABSENT,
            Attendance.Status.EXCUSED,
        ] and not remarks:
            raise serializers.ValidationError({
                "remarks": (
                    "Remarks are required for absent "
                    "or excused students."
                )
            })

        attrs["remarks"] = remarks
        return attrs


# ============================================================
# BULK ATTENDANCE VALIDATION
# ============================================================

class BulkAttendanceSerializer(
    serializers.Serializer
):
    submission = serializers.IntegerField()

    records = AttendanceRecordSerializer(
        many=True
    )

    def validate_records(self, records):
        student_ids = [
            record["student"]
            for record in records
        ]

        if len(student_ids) != len(set(student_ids)):
            raise serializers.ValidationError(
                "A student cannot appear more than once."
            )

        return records


# ============================================================
# ATTENDANCE DETAIL
# ============================================================

class AttendanceDetailSerializer(
    serializers.ModelSerializer
):
    student_name = serializers.SerializerMethodField()
    admission_number = serializers.CharField(
        source="student.admission_number",
        read_only=True,
    )

    class Meta:
        model = Attendance
        fields = [
            "id",
            "student",
            "student_name",
            "admission_number",
            "status",
            "remarks",
            "marked_at",
            "updated_at",
        ]

    def get_student_name(self, obj):
        return (
            f"{obj.student.first_name} "
            f"{obj.student.last_name}"
        ).strip()


# ============================================================
# STUDENT ATTENDANCE HISTORY
# ============================================================

class StudentAttendanceHistorySerializer(
    serializers.ModelSerializer
):
    date = serializers.DateField(
        source="submission.date",
        read_only=True,
    )

    classroom = serializers.SerializerMethodField()

    class Meta:
        model = Attendance
        fields = [
            "id",
            "date",
            "classroom",
            "status",
            "remarks",
        ]

    def get_classroom(self, obj):
        return str(obj.submission.classroom)


# ============================================================
# CREATE ATTENDANCE SUBMISSION
# ============================================================

class CreateAttendanceSubmissionSerializer(serializers.Serializer):
    assignment = serializers.IntegerField()


# ============================================================
# ATTENDANCE AUDIT HISTORY
# ============================================================

class AttendanceAuditLogSerializer(
    serializers.ModelSerializer
):
    student_name = serializers.SerializerMethodField()
    changed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = AttendanceAuditLog
        fields = [
            "id",
            "attendance",
            "student_name",
            "changed_by",
            "changed_by_name",
            "old_status",
            "new_status",
            "old_remarks",
            "new_remarks",
            "changed_at",
        ]

    def get_student_name(self, obj):
        return (
            f"{obj.attendance.student.first_name} "
            f"{obj.attendance.student.last_name}"
        ).strip()

    def get_changed_by_name(self, obj):
        if not obj.changed_by:
            return "Unknown"

        return (
            obj.changed_by.get_full_name()
            or obj.changed_by.username
        )