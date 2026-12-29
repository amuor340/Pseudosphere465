"""Portal switching for staff who are also parents (e.g. a teacher whose child studies at the same school).

The account keeps its real role in the database. A token carrying ``active_role=PARENT`` makes that
request behave as the parent portal; ``CustomUser.save`` never persists the temporary role.
All data stays scoped to the user's own school and to the learners linked to their parent profile.
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .models import CustomUser
from .serializers import UserSerializer

PARENT = CustomUser.Role.PARENT
STAFF_ROLES = {
    CustomUser.Role.SCHOOL_ADMIN,
    CustomUser.Role.ACADEMIC_COORDINATOR,
    CustomUser.Role.ACCOUNTANT,
    CustomUser.Role.TEACHER,
}


def has_linked_children(user):
    """True when the (non-platform) user is the guardian of at least one learner in their own school."""
    if not user.school_id:
        return False
    profile = getattr(user, "parent_profile", None)
    if profile is None:
        return False
    from students.models import Student

    return Student.objects.filter(parent=profile, school_id=user.school_id).exists()


def can_switch_portal(user):
    real_role = getattr(user, "_real_role", user.role)
    return real_role in STAFF_ROLES and has_linked_children(user)


def apply_active_role(user, token):
    """Called by the JWT authentication: honour an ``active_role`` claim only if it is still allowed."""
    if token is None or token.get("active_role") != PARENT or user.role == PARENT:
        return user
    if user.role in STAFF_ROLES and has_linked_children(user):
        user._real_role = user.role
        user.role = PARENT
    return user


class SwitchPortalView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        real_role = getattr(user, "_real_role", user.role)
        target = str(request.data.get("portal", "")).upper()
        if target not in ("PARENT", "STAFF"):
            return Response({"portal": ["Choose PARENT or STAFF."]}, status=status.HTTP_400_BAD_REQUEST)
        if not can_switch_portal(user):
            return Response({"detail": "This account has no linked children, so there is no parent portal to switch to."},
                            status=status.HTTP_403_FORBIDDEN)
        # Re-read the real account so the response is not affected by the in-memory role.
        real = CustomUser.objects.get(pk=user.pk)
        refresh = RefreshToken.for_user(real)
        if target == "PARENT":
            refresh["active_role"] = PARENT
            real._real_role = real.role
            real.role = PARENT
        data = UserSerializer(real, context={"request": request}).data
        data["role"] = PARENT if target == "PARENT" else real_role
        return Response({"refresh": str(refresh), "access": str(refresh.access_token), "user": data})
