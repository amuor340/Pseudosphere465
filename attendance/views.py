from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from rest_framework.permissions import IsAuthenticated
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import (
    CustomUser,
    TeacherProfile,
    ParentProfile,
)

from assignments.models import TeacherAssignment

from notifiations.services import create_notification

from students.models import Student

from attendance.models import (
    Attendance,
    AttendanceSubmission,
    AttendanceAuditLog,
)

from attendance.serializers import (
    BulkAttendanceSerializer,
    CreateAttendanceSubmissionSerializer,
    AttendanceDetailSerializer,
    StudentAttendanceHistorySerializer,
)

from attendance.permissions import (
    IsAssignedClassTeacher,
)


# ============================================================
# CONSTANTS
# ============================================================

APPROVED_STATUSES = [
    AttendanceSubmission.Status.APPROVED,
    AttendanceSubmission.Status.FINAL,
]

EDITABLE_STATUSES = [
    AttendanceSubmission.Status.DRAFT,
    AttendanceSubmission.Status.PENDING,
    AttendanceSubmission.Status.RETURNED,
]


# ============================================================
# HELPER: GET TEACHER PROFILE
# ============================================================

def get_teacher_profile(request):
    try:
        return request.user.teacher_profile
    except (TeacherProfile.DoesNotExist, AttributeError):
        return None
    except Exception:
        return None


# ============================================================
# HELPER: VERIFY CLASS TEACHER ASSIGNMENT
# ============================================================

def verify_class_teacher(request, assignment):

    user = request.user

    if user.role in [
        CustomUser.Role.SUPER_ADMIN,
        CustomUser.Role.ACADEMIC_COORDINATOR,
    ]:
        if not assignment.is_active:
            return None, Response(
                {"error": "This teaching assignment is inactive."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return None, None

    teacher_profile = get_teacher_profile(request)

    if not teacher_profile:
        return None, Response(
            {"error": "Only teachers can access attendance."},
            status=status.HTTP_403_FORBIDDEN,
        )

    if assignment.teacher_id != teacher_profile.id:
        return None, Response(
            {"error": "This assignment does not belong to you."},
            status=status.HTTP_403_FORBIDDEN,
        )

    if not assignment.is_class_teacher:
        return None, Response(
            {
                "error": (
                    "Only the class teacher can mark attendance "
                    "for this class."
                )
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    if not assignment.is_active:
        return None, Response(
            {"error": "This teaching assignment is inactive."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    return teacher_profile, None


# ============================================================
# HELPER: COORDINATOR SCHOOL ACCESS
# ============================================================

def coordinator_can_access_submission(user, submission):

    if user.role == CustomUser.Role.SUPER_ADMIN:
        return True

    if user.role != CustomUser.Role.ACADEMIC_COORDINATOR:
        return False

    classroom = submission.classroom

    return (
        classroom is not None
        and user.school_id is not None
        and classroom.school_id == user.school_id
    )


# ============================================================
# HELPER: BUILD SUBMISSION RESPONSE
# ============================================================

def serialize_submission_summary(submission):

    assignment = submission.assignment

    teacher_name = ""

    if assignment and assignment.teacher:
        teacher_user = getattr(
            assignment.teacher,
            "user",
            None,
        )

        if teacher_user:
            teacher_name = (
                teacher_user.get_full_name()
                or teacher_user.username
            )

        if not teacher_name:
            teacher_name = getattr(
                assignment.teacher,
                "teacher_name",
                "",
            ) or ""

    return {
        "id": submission.id,
        "submission": submission.id,
        "assignment": submission.assignment_id,
        "classroom": str(submission.classroom),
        "classroom_id": submission.classroom_id,
        "subject": (
            assignment.subject.name
            if assignment and assignment.subject
            else ""
        ),
        "teacher_name": teacher_name,
        "date": submission.date,
        "status": submission.status,
        "submitted_by": (
            submission.submitted_by.get_full_name()
            or submission.submitted_by.username
            if submission.submitted_by
            else ""
        ),
        "submitted_at": submission.submitted_at,
        "reviewed_by": (
            submission.reviewed_by.get_full_name()
            or submission.reviewed_by.username
            if submission.reviewed_by
            else ""
        ),
        "reviewed_at": submission.reviewed_at,
        "review_note": submission.review_note or "",
        "total_students": submission.attendance_records.count(),
        "present": submission.attendance_records.filter(
            status=Attendance.Status.PRESENT
        ).count(),
        "absent": submission.attendance_records.filter(
            status=Attendance.Status.ABSENT
        ).count(),
        "excused": submission.attendance_records.filter(
            status=Attendance.Status.EXCUSED
        ).count(),
    }


# ============================================================
# CREATE ATTENDANCE SUBMISSION
# ============================================================

class AttendanceSubmissionCreateView(APIView):

    permission_classes = [IsAssignedClassTeacher]

    @transaction.atomic
    def post(self, request):

        serializer = CreateAttendanceSubmissionSerializer(
            data=request.data
        )
        serializer.is_valid(raise_exception=True)

        assignment_id = serializer.validated_data["assignment"]

        assignment = get_object_or_404(
            TeacherAssignment.objects.select_related(
                "teacher",
                "classroom",
                "subject",
            ),
            pk=assignment_id,
        )

        _, error_response = verify_class_teacher(
            request,
            assignment,
        )

        if error_response:
            return error_response

        today = timezone.localdate()

        submission, created = (
            AttendanceSubmission.objects.get_or_create(
                classroom=assignment.classroom,
                date=today,
                defaults={
                    "assignment": assignment,
                    "submitted_by": request.user,
                    "status": AttendanceSubmission.Status.DRAFT,
                },
            )
        )

        submission = (
            AttendanceSubmission.objects
            .select_related(
                "assignment",
                "classroom",
                "assignment__subject",
            )
            .get(pk=submission.pk)
        )

        if submission.is_locked:
            return Response(
                {
                    "error": (
                        "Attendance for this class has already "
                        "been approved and is locked."
                    ),
                    "submission": submission.id,
                    "status": submission.status,
                },
                status=status.HTTP_409_CONFLICT,
            )

        if submission.assignment_id != assignment.id:
            return Response(
                {
                    "error": (
                        "An attendance submission already exists "
                        "for this class and date under another "
                        "teaching assignment."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )

        return Response(
            {
                "submission": submission.id,
                "created": created,
                "assignment": assignment.id,
                "classroom": str(assignment.classroom),
                "classroom_id": assignment.classroom_id,
                "subject": (
                    assignment.subject.name
                    if assignment.subject
                    else ""
                ),
                "subject_id": assignment.subject_id,
                "date": submission.date,
                "status": submission.status,
                "is_class_teacher": assignment.is_class_teacher,
                "is_locked": submission.is_locked,
                "review_note": submission.review_note or "",
            },
            status=(
                status.HTTP_201_CREATED
                if created
                else status.HTTP_200_OK
            ),
        )


# ============================================================
# MARK ATTENDANCE
# ============================================================

class MarkAttendanceView(APIView):

    permission_classes = [IsAssignedClassTeacher]

    # --------------------------------------------------------
    # GET: LOAD STUDENTS
    # --------------------------------------------------------

    @transaction.atomic
    def get(self, request):

        assignment_id = request.query_params.get("assignment")

        if not assignment_id:
            return Response(
                {"error": "Assignment is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        assignment = get_object_or_404(
            TeacherAssignment.objects.select_related(
                "teacher",
                "classroom",
                "subject",
            ),
            pk=assignment_id,
        )

        _, error_response = verify_class_teacher(
            request,
            assignment,
        )

        if error_response:
            return error_response

        today = timezone.localdate()

        submission, created = (
            AttendanceSubmission.objects.get_or_create(
                classroom=assignment.classroom,
                date=today,
                defaults={
                    "assignment": assignment,
                    "submitted_by": request.user,
                    "status": AttendanceSubmission.Status.DRAFT,
                },
            )
        )

        if submission.assignment_id != assignment.id:
            return Response(
                {
                    "error": (
                        "An attendance submission already exists "
                        "for this class under another assignment."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )

        students = (
            Student.objects
            .filter(classroom=assignment.classroom)
            .order_by(
                "admission_number",
                "first_name",
                "last_name",
            )
        )

        records = []

        for student in students:

            attendance, _ = Attendance.objects.get_or_create(
                submission=submission,
                student=student,
                defaults={
                    "status": Attendance.Status.PRESENT,
                    "remarks": "",
                },
            )

            records.append(
                {
                    "id": attendance.id,
                    "student": student.id,
                    "admission_number": student.admission_number,
                    "name": (
                        f"{student.first_name} "
                        f"{student.last_name}"
                    ).strip(),
                    "status": attendance.status,
                    "remarks": attendance.remarks or "",
                }
            )

        return Response(
            {
                "submission": submission.id,
                "assignment": assignment.id,
                "classroom": str(assignment.classroom),
                "classroom_id": assignment.classroom_id,
                "subject": (
                    assignment.subject.name
                    if assignment.subject
                    else ""
                ),
                "subject_id": assignment.subject_id,
                "date": submission.date,
                "status": submission.status,
                "created": created,
                "is_class_teacher": assignment.is_class_teacher,
                "is_locked": submission.is_locked,
                "review_note": submission.review_note or "",
                "students": records,
            },
            status=status.HTTP_200_OK,
        )

    # --------------------------------------------------------
    # POST: SAVE ATTENDANCE
    # --------------------------------------------------------

    @transaction.atomic
    def post(self, request):

        serializer = BulkAttendanceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        submission = get_object_or_404(
            AttendanceSubmission.objects
            .select_for_update()
            .select_related(
                "assignment",
                "classroom",
                "assignment__teacher",
                "assignment__subject",
            ),
            pk=serializer.validated_data["submission"],
        )

        teacher_profile = get_teacher_profile(request)

        is_admin_or_coordinator = request.user.role in [
            CustomUser.Role.SUPER_ADMIN,
            CustomUser.Role.ACADEMIC_COORDINATOR,
        ]

        if not teacher_profile and not is_admin_or_coordinator:
            return Response(
                {"error": "Only teachers can save attendance."},
                status=status.HTTP_403_FORBIDDEN,
            )

        assignment = submission.assignment

        if not assignment:
            return Response(
                {"error": "This submission has no teaching assignment."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not is_admin_or_coordinator:

            if assignment.teacher_id != teacher_profile.id:
                return Response(
                    {"error": "This submission does not belong to you."},
                    status=status.HTTP_403_FORBIDDEN,
                )

            if not assignment.is_class_teacher:
                return Response(
                    {
                        "error": (
                            "Only the class teacher can save "
                            "attendance for this class."
                        )
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )

        if not assignment.is_active:
            return Response(
                {"error": "This assignment is inactive."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if submission.is_locked:
            return Response(
                {
                    "error": (
                        "This attendance has been approved. "
                        "Approved attendance cannot be edited."
                    ),
                    "status": submission.status,
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        if submission.status not in EDITABLE_STATUSES:
            return Response(
                {
                    "error": "This attendance submission cannot be edited.",
                    "status": submission.status,
                },
                status=status.HTTP_409_CONFLICT,
            )

        records_data = serializer.validated_data["records"]

        # Validate every student before saving any records.
        student_ids = [record["student"] for record in records_data]

        if len(student_ids) != len(set(student_ids)):
            return Response(
                {"error": "Duplicate students were included in the request."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        students = {
            student.id: student
            for student in Student.objects.filter(
                id__in=student_ids,
                classroom_id=submission.classroom_id,
            )
        }

        missing_ids = set(student_ids) - set(students.keys())

        if missing_ids:
            return Response(
                {
                    "error": (
                        "One or more students do not belong "
                        "to this classroom."
                    ),
                    "invalid_students": list(missing_ids),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        saved_records = []
        audit_count = 0

        for record in records_data:

            student = students[record["student"]]

            new_status = record["status"]
            new_remarks = (record.get("remarks") or "").strip()

            attendance, created = Attendance.objects.get_or_create(
                submission=submission,
                student=student,
                defaults={
                    "status": new_status,
                    "remarks": new_remarks,
                },
            )

            if not created:

                attendance = (
                    Attendance.objects
                    .select_for_update()
                    .get(pk=attendance.pk)
                )

                old_status = attendance.status
                old_remarks = attendance.remarks or ""

                if (
                    old_status != new_status
                    or old_remarks != new_remarks
                ):
                    AttendanceAuditLog.objects.create(
                        attendance=attendance,
                        changed_by=request.user,
                        old_status=old_status,
                        new_status=new_status,
                        old_remarks=old_remarks,
                        new_remarks=new_remarks,
                    )

                    audit_count += 1

                    attendance.status = new_status
                    attendance.remarks = new_remarks

                    attendance.save(
                        update_fields=[
                            "status",
                            "remarks",
                            "updated_at",
                        ]
                    )

            saved_records.append(
                {
                    "id": attendance.id,
                    "student": student.id,
                    "student_name": (
                        f"{student.first_name} "
                        f"{student.last_name}"
                    ).strip(),
                    "status": attendance.status,
                    "remarks": attendance.remarks or "",
                }
            )

        # A returned submission becomes editable again.
        if submission.status == AttendanceSubmission.Status.RETURNED:
            submission.status = AttendanceSubmission.Status.DRAFT
            submission.review_note = ""
            submission.reviewed_by = None
            submission.reviewed_at = None

            submission.save(
                update_fields=[
                    "status",
                    "review_note",
                    "reviewed_by",
                    "reviewed_at",
                    "updated_at",
                ]
            )

        return Response(
            {
                "message": "Attendance saved successfully.",
                "submission": submission.id,
                "status": submission.status,
                "saved_records": saved_records,
                "audit_entries_created": audit_count,
                "is_locked": submission.is_locked,
            },
            status=status.HTTP_200_OK,
        )


# ============================================================
# SUBMIT ATTENDANCE FOR APPROVAL
# ============================================================

class SubmitAttendanceView(APIView):

    permission_classes = [IsAssignedClassTeacher]

    @transaction.atomic
    def post(self, request):

        submission_id = request.data.get("submission")

        if not submission_id:
            return Response(
                {"error": "Submission ID is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        submission = get_object_or_404(
            AttendanceSubmission.objects
            .select_for_update()
            .select_related("assignment", "classroom"),
            pk=submission_id,
        )

        teacher_profile = get_teacher_profile(request)

        if not teacher_profile:
            return Response(
                {"error": "Only teachers can submit attendance."},
                status=status.HTTP_403_FORBIDDEN,
            )

        assignment = submission.assignment

        if (
            not assignment
            or assignment.teacher_id != teacher_profile.id
        ):
            return Response(
                {"error": "This submission does not belong to you."},
                status=status.HTTP_403_FORBIDDEN,
            )

        if not assignment.is_class_teacher:
            return Response(
                {
                    "error": (
                        "Only the class teacher can submit "
                        "attendance for approval."
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        if submission.is_locked:
            return Response(
                {"error": "This attendance has already been approved."},
                status=status.HTTP_409_CONFLICT,
            )

        if submission.status == AttendanceSubmission.Status.PENDING:
            return Response(
                {
                    "message": "Attendance is already awaiting approval.",
                    "submission": submission.id,
                    "status": submission.status,
                },
                status=status.HTTP_200_OK,
            )

        if submission.status not in [
            AttendanceSubmission.Status.DRAFT,
            AttendanceSubmission.Status.RETURNED,
        ]:
            return Response(
                {"error": "This submission cannot be submitted."},
                status=status.HTTP_409_CONFLICT,
            )

        expected_count = Student.objects.filter(
            classroom_id=submission.classroom_id
        ).count()

        saved_count = submission.attendance_records.count()

        if expected_count == 0:
            return Response(
                {"error": "There are no students in this classroom."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if saved_count != expected_count:
            return Response(
                {
                    "error": (
                        "Attendance is incomplete. Please ensure "
                        "every student has an attendance record."
                    ),
                    "expected_students": expected_count,
                    "saved_records": saved_count,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        submission.status = AttendanceSubmission.Status.PENDING
        submission.submitted_by = request.user
        submission.submitted_at = timezone.now()
        submission.review_note = ""
        submission.reviewed_by = None
        submission.reviewed_at = None

        submission.save(
            update_fields=[
                "status",
                "submitted_by",
                "submitted_at",
                "review_note",
                "reviewed_by",
                "reviewed_at",
                "updated_at",
            ]
        )

        return Response(
            {
                "message": "Attendance submitted for approval.",
                "submission": submission.id,
                "status": submission.status,
                "submitted_at": submission.submitted_at,
            },
            status=status.HTTP_200_OK,
        )


# ============================================================
# COORDINATOR: LIST ATTENDANCE SUBMISSIONS
# ============================================================

class AttendanceSubmissionListView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request):

        if request.user.role not in [
            CustomUser.Role.SUPER_ADMIN,
            CustomUser.Role.ACADEMIC_COORDINATOR,
        ]:
            return Response(
                {"error": "Access denied."},
                status=status.HTTP_403_FORBIDDEN,
            )

        submissions = (
            AttendanceSubmission.objects
            .select_related(
                "classroom",
                "submitted_by",
                "reviewed_by",
                "assignment",
                "assignment__teacher",
                "assignment__teacher__user",
                "assignment__subject",
            )
            .order_by("-date", "-submitted_at")
        )

        if request.user.role == CustomUser.Role.ACADEMIC_COORDINATOR:
            submissions = submissions.filter(
                classroom__school_id=request.user.school_id
            )

        status_filter = request.query_params.get("status")
        classroom_id = request.query_params.get("classroom")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")

        if status_filter:
            submissions = submissions.filter(status=status_filter)

        if classroom_id:
            submissions = submissions.filter(
                classroom_id=classroom_id
            )

        if start_date:
            submissions = submissions.filter(date__gte=start_date)

        if end_date:
            submissions = submissions.filter(date__lte=end_date)

        return Response(
            [
                serialize_submission_summary(submission)
                for submission in submissions
            ],
            status=status.HTTP_200_OK,
        )


# ============================================================
# COORDINATOR: VIEW SUBMISSION DETAILS
# ============================================================

class AttendanceDetailView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request, submission_id):

        if request.user.role not in [
            CustomUser.Role.SUPER_ADMIN,
            CustomUser.Role.ACADEMIC_COORDINATOR,
        ]:
            return Response(
                {"error": "Access denied."},
                status=status.HTTP_403_FORBIDDEN,
            )

        submission = get_object_or_404(
            AttendanceSubmission.objects.select_related(
                "classroom",
                "submitted_by",
                "reviewed_by",
                "assignment",
                "assignment__teacher",
                "assignment__subject",
            ),
            pk=submission_id,
        )

        if not coordinator_can_access_submission(
            request.user,
            submission,
        ):
            return Response(
                {"error": "You cannot access attendance from another school."},
                status=status.HTTP_403_FORBIDDEN,
            )

        records = (
            Attendance.objects
            .filter(submission=submission)
            .select_related("student")
            .order_by("student__admission_number")
        )

        serializer = AttendanceDetailSerializer(
            records,
            many=True,
        )

        data = serialize_submission_summary(submission)

        data.update({
            "attendance": serializer.data,
            "is_locked": submission.is_locked,
        })

        return Response(data, status=status.HTTP_200_OK)


# ============================================================
# COORDINATOR: APPROVE ATTENDANCE
# ============================================================

class ApproveAttendanceView(APIView):

    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request, submission_id):

        if request.user.role not in [
            CustomUser.Role.SUPER_ADMIN,
            CustomUser.Role.ACADEMIC_COORDINATOR,
        ]:
            return Response(
                {"error": "Only an Academic Coordinator can approve attendance."},
                status=status.HTTP_403_FORBIDDEN,
            )

        submission = get_object_or_404(
            AttendanceSubmission.objects
            .select_for_update()
            .select_related(
                "classroom",
                "assignment",
                "submitted_by",
            ),
            pk=submission_id,
        )

        if not coordinator_can_access_submission(
            request.user,
            submission,
        ):
            return Response(
                {"error": "You cannot approve attendance from another school."},
                status=status.HTTP_403_FORBIDDEN,
            )

        if submission.is_locked:
            return Response(
                {
                    "message": "This attendance has already been approved.",
                    "status": submission.status,
                    "notifications_sent": 0,
                },
                status=status.HTTP_200_OK,
            )

        if submission.status != AttendanceSubmission.Status.PENDING:
            return Response(
                {
                    "error": (
                        "Only attendance submissions awaiting "
                        "approval can be approved."
                    ),
                    "status": submission.status,
                },
                status=status.HTTP_409_CONFLICT,
            )

        attendance_records = list(
            Attendance.objects
            .filter(submission=submission)
            .select_related(
                "student",
                "student__parent",
                "student__parent__user",
            )
        )

        expected_count = Student.objects.filter(
            classroom_id=submission.classroom_id
        ).count()

        if len(attendance_records) != expected_count:
            return Response(
                {
                    "error": (
                        "This submission is incomplete and "
                        "cannot be approved."
                    ),
                    "expected_students": expected_count,
                    "saved_records": len(attendance_records),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Approve first inside this transaction.
        submission.status = AttendanceSubmission.Status.APPROVED
        submission.reviewed_by = request.user
        submission.reviewed_at = timezone.now()
        submission.review_note = ""

        submission.save(
            update_fields=[
                "status",
                "reviewed_by",
                "reviewed_at",
                "review_note",
                "updated_at",
            ]
        )

        notifications_sent = 0
        notifications_already_exist = 0
        students_without_parent = []
        notification_errors = []

        teacher_name = (
            submission.submitted_by.get_full_name()
            or submission.submitted_by.username
            if submission.submitted_by
            else "School"
        )

        for attendance in attendance_records:

            if attendance.status == Attendance.Status.PRESENT:
                continue

            student = attendance.student
            parent_profile = getattr(student, "parent", None)

            if not parent_profile:
                students_without_parent.append(student.id)
                continue

            parent_user = getattr(parent_profile, "user", None)

            if not parent_user:
                students_without_parent.append(student.id)
                continue

            title = (
                f"Attendance: {student.first_name} - "
                f"{attendance.status}"
            )

            message = (
                f"Dear Parent, your child "
                f"{student.first_name} {student.last_name} "
                f"was marked as {attendance.status} "
                f"on {submission.date}. "
                f"Marked by: {teacher_name}."
            )

            if attendance.remarks:
                message += f" Remarks: {attendance.remarks}"

            # One attendance record should notify this parent
            # only once, even if approval is retried.
            existing_notification = (
                attendance.notifications
                .filter(
                    recipient=parent_user,
                    notification_type="Attendance",
                )
                .first()
            )

            if existing_notification:
                notifications_already_exist += 1
                continue

            try:
                create_notification(
                    recipient=parent_user,
                    triggered_by=request.user,
                    attendance=attendance,
                    title=title,
                    message=message,
                    notification_type="Attendance",
                )

                notifications_sent += 1

            except Exception as exc:
                # Approval remains successful. The error is
                # returned for administrative follow-up.
                notification_errors.append({
                    "student_id": student.id,
                    "student_name": (
                        f"{student.first_name} "
                        f"{student.last_name}"
                    ).strip(),
                    "error": str(exc),
                })

        return Response(
            {
                "message": "Attendance approved successfully.",
                "submission": submission.id,
                "status": submission.status,
                "reviewed_at": submission.reviewed_at,
                "notifications_sent": notifications_sent,
                "notifications_already_exist": notifications_already_exist,
                "students_without_parent": students_without_parent,
                "notification_errors": notification_errors,
            },
            status=status.HTTP_200_OK,
        )


# ============================================================
# COORDINATOR: RETURN ATTENDANCE FOR CORRECTION
# ============================================================

class ReturnAttendanceView(APIView):

    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request, submission_id):

        if request.user.role not in [
            CustomUser.Role.SUPER_ADMIN,
            CustomUser.Role.ACADEMIC_COORDINATOR,
        ]:
            return Response(
                {"error": "Only an Academic Coordinator can return attendance."},
                status=status.HTTP_403_FORBIDDEN,
            )

        note = (request.data.get("review_note") or "").strip()

        if not note:
            return Response(
                {"error": "Please provide a correction note for the teacher."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        submission = get_object_or_404(
            AttendanceSubmission.objects
            .select_for_update()
            .select_related("classroom"),
            pk=submission_id,
        )

        if not coordinator_can_access_submission(
            request.user,
            submission,
        ):
            return Response(
                {"error": "You cannot return attendance from another school."},
                status=status.HTTP_403_FORBIDDEN,
            )

        if submission.status != AttendanceSubmission.Status.PENDING:
            return Response(
                {
                    "error": (
                        "Only submissions awaiting approval "
                        "can be returned."
                    ),
                    "status": submission.status,
                },
                status=status.HTTP_409_CONFLICT,
            )

        submission.status = AttendanceSubmission.Status.RETURNED
        submission.reviewed_by = request.user
        submission.reviewed_at = timezone.now()
        submission.review_note = note

        submission.save(
            update_fields=[
                "status",
                "reviewed_by",
                "reviewed_at",
                "review_note",
                "updated_at",
            ]
        )

        return Response(
            {
                "message": "Attendance returned to the teacher for correction.",
                "submission": submission.id,
                "status": submission.status,
                "review_note": submission.review_note,
            },
            status=status.HTTP_200_OK,
        )


# ============================================================
# STUDENT ATTENDANCE HISTORY
# ============================================================

class StudentAttendanceHistoryView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request, student_id):

        user = request.user

        student = get_object_or_404(
            Student.objects.select_related(
                "classroom",
                "parent",
                "parent__user",
            ),
            pk=student_id,
        )

        student_school_id = (
            student.classroom.school_id
            if student.classroom
            else None
        )

        if user.role == CustomUser.Role.SUPER_ADMIN:
            has_access = True

        elif user.role in [
            CustomUser.Role.SCHOOL_ADMIN,
            CustomUser.Role.ACADEMIC_COORDINATOR,
        ]:
            has_access = (
                user.school_id is not None
                and student_school_id == user.school_id
            )

        elif user.role == CustomUser.Role.PARENT:
            has_access = False

            try:
                parent_profile = user.parent_profile

                has_access = (
                    parent_profile.school_id == student_school_id
                    and parent_profile.children.filter(
                        id=student.id
                    ).exists()
                )

            except ParentProfile.DoesNotExist:
                has_access = False

        elif user.role == CustomUser.Role.TEACHER:
            has_access = False

            try:
                teacher_profile = user.teacher_profile

                has_access = (
                    teacher_profile.school_id == student_school_id
                    and TeacherAssignment.objects.filter(
                        teacher=teacher_profile,
                        classroom=student.classroom,
                        is_active=True,
                    ).exists()
                )

            except TeacherProfile.DoesNotExist:
                has_access = False

        else:
            has_access = False

        if not has_access:
            return Response(
                {
                    "error": (
                        "You do not have permission to view "
                        "this student's attendance history."
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        records = (
            Attendance.objects
            .filter(
                student=student,
                submission__status__in=APPROVED_STATUSES,
                submission__classroom__school_id=student_school_id,
            )
            .select_related(
                "submission",
                "submission__classroom",
            )
            .order_by("-submission__date")
        )

        status_param = request.query_params.get("status")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")

        if status_param:
            records = records.filter(status=status_param)

        if start_date:
            records = records.filter(
                submission__date__gte=start_date
            )

        if end_date:
            records = records.filter(
                submission__date__lte=end_date
            )

        serializer = StudentAttendanceHistorySerializer(
            records,
            many=True,
        )

        total = records.count()

        present = records.filter(
            status=Attendance.Status.PRESENT
        ).count()

        absent = records.filter(
            status=Attendance.Status.ABSENT
        ).count()

        excused = records.filter(
            status=Attendance.Status.EXCUSED
        ).count()

        attendance_percentage = (
            round((present / total) * 100, 2)
            if total > 0
            else 0
        )

        return Response(
            {
                "student": {
                    "id": student.id,
                    "admission_number": student.admission_number,
                    "name": (
                        f"{student.first_name} "
                        f"{student.last_name}"
                    ).strip(),
                    "classroom": str(student.classroom),
                },
                "summary": {
                    "total_days": total,
                    "present": present,
                    "absent": absent,
                    "excused": excused,
                    "attendance_percentage": attendance_percentage,
                },
                "attendance": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


# ============================================================
# TEACHER ATTENDANCE HISTORY
# ============================================================

class TeacherAttendanceHistoryView(APIView):

    permission_classes = [IsAssignedClassTeacher]

    def get(self, request):

        teacher_profile = get_teacher_profile(request)

        if not teacher_profile:
            return Response(
                {"error": "Only teachers can view attendance history."},
                status=status.HTTP_403_FORBIDDEN,
            )

        records = (
            Attendance.objects
            .filter(
                submission__assignment__teacher=teacher_profile
            )
            .select_related(
                "student",
                "submission",
                "submission__classroom",
                "submission__assignment",
                "submission__assignment__subject",
                "submission__assignment__teacher",
                "submission__assignment__teacher__user",
                "submission__submitted_by",
            )
            .order_by(
                "-submission__date",
                "-id",
            )
        )

        classroom_id = request.query_params.get("classroom")
        status_param = request.query_params.get("status")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")

        if classroom_id:
            records = records.filter(
                submission__classroom_id=classroom_id
            )

        if status_param:
            records = records.filter(status=status_param)

        if start_date:
            records = records.filter(
                submission__date__gte=start_date
            )

        if end_date:
            records = records.filter(
                submission__date__lte=end_date
            )

        data = []

        for record in records:

            student = record.student
            submission = record.submission
            assignment = submission.assignment

            student_name = (
                f"{student.first_name or ''} "
                f"{student.last_name or ''}"
            ).strip() or f"Student #{student.id}"

            classroom_name = (
                str(submission.classroom)
                if submission.classroom
                else "Unknown Class"
            )

            subject_name = (
                assignment.subject.name
                if assignment and assignment.subject
                else ""
            )

            submitted_by = submission.submitted_by

            marked_by_name = (
                submitted_by.get_full_name()
                or submitted_by.username
                if submitted_by
                else ""
            )

            class_teacher_name = ""
            class_teacher_id = None
            is_class_teacher = False

            if assignment:

                is_class_teacher = assignment.is_class_teacher

                class_teacher = assignment.teacher

                if class_teacher:
                    class_teacher_id = class_teacher.id

                    teacher_user = getattr(
                        class_teacher,
                        "user",
                        None,
                    )

                    if teacher_user:
                        class_teacher_name = (
                            teacher_user.get_full_name()
                            or teacher_user.username
                        )

                    if not class_teacher_name:
                        class_teacher_name = (
                            getattr(
                                class_teacher,
                                "teacher_name",
                                "",
                            )
                            or getattr(
                                class_teacher,
                                "employee_number",
                                "",
                            )
                            or ""
                        )

            data.append(
                {
                    "id": record.id,
                    "submission": submission.id,
                    "date": submission.date,
                    "classroom_id": submission.classroom_id,
                    "classroom_name": classroom_name,
                    "subject_name": subject_name,
                    "student_name": student_name,
                    "admission_number": getattr(
                        student,
                        "admission_number",
                        "N/A",
                    ),
                    "status": record.status,
                    "remarks": record.remarks or "",
                    "submission_status": submission.status,
                    "marked_by_id": (
                        submitted_by.id
                        if submitted_by
                        else None
                    ),
                    "marked_by_name": marked_by_name,
                    "class_teacher_id": class_teacher_id,
                    "class_teacher_name": class_teacher_name,
                    "is_class_teacher": is_class_teacher,
                }
            )

        return Response(data, status=status.HTTP_200_OK)


# ============================================================
# ATTENDANCE REPORT
# ADMIN / ACADEMIC COORDINATOR
# ============================================================

class AttendanceReportView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request):

        if request.user.role not in [
            CustomUser.Role.SUPER_ADMIN,
            CustomUser.Role.ACADEMIC_COORDINATOR,
        ]:
            return Response(
                {"error": "Access denied."},
                status=status.HTTP_403_FORBIDDEN,
            )

        records = (
            Attendance.objects
            .filter(
                submission__status__in=APPROVED_STATUSES
            )
            .select_related(
                "student",
                "submission",
                "submission__classroom",
            )
            .order_by("-submission__date")
        )

        if request.user.role == CustomUser.Role.ACADEMIC_COORDINATOR:
            records = records.filter(
                submission__classroom__school_id=request.user.school_id
            )

        classroom_id = request.query_params.get("classroom")
        status_param = request.query_params.get("status")
        from_date = request.query_params.get("from_date")
        to_date = request.query_params.get("to_date")

        if classroom_id:
            records = records.filter(
                submission__classroom_id=classroom_id
            )

        if status_param:
            records = records.filter(status=status_param)

        if from_date:
            records = records.filter(
                submission__date__gte=from_date
            )

        if to_date:
            records = records.filter(
                submission__date__lte=to_date
            )

        data = [
            {
                "date": record.submission.date,
                "student_name": (
                    f"{record.student.first_name} "
                    f"{record.student.last_name}"
                ).strip(),
                "admission_number": record.student.admission_number,
                "class_name": str(record.submission.classroom),
                "status": record.status,
                "remarks": record.remarks or "",
            }
            for record in records
        ]

        total = records.count()

        present = records.filter(
            status=Attendance.Status.PRESENT
        ).count()

        absent = records.filter(
            status=Attendance.Status.ABSENT
        ).count()

        excused = records.filter(
            status=Attendance.Status.EXCUSED
        ).count()

        return Response(
            {
                "records": data,
                "summary": {
                    "total": total,
                    "present": present,
                    "absent": absent,
                    "excused": excused,
                },
            },
            status=status.HTTP_200_OK,
        )


# ============================================================
# ATTENDANCE AUDIT HISTORY
# ============================================================

class AttendanceAuditHistoryView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request, submission_id):

        if request.user.role not in [
            CustomUser.Role.SUPER_ADMIN,
            CustomUser.Role.ACADEMIC_COORDINATOR,
        ]:
            return Response(
                {"error": "Access denied."},
                status=status.HTTP_403_FORBIDDEN,
            )

        submission = get_object_or_404(
            AttendanceSubmission.objects.select_related("classroom"),
            pk=submission_id,
        )

        if not coordinator_can_access_submission(
            request.user,
            submission,
        ):
            return Response(
                {"error": "You cannot view audit records from another school."},
                status=status.HTTP_403_FORBIDDEN,
            )

        logs = (
            AttendanceAuditLog.objects
            .filter(attendance__submission=submission)
            .select_related(
                "attendance",
                "attendance__student",
                "changed_by",
            )
            .order_by("-changed_at")
        )

        data = []

        for log in logs:

            data.append(
                {
                    "id": log.id,
                    "attendance_id": log.attendance_id,
                    "student_id": log.attendance.student_id,
                    "student_name": (
                        f"{log.attendance.student.first_name} "
                        f"{log.attendance.student.last_name}"
                    ).strip(),
                    "changed_by": (
                        log.changed_by.get_full_name()
                        or log.changed_by.username
                        if log.changed_by
                        else "Unknown"
                    ),
                    "old_status": log.old_status,
                    "new_status": log.new_status,
                    "old_remarks": log.old_remarks,
                    "new_remarks": log.new_remarks,
                    "changed_at": log.changed_at,
                }
            )

        return Response(data, status=status.HTTP_200_OK)