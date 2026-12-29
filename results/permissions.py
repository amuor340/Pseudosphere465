
from rest_framework.permissions import BasePermission, SAFE_METHODS


# =====================================================
# Helper functions
# =====================================================

def is_super_admin(user):
    return (
        user
        and user.is_authenticated
        and getattr(user, "role", None) == "SUPER_ADMIN"
    )


def is_school_admin(user):
    return (
        user
        and user.is_authenticated
        and getattr(user, "role", None) == "SCHOOL_ADMIN"
    )


def is_academic_coordinator(user):
    return (
        user
        and user.is_authenticated
        and getattr(user, "role", None) == "ACADEMIC_COORDINATOR"
    )


def is_teacher(user):
    return (
        user
        and user.is_authenticated
        and getattr(user, "role", None) == "TEACHER"
    )


def is_admin_or_coordinator_or_teacher(user):
    """
    Allows Super Admin, Academic Coordinator and Teacher.
    School Admin is intentionally excluded here.
    """
    return (
        is_super_admin(user)
        or is_academic_coordinator(user)
        or is_teacher(user)
    )


# =====================================================
# Super Admin
# =====================================================

class IsSuperAdmin(BasePermission):
    def has_permission(self, request, view):
        return is_super_admin(request.user)


# =====================================================
# Academic Coordinator
# =====================================================

class IsAcademicCoordinator(BasePermission):
    def has_permission(self, request, view):
        return is_academic_coordinator(request.user)


# =====================================================
# Teacher
# =====================================================

class IsTeacher(BasePermission):
    def has_permission(self, request, view):
        return is_teacher(request.user)


# =====================================================
# Super Admin OR Academic Coordinator
# =====================================================

class IsAdminOrAcademicCoordinator(BasePermission):
    def has_permission(self, request, view):
        return (
            is_super_admin(request.user)
            or is_academic_coordinator(request.user)
        )


# =====================================================
# Teacher OR Academic Coordinator OR Super Admin
# School Admin: READ-ONLY, own school only
# =====================================================

class IsTeacherOrAcademicCoordinator(BasePermission):
    """
    Super Admin:
        Full access at platform level.

    Academic Coordinator:
        Access according to the view's school restrictions.

    Teacher:
        Access according to teaching assignment restrictions.

    School Admin:
        Read-only access, provided the user belongs to a school.
    """

    def has_permission(self, request, view):

        user = request.user

        if is_school_admin(user):
            return (
                request.method in SAFE_METHODS
                and user.school_id is not None
            )

        return is_admin_or_coordinator_or_teacher(user)


# =====================================================
# Assigned Teacher
# =====================================================

class IsAssignedTeacher(BasePermission):
    """
    Allows:
    - Super Admin
    - Academic Coordinator
    - Assigned Teacher

    School Admin is not allowed by this permission.
    """

    def has_permission(self, request, view):

        if (
            is_super_admin(request.user)
            or is_academic_coordinator(request.user)
        ):
            return True

        return is_teacher(request.user)

    def has_object_permission(self, request, view, obj):

        if (
            is_super_admin(request.user)
            or is_academic_coordinator(request.user)
        ):
            return True

        return _teacher_is_assigned_to_result(
            request.user,
            obj
        )


# =====================================================
# Assigned Teacher Object
# =====================================================

class IsAssignedTeacherObject(BasePermission):
    """
    Super Admin and Academic Coordinator:
        Full access according to the view's queryset.

    Teacher:
        Only assigned classroom and subject.

    School Admin:
        Not allowed to modify results.
    """

    def has_permission(self, request, view):
        return is_admin_or_coordinator_or_teacher(request.user)

    def has_object_permission(self, request, view, obj):

        if (
            is_super_admin(request.user)
            or is_academic_coordinator(request.user)
        ):
            return True

        if not is_teacher(request.user):
            return False

        return _teacher_is_assigned_to_result(
            request.user,
            obj
        )


# =====================================================
# Assignment Checker
# =====================================================

def _teacher_is_assigned_to_result(user, result):

    try:
        from assignments.models import TeacherAssignment
    except ImportError:
        return False

    try:

        assessment = result.submission.assessment

        if assessment is None:
            return False

        return TeacherAssignment.objects.filter(
            teacher__user=user,
            classroom=assessment.classroom,
            subject=assessment.subject,
            is_active=True,
        ).exists()

    except AttributeError:
        return False


# =====================================================
# Assessment Assignment Permission
# =====================================================

class IsAssignedTeacherAssessment(BasePermission):

    def has_permission(self, request, view):
        return is_admin_or_coordinator_or_teacher(request.user)

    def has_object_permission(self, request, view, assessment):

        if (
            is_super_admin(request.user)
            or is_academic_coordinator(request.user)
        ):
            return True

        if not is_teacher(request.user):
            return False

        try:
            from assignments.models import TeacherAssignment
        except ImportError:
            return False

        return TeacherAssignment.objects.filter(
            teacher__user=request.user,
            classroom=assessment.classroom,
            subject=assessment.subject,
            is_active=True,
        ).exists()


# =====================================================
# Result Submission Permission
# =====================================================

class IsAssignedTeacherSubmission(BasePermission):

    def has_permission(self, request, view):
        return is_admin_or_coordinator_or_teacher(request.user)

    def has_object_permission(self, request, view, submission):

        if (
            is_super_admin(request.user)
            or is_academic_coordinator(request.user)
        ):
            return True

        if not is_teacher(request.user):
            return False

        try:
            from assignments.models import TeacherAssignment
        except ImportError:
            return False

        if not submission.assessment:
            return False

        return TeacherAssignment.objects.filter(
            teacher__user=request.user,
            classroom=submission.assessment.classroom,
            subject=submission.assessment.subject,
            is_active=True,
        ).exists()
