
import logging

from django.db import IntegrityError, transaction

from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .models import Exam
from .serializers import ExamSerializer

from assignments.models import TeacherAssignment

from accounts.models import (
    CustomUser,
    AcademicCoordinatorProfile,
)


logger = logging.getLogger(__name__)


# =========================================================
# SCHOOL RESOLUTION
# =========================================================
def get_user_school_id(user):

    if user.role == CustomUser.Role.SUPER_ADMIN:
        return None

    if user.role == CustomUser.Role.ACADEMIC_COORDINATOR:
        try:
            profile = user.academic_coordinator_profile

            if profile.school_id:
                return profile.school_id

        except AcademicCoordinatorProfile.DoesNotExist:
            pass

    return user.school_id


# =========================================================
# PERMISSIONS
# =========================================================
class ExamAccessPermission(IsAuthenticated):

    def has_permission(self, request, view):

        if not super().has_permission(request, view):
            return False

        return request.user.role in (
            CustomUser.Role.SUPER_ADMIN,
            CustomUser.Role.SCHOOL_ADMIN,
            CustomUser.Role.ACADEMIC_COORDINATOR,
            CustomUser.Role.TEACHER,
        )


# =========================================================
# SCHOOL VALIDATION
# =========================================================
def validate_exam_school(user, classroom, subject):

    if classroom.school_id != subject.school_id:
        raise ValidationError(
            "The classroom and subject must belong to the same school."
        )

    if user.role == CustomUser.Role.SUPER_ADMIN:
        return

    school_id = get_user_school_id(user)

    if not school_id:
        raise PermissionDenied(
            "Your account is not assigned to a school."
        )

    if (
        classroom.school_id != school_id
        or subject.school_id != school_id
    ):
        raise PermissionDenied(
            "The selected classroom and subject must belong to your school."
        )


# =========================================================
# TEACHER ASSIGNMENT VALIDATION
# =========================================================
def validate_teacher_assignment(
    user,
    classroom,
    subject,
    academic_year,
    term,
):

    if user.role != CustomUser.Role.TEACHER:
        return

    try:
        teacher = user.teacher_profile
    except Exception:
        raise PermissionDenied(
            "Your teacher profile was not found."
        )

    assigned = TeacherAssignment.objects.filter(
        teacher=teacher,
        classroom=classroom,
        subject=subject,
        academic_year=str(academic_year),
        term=term,
        is_active=True,
    ).exists()

    if not assigned:
        raise PermissionDenied(
            "You are not actively assigned to this subject, "
            "class, academic year and term."
        )


# =========================================================
# BASE EXAM VIEW
# =========================================================
class BaseExamView:

    serializer_class = ExamSerializer
    permission_classes = [ExamAccessPermission]

    def get_queryset(self):

        queryset = Exam.objects.select_related(
            "classroom",
            "subject",
            "created_by",
        )

        user = self.request.user

        if user.role == CustomUser.Role.SUPER_ADMIN:
            return queryset

        school_id = get_user_school_id(user)

        if not school_id:
            logger.warning(
                "Exam queryset empty: user=%s has no school.",
                user.username,
            )
            return queryset.none()

        if user.role in (
            CustomUser.Role.SCHOOL_ADMIN,
            CustomUser.Role.ACADEMIC_COORDINATOR,
        ):

            result = queryset.filter(
                classroom__school_id=school_id,
                subject__school_id=school_id,
            )

            logger.info(
                "EXAM LIST: user=%s role=%s school=%s "
                "all_exams=%s matching_exams=%s",
                user.username,
                user.role,
                school_id,
                queryset.count(),
                result.count(),
            )

            return result

        if user.role == CustomUser.Role.TEACHER:

            return queryset.filter(
                created_by=user,
                classroom__school_id=school_id,
                subject__school_id=school_id,
            )

        return queryset.none()


# =========================================================
# CREATE EXAM
# =========================================================
class ExamCreateView(generics.CreateAPIView):

    queryset = Exam.objects.all()
    serializer_class = ExamSerializer
    permission_classes = [ExamAccessPermission]

    @transaction.atomic
    def perform_create(self, serializer):

        user = self.request.user

        classroom = serializer.validated_data["classroom"]
        subject = serializer.validated_data["subject"]

        academic_year = serializer.validated_data["academic_year"]
        term = serializer.validated_data["term"]

        validate_exam_school(
            user,
            classroom,
            subject,
        )

        validate_teacher_assignment(
            user,
            classroom,
            subject,
            academic_year,
            term,
        )

        try:
            serializer.save(created_by=user)

        except IntegrityError:
            raise ValidationError(
                "An examination with this class, subject, type, "
                "term and academic year already exists."
            )

        logger.info(
            "EXAM CREATED: id=%s user=%s classroom=%s subject=%s",
            serializer.instance.id,
            user.username,
            classroom.id,
            subject.id,
        )


# =========================================================
# LIST EXAMS
# =========================================================
class ExamListView(BaseExamView, generics.ListAPIView):
    pass


# =========================================================
# EXAM DETAILS
# =========================================================
class ExamDetailView(BaseExamView, generics.RetrieveAPIView):
    pass


# =========================================================
# UPDATE EXAM
# =========================================================
class ExamUpdateView(BaseExamView, generics.UpdateAPIView):

    @transaction.atomic
    def perform_update(self, serializer):

        user = self.request.user
        exam = self.get_object()

        if (
            user.role == CustomUser.Role.TEACHER
            and exam.created_by_id != user.id
        ):
            raise PermissionDenied(
                "You can only update examinations you created."
            )

        classroom = serializer.validated_data.get(
            "classroom",
            exam.classroom,
        )

        subject = serializer.validated_data.get(
            "subject",
            exam.subject,
        )

        academic_year = serializer.validated_data.get(
            "academic_year",
            exam.academic_year,
        )

        term = serializer.validated_data.get(
            "term",
            exam.term,
        )

        validate_exam_school(
            user,
            classroom,
            subject,
        )

        validate_teacher_assignment(
            user,
            classroom,
            subject,
            academic_year,
            term,
        )

        serializer.save()


# =========================================================
# DELETE EXAM
# =========================================================
class ExamDeleteView(BaseExamView, generics.DestroyAPIView):

    def perform_destroy(self, instance):

        user = self.request.user

        if (
            user.role == CustomUser.Role.TEACHER
            and instance.created_by_id != user.id
        ):
            raise PermissionDenied(
                "You can only delete examinations you created."
            )

        instance.delete()
