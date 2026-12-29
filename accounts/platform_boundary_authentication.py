from rest_framework import status as http_status
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework_simplejwt.authentication import JWTAuthentication


class SubscriptionRequired(APIException):
    """Returned (403) when a school's subscription is expired or the school is suspended."""
    status_code = http_status.HTTP_403_FORBIDDEN
    default_detail = "Your school's subscription has expired."

    def __init__(self, message, code):
        super().__init__(detail={"detail": message, "code": code})


class PlatformBoundaryJWTAuthentication(JWTAuthentication):
    """
    Keep platform-level SUPER_ADMIN accounts out of school-operational APIs.
    Platform administration is served through /api/schools/ and messaging APIs.
    """
    SCHOOL_OPERATIONAL_PREFIXES = (
        "/api/students/",
        "/api/classes/",
        "/api/subjects/",
        "/api/assignments/",
        "/api/timetable/",
        "/api/attendance/",
        "/api/exams/",
        "/api/results/",
        "/api/reports/",
        "/api/fees/",
        "/api/parents/",
        "/api/dashboard/",
        "/api/anouncements/",
        "/api/accounts/users/",
        "/api/accounts/parents/",
        "/api/accounts/teacher-profiles/",
        "/api/accounts/student-profile/",
        "/api/accounts/student-profilesmoan/",
        "/api/accounts/coordinator-profile/",
        "/api/accounts/teacher-profile/",
        "/api/accounts/accountant-profile/",
        "/api/accounts/parent-profile/",
        "/api/accounts/register/",
        "/api/accounts/reset-password/",
    )

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None

        user, validated_token = result
        from .portal import apply_active_role
        user = apply_active_role(user, validated_token)
        path = request.path_info
        if getattr(user, "role", None) == "SUPER_ADMIN" and path.startswith(self.SCHOOL_OPERATIONAL_PREFIXES):
            raise PermissionDenied(
                "The Pseudosphere System Admin cannot access school-operational APIs. "
                "Use the platform dashboard and school messaging tools instead."
            )
        self._enforce_subscription(request, user, path)
        return user, validated_token

    # Pages a school must still reach while locked out, so it can see its status and renew.
    SUBSCRIPTION_EXEMPT_PREFIXES = (
        "/api/schools/my-school/",
        "/api/schools/my-subscription/",
        "/api/schools/subscription/",
        "/api/accounts/profile",
        "/api/accounts/logout",
        "/api/accounts/token",
        "/api/accounts/password",
        "/api/notifiations/",
    )

    def _enforce_subscription(self, request, user, path):
        """Block or make read-only the school's users when its subscription lapsed. Data is never touched."""
        if getattr(user, "role", None) == "SUPER_ADMIN" or not getattr(user, "school_id", None):
            return
        if path.startswith(self.SUBSCRIPTION_EXEMPT_PREFIXES):
            return
        from schools.models import School
        from schools.subscription import access_state

        school = School.objects.filter(pk=user.school_id).first()
        if school is None:
            return
        state = access_state(school)
        if state["blocked"]:
            raise SubscriptionRequired(state["message"], state["code"])
        if state["read_only"] and request.method not in ("GET", "HEAD", "OPTIONS"):
            raise SubscriptionRequired(state["message"], state["code"])
