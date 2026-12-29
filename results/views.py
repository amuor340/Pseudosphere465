
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated, BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.media import student_photo_url
from schools import education
from students.models import Student

from .models import (
    GradeScale,
    AssessmentType,
    Assessment,
    LearningOutcome,
    ResultSubmission,
    Result,
    StudentResult,
    StudentTermResult,
    ReportComment,
)

from .serializers import (
    BulkResultSerializer,
    GradeScaleSerializer,
    AssessmentTypeSerializer,
    AssessmentSerializer,
    LearningOutcomeSerializer,
    ResultSubmissionSerializer,
    ResultSerializer,
    StudentResultSerializer,
    StudentTermResultSerializer,
    ReportCommentSerializer,
)

from .permissions import (
    IsTeacher,
    IsTeacherOrAcademicCoordinator,
    IsAdminOrAcademicCoordinator,
    IsAssignedTeacher,
    IsAssignedTeacherObject,
)

from .utils import (
    attendance_summary,
    report_card_staff,
    can_view_student,
    education_summary,
    school_header,
    system_for_classroom,
)

from .services import (
    process_result,
    process_submission,
)


# =====================================================
# SHARED SECURITY HELPERS
# =====================================================

def is_teacher(user):
    return getattr(user, "role", None) == "TEACHER"


def is_super_admin(user):
    return getattr(user, "role", None) == "SUPER_ADMIN"


def is_accountant(user):
    return getattr(user, "role", None) == "ACCOUNTANT"


def filter_to_teacher_assignments(
    queryset,
    user,
    classroom_lookup,
    subject_lookup,
):
    """
    Restrict a queryset to the teacher's active class/subject assignments.

    The class and subject are matched as a pair. This prevents a teacher
    assigned to Class A / English and Class B / Mathematics from gaining
    access to Class A / Mathematics.
    """
    from assignments.models import TeacherAssignment

    assignments = TeacherAssignment.objects.filter(
        teacher__user=user,
        is_active=True,
    ).values_list(
        "classroom_id",
        "subject_id",
    )

    assignment_filter = Q()
    has_assignments = False

    for classroom_id, subject_id in assignments:
        assignment_filter |= Q(
            **{
                classroom_lookup: classroom_id,
                subject_lookup: subject_id,
            }
        )
        has_assignments = True

    if not has_assignments:
        return queryset.none()

    return queryset.filter(assignment_filter).distinct()


def verify_assessment_school(user, assessment):
    if assessment is None:
        raise PermissionDenied("An assessment is required.")

    if not is_super_admin(user):
        if not user.school_id:
            raise PermissionDenied(
                "Your account has no assigned school."
            )

        if assessment.classroom.school_id != user.school_id:
            raise PermissionDenied(
                "This assessment does not belong to your school."
            )

        if assessment.subject.school_id != user.school_id:
            raise PermissionDenied(
                "This subject does not belong to your school."
            )


def verify_teacher_assignment(user, assessment):
    """
    A teacher may work on an assessment created by the Coordinator,
    provided the teacher is actively assigned to that class and subject.
    """
    from assignments.models import TeacherAssignment

    if not is_teacher(user):
        return

    assigned = TeacherAssignment.objects.filter(
        teacher__user=user,
        classroom=assessment.classroom,
        subject=assessment.subject,
        is_active=True,
    ).exists()

    if not assigned:
        raise PermissionDenied(
            "You are not assigned to this class and subject."
        )


def verify_submission_owner(user, submission):
    assessment = submission.assessment

    if assessment is None:
        raise PermissionDenied(
            "This submission has no assessment."
        )

    verify_assessment_school(user, assessment)

    if is_teacher(user):
        verify_teacher_assignment(user, assessment)


def verify_student_for_assessment(student, assessment):
    if student.classroom_id != assessment.classroom_id:
        raise PermissionDenied(
            "The selected student does not belong to this assessment's class."
        )

    if student.school_id != assessment.classroom.school_id:
        raise PermissionDenied(
            "The selected student does not belong to this assessment's school."
        )


def verify_submission_editable(submission):
    editable_statuses = [
        ResultSubmission.ApprovalStatus.DRAFT,
        ResultSubmission.ApprovalStatus.RETURNED,
    ]

    if submission.approval_status not in editable_statuses:
        raise PermissionDenied(
            "This submission is locked. Only Draft or Returned submissions "
            "can be modified."
        )


class IsNotAccountant(BasePermission):
    """
    Prevent Accountant accounts from accessing academic results endpoints.
    """

    def has_permission(self, request, view):
        return (
            request.user
            and request.user.is_authenticated
            and not is_accountant(request.user)
        )


# =====================================================
# GRADE SCALE
# =====================================================

class GradeScaleViewSet(viewsets.ModelViewSet):

    queryset = GradeScale.objects.all()
    serializer_class = GradeScaleSerializer

    filterset_fields = ["education_system"]

    permission_classes = [
        IsAuthenticated,
        IsAdminOrAcademicCoordinator,
    ]


# =====================================================
# ASSESSMENT TYPE
# =====================================================

class AssessmentTypeViewSet(viewsets.ModelViewSet):

    queryset = AssessmentType.objects.all()
    serializer_class = AssessmentTypeSerializer

    permission_classes = [
        IsAuthenticated,
        IsAdminOrAcademicCoordinator,
    ]


# =====================================================
# ASSESSMENT
# =====================================================

class AssessmentViewSet(viewsets.ModelViewSet):

    queryset = Assessment.objects.select_related(
        "subject",
        "classroom",
        "created_by",
    )

    serializer_class = AssessmentSerializer

    permission_classes = [
        IsAuthenticated,
        IsTeacherOrAcademicCoordinator,
    ]

    def get_permissions(self):
        # Assessments are created and managed by the Coordinator/Admin.
        # Teachers and School Admins may access permitted read operations.
        if self.action in [
            "create",
            "update",
            "partial_update",
            "destroy",
        ]:
            return [
                IsAuthenticated(),
                IsAdminOrAcademicCoordinator(),
            ]

        return super().get_permissions()

    def get_queryset(self):
        qs = Assessment.objects.select_related(
            "subject",
            "classroom",
            "created_by",
        )

        user = self.request.user

        if is_super_admin(user):
            return qs

        if not user.school_id:
            return qs.none()

        qs = qs.filter(
            classroom__school_id=user.school_id,
            subject__school_id=user.school_id,
        )

        if is_teacher(user):
            qs = filter_to_teacher_assignments(
                qs,
                user,
                "classroom_id",
                "subject_id",
            )

        return qs.distinct()

    def perform_create(self, serializer):
        user = self.request.user

        classroom = serializer.validated_data.get("classroom")
        subject = serializer.validated_data.get("subject")

        if not classroom or not subject:
            raise PermissionDenied(
                "A classroom and subject are required."
            )

        if not is_super_admin(user):
            if not user.school_id:
                raise PermissionDenied(
                    "Your account has no assigned school."
                )

            if (
                classroom.school_id != user.school_id
                or subject.school_id != user.school_id
            ):
                raise PermissionDenied(
                    "Classroom and subject must belong to your school."
                )

        serializer.save(created_by=user)


# =====================================================
# LEARNING OUTCOME
# =====================================================

class LearningOutcomeViewSet(viewsets.ModelViewSet):

    queryset = LearningOutcome.objects.select_related(
        "classroom",
        "subject",
    )

    serializer_class = LearningOutcomeSerializer

    permission_classes = [
        IsAuthenticated,
        IsTeacherOrAcademicCoordinator,
    ]

    def get_queryset(self):
        qs = LearningOutcome.objects.select_related(
            "classroom",
            "subject",
        )

        user = self.request.user

        if is_super_admin(user):
            return qs

        if not user.school_id:
            return qs.none()

        return qs.filter(
            classroom__school_id=user.school_id,
        )


# =====================================================
# REPORT COMMENTS
# =====================================================

class ReportCommentViewSet(viewsets.ModelViewSet):

    queryset = ReportComment.objects.select_related(
        "grade",
    )

    serializer_class = ReportCommentSerializer

    permission_classes = [
        IsAuthenticated,
        IsAdminOrAcademicCoordinator,
    ]


# =====================================================
# RESULT SUBMISSION
# =====================================================

class ResultSubmissionViewSet(viewsets.ModelViewSet):

    queryset = ResultSubmission.objects.select_related(
        "assessment",
        "assessment__classroom",
        "assessment__subject",
        "submitted_by",
        "approved_by",
    )

    serializer_class = ResultSubmissionSerializer

    permission_classes = [
        IsAuthenticated,
        IsTeacherOrAcademicCoordinator,
    ]

    def get_queryset(self):
        qs = ResultSubmission.objects.select_related(
            "assessment",
            "assessment__classroom",
            "assessment__subject",
            "submitted_by",
            "approved_by",
        )

        user = self.request.user

        if is_super_admin(user):
            return qs

        if not user.school_id:
            return qs.none()

        qs = qs.filter(
            assessment__classroom__school_id=user.school_id,
            assessment__subject__school_id=user.school_id,
        )

        if is_teacher(user):
            qs = filter_to_teacher_assignments(
                qs,
                user,
                "assessment__classroom_id",
                "assessment__subject_id",
            )

        return qs.distinct()

    def perform_create(self, serializer):
        user = self.request.user
        assessment = serializer.validated_data.get("assessment")

        verify_assessment_school(user, assessment)
        verify_teacher_assignment(user, assessment)

        # One submission per assessment. Returned submissions are edited
        # and resubmitted using the existing submission, not recreated.
        with transaction.atomic():
            locked_assessment = (
                Assessment.objects
                .select_for_update()
                .get(pk=assessment.pk)
            )

            if ResultSubmission.objects.filter(
                assessment=locked_assessment,
            ).exists():
                raise PermissionDenied(
                    "A submission already exists for this assessment. "
                    "Open the existing submission to continue editing "
                    "or resubmit it if it has been returned."
                )

            serializer.save(
                assessment=locked_assessment,
                submitted_by=user,
                approval_status=ResultSubmission.ApprovalStatus.DRAFT,
                submitted_at=None,
                approved_by=None,
                approved_at=None,
            )

    # -------------------------------------------------
    # PROTECT DIRECT SUBMISSION UPDATES
    # -------------------------------------------------

    def update(self, request, *args, **kwargs):
        return Response(
            {
                "detail": (
                    "Submission details cannot be changed directly. "
                    "Use the Submit or Return workflow actions."
                )
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def partial_update(self, request, *args, **kwargs):
        return Response(
            {
                "detail": (
                    "Submission details cannot be changed directly. "
                    "Use the Submit or Return workflow actions."
                )
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    # -------------------------------------------------
    # DELETE SUBMISSION
    # -------------------------------------------------

    def destroy(self, request, *args, **kwargs):
        with transaction.atomic():
            submission = (
                self.get_queryset()
                .select_for_update()
                .get(pk=kwargs["pk"])
            )

            verify_submission_owner(request.user, submission)
            verify_submission_editable(submission)

            submission.delete()

        return Response(
            status=status.HTTP_204_NO_CONTENT,
        )

    # -------------------------------------------------
    # SUBMIT
    # -------------------------------------------------

    @action(
        detail=True,
        methods=["post"],
        permission_classes=[
            IsAuthenticated,
            IsTeacher,
        ],
    )
    def submit(self, request, pk=None):
        with transaction.atomic():
            submission = (
                self.get_queryset()
                .select_for_update()
                .get(pk=pk)
            )

            verify_submission_owner(request.user, submission)

            allowed_statuses = [
                ResultSubmission.ApprovalStatus.DRAFT,
                ResultSubmission.ApprovalStatus.RETURNED,
            ]

            if submission.approval_status not in allowed_statuses:
                return Response(
                    {
                        "detail": (
                            "Only Draft or Returned submissions "
                            "can be submitted."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            submission.approval_status = (
                ResultSubmission.ApprovalStatus.PENDING
            )

            submission.submitted_by = request.user
            submission.submitted_at = timezone.now()

            submission.save(
                update_fields=[
                    "approval_status",
                    "submitted_by",
                    "submitted_at",
                    "updated_at",
                ]
            )

        return Response(
            {
                "message": "Results submitted successfully."
            },
            status=status.HTTP_200_OK,
        )

    # -------------------------------------------------
    # APPROVE
    # -------------------------------------------------

    @action(
        detail=True,
        methods=["post"],
        permission_classes=[
            IsAuthenticated,
            IsAdminOrAcademicCoordinator,
        ],
    )
    def approve(self, request, pk=None):
        with transaction.atomic():
            submission = (
                self.get_queryset()
                .select_for_update()
                .get(pk=pk)
            )

            if (
                submission.approval_status
                != ResultSubmission.ApprovalStatus.PENDING
            ):
                return Response(
                    {
                        "detail": (
                            "Only Pending submissions "
                            "can be approved."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            submission.approval_status = (
                ResultSubmission.ApprovalStatus.APPROVED
            )

            submission.approved_by = request.user
            submission.approved_at = timezone.now()

            submission.save(
                update_fields=[
                    "approval_status",
                    "approved_by",
                    "approved_at",
                    "updated_at",
                ]
            )

            process_submission(submission)

        return Response(
            {
                "message": (
                    "Results approved and processed successfully."
                )
            },
            status=status.HTTP_200_OK,
        )

    # -------------------------------------------------
    # RETURN RESULTS
    # -------------------------------------------------

    @action(
        detail=True,
        methods=["post"],
        permission_classes=[
            IsAuthenticated,
            IsAdminOrAcademicCoordinator,
        ],
    )
    def return_results(self, request, pk=None):
        with transaction.atomic():
            submission = (
                self.get_queryset()
                .select_for_update()
                .get(pk=pk)
            )

            if (
                submission.approval_status
                != ResultSubmission.ApprovalStatus.PENDING
            ):
                return Response(
                    {
                        "detail": (
                            "Only Pending submissions "
                            "can be returned."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            comments = request.data.get(
                "coordinator_comments",
                "",
            )

            submission.approval_status = (
                ResultSubmission.ApprovalStatus.RETURNED
            )

            submission.coordinator_comments = comments

            submission.save(
                update_fields=[
                    "approval_status",
                    "coordinator_comments",
                    "updated_at",
                ]
            )

        return Response(
            {
                "message": "Results returned successfully."
            },
            status=status.HTTP_200_OK,
        )


# =====================================================
# RESULT
# =====================================================

class ResultViewSet(viewsets.ModelViewSet):

    queryset = Result.objects.select_related(
        "student",
        "submission",
        "submission__assessment",
        "submission__assessment__subject",
        "submission__assessment__classroom",
        "grade",
    )

    serializer_class = ResultSerializer

    permission_classes = [
        IsAuthenticated,
        IsTeacherOrAcademicCoordinator,
    ]

    # -------------------------------------------------
    # QUERYSET SECURITY
    # -------------------------------------------------

    def get_queryset(self):
        qs = Result.objects.select_related(
            "student",
            "submission",
            "submission__assessment",
            "submission__assessment__subject",
            "submission__assessment__classroom",
            "grade",
        )

        user = self.request.user

        if is_super_admin(user):
            return qs

        if not user.school_id:
            return qs.none()

        qs = qs.filter(
            student__school_id=user.school_id,
            submission__assessment__classroom__school_id=user.school_id,
            submission__assessment__subject__school_id=user.school_id,
        )

        if is_teacher(user):
            qs = filter_to_teacher_assignments(
                qs,
                user,
                "submission__assessment__classroom_id",
                "submission__assessment__subject_id",
            )

        return qs.distinct()

    # -------------------------------------------------
    # PERMISSIONS
    # -------------------------------------------------

    def get_permissions(self):
        if self.action in [
            "update",
            "partial_update",
            "destroy",
        ]:
            return [
                IsAuthenticated(),
                IsAssignedTeacherObject(),
            ]

        return super().get_permissions()

    # -------------------------------------------------
    # SECURITY VALIDATION
    # -------------------------------------------------

    def _verify_teacher_assigned_to_submission(self, submission):
        verify_submission_owner(
            self.request.user,
            submission,
        )

    def _verify_result_editable(self, result):
        submission = result.submission

        verify_submission_owner(
            self.request.user,
            submission,
        )

        verify_submission_editable(submission)

        verify_student_for_assessment(
            result.student,
            submission.assessment,
        )

    def _verify_result_data(self, submission, student):
        if submission is None:
            raise PermissionDenied(
                "A result submission is required."
            )

        verify_submission_owner(
            self.request.user,
            submission,
        )

        verify_submission_editable(submission)

        verify_student_for_assessment(
            student,
            submission.assessment,
        )

    # -------------------------------------------------
    # CREATE
    # -------------------------------------------------

    def perform_create(self, serializer):
        submission = serializer.validated_data.get("submission")
        student = serializer.validated_data.get("student")

        self._verify_result_data(
            submission,
            student,
        )

        result = serializer.save(
            entered_by=self.request.user,
            last_modified_by=self.request.user,
        )

        process_result(result)

    # -------------------------------------------------
    # UPDATE
    # -------------------------------------------------

    def update(self, request, *args, **kwargs):
        with transaction.atomic():
            instance = (
                self.get_queryset()
                .select_for_update()
                .get(pk=kwargs["pk"])
            )

            self._verify_result_editable(instance)

            serializer = self.get_serializer(
                instance,
                data=request.data,
            )

            serializer.is_valid(
                raise_exception=True
            )

            new_submission = serializer.validated_data.get(
                "submission",
                instance.submission,
            )

            new_student = serializer.validated_data.get(
                "student",
                instance.student,
            )

            if (
                new_submission.pk != instance.submission_id
                or new_student.pk != instance.student_id
            ):
                raise PermissionDenied(
                    "A result cannot be moved to another submission "
                    "or student."
                )

            result = serializer.save(
                last_modified_by=request.user,
            )

            process_result(result)

        return Response(
            self.get_serializer(result).data
        )

    # -------------------------------------------------
    # PARTIAL UPDATE
    # -------------------------------------------------

    def partial_update(self, request, *args, **kwargs):
        with transaction.atomic():
            instance = (
                self.get_queryset()
                .select_for_update()
                .get(pk=kwargs["pk"])
            )

            self._verify_result_editable(instance)

            serializer = self.get_serializer(
                instance,
                data=request.data,
                partial=True,
            )

            serializer.is_valid(
                raise_exception=True
            )

            new_submission = serializer.validated_data.get(
                "submission",
                instance.submission,
            )

            new_student = serializer.validated_data.get(
                "student",
                instance.student,
            )

            if (
                new_submission.pk != instance.submission_id
                or new_student.pk != instance.student_id
            ):
                raise PermissionDenied(
                    "A result cannot be moved to another submission "
                    "or student."
                )

            result = serializer.save(
                last_modified_by=request.user,
            )

            process_result(result)

        return Response(
            self.get_serializer(result).data
        )

    # -------------------------------------------------
    # DELETE
    # -------------------------------------------------

    def destroy(self, request, *args, **kwargs):
        with transaction.atomic():
            instance = (
                self.get_queryset()
                .select_for_update()
                .get(pk=kwargs["pk"])
            )

            self._verify_result_editable(instance)

            instance.delete()

        return Response(
            status=status.HTTP_204_NO_CONTENT,
        )

    # -------------------------------------------------
    # BULK RESULT ENTRY
    # -------------------------------------------------

    @action(
        detail=False,
        methods=["post"],
        url_path="bulk",
        permission_classes=[
            IsAuthenticated,
            IsAssignedTeacher,
        ],
    )
    def bulk(self, request):
        serializer = BulkResultSerializer(
            data=request.data
        )

        serializer.is_valid(
            raise_exception=True
        )

        data = serializer.validated_data

        created = 0
        updated = 0

        with transaction.atomic():
            try:
                submission = (
                    ResultSubmission.objects
                    .select_for_update()
                    .select_related(
                        "assessment",
                        "assessment__subject",
                        "assessment__classroom",
                    )
                    .get(
                        pk=data["submission"],
                    )
                )

            except ResultSubmission.DoesNotExist:
                return Response(
                    {
                        "detail": "Result submission not found."
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )

            verify_submission_owner(
                request.user,
                submission,
            )

            verify_submission_editable(submission)

            student_ids = [
                item["student"]
                for item in data["results"]
            ]

            if len(student_ids) != len(set(student_ids)):
                raise PermissionDenied(
                    "A student can only appear once in a bulk submission."
                )

            valid_students = Student.objects.filter(
                pk__in=student_ids,
                classroom_id=submission.assessment.classroom_id,
                school_id=submission.assessment.classroom.school_id,
            )

            valid_student_ids = set(
                valid_students.values_list("pk", flat=True)
            )

            if valid_student_ids != set(student_ids):
                raise PermissionDenied(
                    "One or more selected students do not belong "
                    "to this assessment's class and school."
                )

            for item in data["results"]:
                result, was_created = Result.objects.update_or_create(
                    submission=submission,
                    student_id=item["student"],
                    defaults={
                        "status": item["status"],
                        "marks": item.get("marks"),
                        "remarks": item.get("remarks", ""),
                        "entered_by": request.user,
                        "last_modified_by": request.user,
                    },
                )

                process_result(result)

                if was_created:
                    created += 1
                else:
                    updated += 1

        return Response(
            {
                "message": "Bulk results saved successfully.",
                "created": created,
                "updated": updated,
                "total": created + updated,
            },
            status=status.HTTP_200_OK,
        )


# =====================================================
# STUDENT RESULT
# =====================================================

class StudentResultViewSet(viewsets.ReadOnlyModelViewSet):

    queryset = StudentResult.objects.select_related(
        "student",
        "subject",
        "grade",
        "classroom",
    )

    serializer_class = StudentResultSerializer

    permission_classes = [
        IsAuthenticated,
        IsNotAccountant,
    ]

    filter_backends = [
        filters.SearchFilter,
        filters.OrderingFilter,
    ]

    search_fields = [
        "student__first_name",
        "student__last_name",
        "student__admission_no",
        "subject__name",
    ]

    ordering_fields = [
        "average_score",
        "total_score",
        "subject_position",
    ]

    ordering = [
        "student__first_name",
    ]

    def get_queryset(self):
        qs = StudentResult.objects.select_related(
            "student",
            "classroom",
            "subject",
            "grade",
        )

        user = self.request.user

        if is_super_admin(user):
            return qs

        if not user.school_id:
            return qs.none()

        return qs.filter(
            student__school_id=user.school_id,
        )


# =====================================================
# STUDENT TERM RESULT
# =====================================================

class StudentTermResultViewSet(viewsets.ReadOnlyModelViewSet):

    queryset = StudentTermResult.objects.select_related(
        "student",
        "classroom",
        "overall_grade",
    )

    serializer_class = StudentTermResultSerializer

    permission_classes = [
        IsAuthenticated,
        IsNotAccountant,
    ]

    filter_backends = [
        filters.SearchFilter,
        filters.OrderingFilter,
    ]

    search_fields = [
        "student__first_name",
        "student__last_name",
        "student__admission_no",
    ]

    ordering_fields = [
        "average_marks",
        "position",
    ]

    ordering = [
        "position",
    ]

    def get_queryset(self):
        qs = StudentTermResult.objects.select_related(
            "student",
            "classroom",
            "overall_grade",
        )

        user = self.request.user

        if is_super_admin(user):
            return qs

        if not user.school_id:
            return qs.none()

        return qs.filter(
            student__school_id=user.school_id,
        )

    # -------------------------------------------------
    # REPORT CARD
    # -------------------------------------------------

    @action(
        detail=True,
        methods=["get"],
        permission_classes=[
            IsAuthenticated,
            IsNotAccountant,
        ],
    )
    def report_card(self, request, pk=None):
        term_result = self.get_object()

        subject_results = (
            StudentResult.objects
            .filter(
                student=term_result.student,
                classroom=term_result.classroom,
                term=term_result.term,
                academic_year=term_result.academic_year,
            )
            .select_related(
                "subject",
                "grade",
            )
        )

        serializer = StudentResultSerializer(
            subject_results,
            many=True,
        )

        return Response(
            {
                "school": school_header(
                    term_result.student.school,
                    request,
                ),

                "student": str(
                    term_result.student
                ),

                "classroom": str(
                    term_result.classroom
                ),

                "term": term_result.term,

                "academic_year": term_result.academic_year,

                "overall_grade": (
                    term_result.overall_grade.level
                    if term_result.overall_grade
                    else None
                ),

                "cbc_code": term_result.cbc_code,

                "cbc_description": term_result.cbc_description,

                "total_marks": term_result.total_marks,

                "average_marks": term_result.average_marks,

                "position": term_result.position,

                "total_subjects": term_result.total_subjects,

                "attendance_percentage": (
                    term_result.attendance_percentage
                ),

                "class_teacher_comment": (
                    term_result.class_teacher_comment
                ),

                "headteacher_comment": (
                    term_result.headteacher_comment
                ),

                "subjects": serializer.data,
            }
        )


# =====================================================
# STUDENT REPORT CARD API
# =====================================================

class StudentReportCardAPIView(APIView):

    permission_classes = [
        IsAuthenticated,
        IsNotAccountant,
    ]

    def get(
        self,
        request,
        student_id,
        academic_year,
        term,
    ):
        try:
            student = Student.objects.select_related(
                "classroom",
                "school",
                "parent",
            ).get(
                pk=student_id,
            )

        except Student.DoesNotExist:
            return Response(
                {
                    "detail": "Student not found."
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        if not can_view_student(request.user, student):
            return Response(
                {
                    "detail": "Student not found."
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        system = system_for_classroom(
            student.classroom
        )

        # ---------------------------------------------
        # SUBJECT RESULTS
        # ---------------------------------------------

        subjects = (
            StudentResult.objects
            .filter(
                student=student,
                academic_year=academic_year,
                term=term,
            )
            .select_related(
                "subject",
                "grade",
                "classroom",
            )
            .order_by(
                "subject__name"
            )
        )

        # ---------------------------------------------
        # OVERALL TERM RESULT
        # ---------------------------------------------

        try:
            summary = (
                StudentTermResult.objects
                .select_related(
                    "overall_grade",
                    "classroom",
                )
                .get(
                    student=student,
                    academic_year=academic_year,
                    term=term,
                )
            )

        except StudentTermResult.DoesNotExist:
            summary = None

        # ---------------------------------------------
        # STUDENT INFORMATION
        # ---------------------------------------------

        student_data = {
            "id": student.id,

            "name": str(student),

            "photo": student_photo_url(
                request,
                student,
            ),

            "admission_number": (
                getattr(
                    student,
                    "admission_number",
                    getattr(
                        student,
                        "admission_no",
                        None,
                    ),
                )
            ),

            "assessment_number": (
                getattr(
                    student,
                    "assessment_number",
                    None,
                )
            ),

            "classroom": (
                str(student.classroom)
                if getattr(
                    student,
                    "classroom",
                    None,
                )
                else None
            ),
        }

        student_data["class_teacher"] = (
            report_card_staff(student)["class_teacher"]
        )

        student_data["attendance"] = attendance_summary(
            student,
            academic_year,
            term,
        )

        # ---------------------------------------------
        # SUBJECT INFORMATION
        # ---------------------------------------------

        subject_data = []

        for item in subjects:
            subject_data.append(
                {
                    "id": item.id,

                    "subject": item.subject.name,

                    "total_score": item.total_score,

                    "average_score": item.average_score,

                    "grade": (
                        item.grade.level
                        if item.grade
                        else None
                    ),

                    "cbc_code": item.cbc_code,

                    "cbc_description": item.cbc_description,

                    "points": education.points_for(
                        system,
                        item.average_score,
                    ),

                    "subject_position": item.subject_position,

                    "highest_score": item.highest_score,

                    "lowest_score": item.lowest_score,

                    "class_average": item.class_average,

                    "learners_assessed": item.learners_assessed,

                    "teacher_comment": item.teacher_comment,
                }
            )

        # ---------------------------------------------
        # SUMMARY
        # ---------------------------------------------

        summary_data = None

        if summary:
            summary_data = {
                "total_marks": summary.total_marks,

                "average_marks": summary.average_marks,

                "overall_grade": (
                    summary.overall_grade.level
                    if summary.overall_grade
                    else None
                ),

                "cbc_code": summary.cbc_code,

                "cbc_description": summary.cbc_description,

                "position": summary.position,

                "total_subjects": summary.total_subjects,

                "attendance_percentage": (
                    summary.attendance_percentage
                ),

                "class_teacher_comment": (
                    summary.class_teacher_comment
                ),

                "headteacher_comment": (
                    summary.headteacher_comment
                ),
            }

        return Response(
            {
                "school": school_header(
                    student.school,
                    request,
                ),

                "education_system": education_summary(
                    system
                ),

                "academic_coordinator": (
                    report_card_staff(student)["academic_coordinator"]
                ),

                "student": student_data,

                "academic_year": academic_year,

                "term": term,

                "subjects": subject_data,

                "summary": summary_data,
            },
            status=status.HTTP_200_OK,
        )
