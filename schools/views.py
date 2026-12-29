"""
Safaricom Daraja (M-Pesa) client.

School fee payments use each school's own M-Pesa credentials.
Pseudosphere subscription payments use platform credentials.

The two payment systems have separate callback URLs.
Secrets are never logged or returned by an API.
"""

import base64
import logging
import uuid
from decimal import Decimal
from dataclasses import dataclass

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import education, locations
from .models import (
    School,
    SchoolPaymentConfig,
    SchoolSubscription,
    SchoolSubscriptionPricing,
    SubscriptionPayment,
    assign_registration_number,
)
from .serializers import (
    SchoolRegistrationSerializer,
    SchoolSerializer,
    SchoolSettingsSerializer,
)
from .subscription import (
    access_state,
    current_subscription,
    extend_subscription,
    grace_days,
)
from fees.services import DarajaService, MpesaConfig
from notifiations.models import Notification

User = get_user_model()

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MpesaConfig:
    consumer_key: str
    consumer_secret: str
    shortcode: str
    passkey: str
    environment: str = "sandbox"
    callback_url: str = ""

    @classmethod
    def platform(cls, callback_url=None):
        """Pseudosphere subscription payment configuration."""
        return cls(
            consumer_key=settings.MPESA_CONSUMER_KEY,
            consumer_secret=settings.MPESA_CONSUMER_SECRET,
            shortcode=settings.MPESA_SHORTCODE,
            passkey=settings.MPESA_PASSKEY,
            environment=settings.MPESA_ENVIRONMENT,
            callback_url=(
                callback_url
                or settings.SUBSCRIPTION_MPESA_CALLBACK_URL
            ),
        )

    @classmethod
    def for_school(cls, school):
        """School-specific parent fee collection configuration."""
        config = (
            getattr(school, "payment_config", None)
            if school else None
        )

        if (
            not config
            or not config.is_active
            or config.provider != "MPESA"
        ):
            return None

        if not all([
            config.consumer_key,
            config.consumer_secret,
            config.shortcode,
            config.passkey,
        ]):
            return None

        return cls(
            consumer_key=config.consumer_key,
            consumer_secret=config.consumer_secret,
            shortcode=config.shortcode,
            passkey=config.passkey,
            environment=config.environment,
            callback_url=settings.SCHOOL_MPESA_CALLBACK_URL,
        )


class DarajaService:

    @staticmethod
    def base_url(config):
        if (config.environment or "").lower() == "production":
            return "https://api.safaricom.co.ke"

        return "https://sandbox.safaricom.co.ke"

    @classmethod
    def get_access_token(cls, config):
        if not config:
            raise ValueError("M-Pesa configuration is missing.")

        response = requests.get(
            (
                f"{cls.base_url(config)}"
                "/oauth/v1/generate?grant_type=client_credentials"
            ),
            auth=(
                config.consumer_key,
                config.consumer_secret,
            ),
            timeout=30,
        )

        if not response.ok:
            logger.error(
                "Daraja OAuth HTTP error. Status=%s Body=%s",
                response.status_code,
                response.text[:1000],
            )

        response.raise_for_status()

        data = response.json()
        token = data.get("access_token")

        if not token:
            raise ValueError(
                "Daraja did not return an access token."
            )

        return token

    @staticmethod
    def generate_password(config):
        # Daraja requires the timestamp in Kenyan local time.
        timestamp = timezone.localtime(
            timezone.now()
        ).strftime("%Y%m%d%H%M%S")

        raw_password = (
            f"{config.shortcode}"
            f"{config.passkey}"
            f"{timestamp}"
        )

        password = base64.b64encode(
            raw_password.encode()
        ).decode()

        return password, timestamp

    @classmethod
    def stk_push(
        cls,
        config,
        phone_number,
        amount,
        account_reference,
        transaction_desc,
    ):
        if config is None:
            raise ValueError(
                "M-Pesa configuration is not available."
            )

        if not config.callback_url:
            raise ValueError(
                "M-Pesa callback URL is not configured."
            )

        if not all([
            config.consumer_key,
            config.consumer_secret,
            config.shortcode,
            config.passkey,
        ]):
            raise ValueError(
                "M-Pesa credentials are incomplete."
            )

        account_reference = str(account_reference).strip()
        transaction_desc = str(transaction_desc).strip()

        if not account_reference or len(account_reference) > 12:
            raise ValueError(
                "Account reference must contain 1 to 12 characters."
            )

        if not transaction_desc or len(transaction_desc) > 13:
            raise ValueError(
                "Transaction description must contain 1 to 13 characters."
            )

        amount = int(amount)

        if amount < 1:
            raise ValueError(
                "M-Pesa payment amount must be at least KES 1."
            )

        token = cls.get_access_token(config)
        password, timestamp = cls.generate_password(config)

        url = (
            f"{cls.base_url(config)}"
            "/mpesa/stkpush/v1/processrequest"
        )

        payload = {
            "BusinessShortCode": config.shortcode,
            "Password": password,
            "Timestamp": timestamp,
            "TransactionType": "CustomerPayBillOnline",
            "Amount": amount,
            "PartyA": phone_number,
            "PartyB": config.shortcode,
            "PhoneNumber": phone_number,
            "CallBackURL": config.callback_url,
            "AccountReference": account_reference,
            "TransactionDesc": transaction_desc,
        }

        response = requests.post(
            url,
            json=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            timeout=30,
        )

        if not response.ok:
            # Do not log the request payload, password or token.
            logger.error(
                "Daraja STK Push HTTP error. "
                "Status=%s Response=%s",
                response.status_code,
                response.text[:1500],
            )

        response.raise_for_status()

        return response.json()

    @classmethod
    def verify_stk_success(cls, config, checkout_request_id):
        """
        Verify a payment directly with Safaricom.

        Returns:
            ("success", description)
            ("failed", description)
            ("unknown", description)
        """
        if config is None:
            return (
                "unknown",
                "No payment configuration is available.",
            )

        try:
            token = cls.get_access_token(config)
            password, timestamp = cls.generate_password(config)

            response = requests.post(
                (
                    f"{cls.base_url(config)}"
                    "/mpesa/stkpushquery/v1/query"
                ),
                json={
                    "BusinessShortCode": config.shortcode,
                    "Password": password,
                    "Timestamp": timestamp,
                    "CheckoutRequestID": checkout_request_id,
                },
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                timeout=30,
            )

            if not response.ok:
                logger.error(
                    "Daraja STK query HTTP error. "
                    "Status=%s Response=%s",
                    response.status_code,
                    response.text[:1000],
                )

            response.raise_for_status()
            data = response.json()

        except Exception as exc:
            logger.warning(
                "Daraja verification failed. ErrorType=%s",
                exc.__class__.__name__,
            )

            return (
                "unknown",
                "Could not verify the payment with the provider.",
            )

        if str(data.get("ResponseCode")) != "0":
            return (
                "unknown",
                data.get("errorMessage")
                or data.get("ResponseDescription")
                or "Provider could not confirm the payment.",
            )

        result_code = str(data.get("ResultCode", ""))

        if result_code == "0":
            return (
                "success",
                data.get("ResultDesc", ""),
            )

        if result_code == "":
            return (
                "unknown",
                "Payment result is not available yet.",
            )

        return (
            "failed",
            data.get(
                "ResultDesc",
                "Payment was not completed.",
            ),
        )


# ---------------------------------------------------------------------------
# Serializers used only by the platform/subscription views below.
# ---------------------------------------------------------------------------

from rest_framework import serializers  # noqa: E402


class _SubscriptionPricingSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    currency = serializers.ChoiceField(choices=["KES", "SSP"])
    months = serializers.IntegerField(min_value=1, default=1)
    is_active = serializers.BooleanField(default=True)
    manual_payment_instructions = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class _SubscriptionPaymentSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    school = serializers.UUIDField(read_only=True)
    school_name = serializers.CharField(source="school.name", read_only=True)
    country = serializers.CharField(source="school.country", read_only=True)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    currency = serializers.CharField(read_only=True)
    months = serializers.IntegerField(read_only=True)
    method = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    reference = serializers.CharField(read_only=True, allow_blank=True)
    checkout_request_id = serializers.CharField(read_only=True, allow_blank=True)
    result_description = serializers.CharField(read_only=True, allow_blank=True)
    created_at = serializers.DateTimeField(read_only=True)
    paid_at = serializers.DateTimeField(read_only=True, allow_null=True)


# ---------------------------------------------------------------------------
# Education / location reference data
# ---------------------------------------------------------------------------

class EducationFamiliesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(education.family_catalog())


class EducationSystemsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(education.system_catalog())


class LocationsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(locations.location_catalog())


class StarterSubjectsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(education.STARTER_SUBJECTS)


# ---------------------------------------------------------------------------
# School self-service
# ---------------------------------------------------------------------------

class MySchoolView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        school = getattr(request.user, "school", None)
        if school is None:
            return Response(
                {"detail": "No school is linked to this account."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(SchoolSerializer(school).data)


class MySubscriptionView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        school = getattr(request.user, "school", None)
        if school is None:
            return Response(
                {"detail": "No school is linked to this account."},
                status=status.HTTP_404_NOT_FOUND,
            )
        pricing = SchoolSubscriptionPricing.objects.filter(school=school).first()
        payments = SubscriptionPayment.objects.filter(school=school).select_related("school")
        return Response({
            "school": str(school.pk),
            "country": school.country,
            "state": access_state(school),
            "pricing": _SubscriptionPricingSerializer(pricing).data if pricing else None,
            "payments": _SubscriptionPaymentSerializer(payments, many=True).data,
        })


class SchoolPaymentConfigView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        school = getattr(request.user, "school", None)
        if school is None:
            return Response(
                {"detail": "No school is linked to this account."},
                status=status.HTTP_404_NOT_FOUND,
            )
        config = getattr(school, "payment_config", None)
        if config is None:
            return Response(
                {"detail": "No payment configuration."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response({
            "provider": config.provider,
            "environment": config.environment,
            "shortcode": config.shortcode,
            "is_active": config.is_active,
            "updated_at": config.updated_at,
        })

    def put(self, request):
        school = getattr(request.user, "school", None)
        if school is None:
            return Response(
                {"detail": "No school is linked to this account."},
                status=status.HTTP_404_NOT_FOUND,
            )
        config, _ = SchoolPaymentConfig.objects.update_or_create(
            school=school,
            defaults={
                "provider": request.data.get("provider", SchoolPaymentConfig.Provider.MANUAL),
                "environment": request.data.get("environment", "sandbox"),
                "shortcode": request.data.get("shortcode", ""),
                "consumer_key": request.data.get("consumer_key", ""),
                "consumer_secret": request.data.get("consumer_secret", ""),
                "passkey": request.data.get("passkey", ""),
                "is_active": bool(request.data.get("is_active", True)),
            },
        )
        return Response({
            "provider": config.provider,
            "environment": config.environment,
            "shortcode": config.shortcode,
            "is_active": config.is_active,
            "updated_at": config.updated_at,
        })


# ---------------------------------------------------------------------------
# School registration
# ---------------------------------------------------------------------------

class SchoolRegistrationView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = SchoolRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            school = School.objects.create(
                name=data["school_name"],
                email=data["school_email"],
                phone=data["school_phone"],
                category=data.get("category", ""),
                country=data["country"],
                region=data["region"],
                town=data["town"],
                address=data.get("address", ""),
                education_systems=data["education_systems"],
                status=School.Status.PENDING,
            )
            User.objects.create_user(
                username=data["admin_username"],
                email=data["admin_email"],
                password=data["admin_password"],
                first_name=data["admin_first_name"],
                last_name=data["admin_last_name"],
                role="SCHOOL_ADMIN",
                school=school,
                is_active=False,
            )

        root_admins = User.objects.filter(role="SUPER_ADMIN", school__isnull=True)
        for root in root_admins:
            Notification.objects.create(
                recipient=root,
                triggered_by=None,
                notification_type=Notification.NotificationType.GENERAL,
                title="New school registration",
                message=(
                    f"A new school '{school.name}' ({school.email}) "
                    "is pending approval."
                ),
            )

        return Response(
            {
                "id": str(school.id),
                "status": school.status,
                "message": "Registration submitted. Awaiting platform approval.",
            },
            status=status.HTTP_201_CREATED,
        )


# ---------------------------------------------------------------------------
# School management (platform + school-scoped)
# ---------------------------------------------------------------------------

class SchoolViewSet(viewsets.ModelViewSet):
    queryset = School.objects.all().order_by("name")
    serializer_class = SchoolSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("approve", "reject"):
            from .permissions import IsPlatformSuperAdmin
            return [IsPlatformSuperAdmin()]
        if self.action == "list":
            from .permissions import IsPlatformSuperAdmin
            return [IsPlatformSuperAdmin()]
        return super().get_permissions()

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action == "list":
            school_status = self.request.query_params.get("status")
            if school_status:
                qs = qs.filter(status=school_status.upper())
        user = self.request.user
        role = getattr(user, "role", None)
        if role == "SUPER_ADMIN":
            return qs
        if role in (
            "SCHOOL_ADMIN", "ACCOUNTANT", "TEACHER", "ACADEMIC_COORDINATOR",
        ):
            return qs.filter(id=user.school_id) if user.school_id else qs.none()
        return qs.none()

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        school = self.get_object()
        if school.status != School.Status.PENDING.value:
            return Response(
                {"detail": "Only pending schools can be approved."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            school.status = School.Status.APPROVED
            school.approved_at = timezone.now()
            school.reviewed_by = request.user
            school.save(
                update_fields=[
                    "status", "approved_at", "reviewed_by", "updated_at",
                ]
            )
            assign_registration_number(school)
            admin = User.objects.filter(
                school=school, role="SCHOOL_ADMIN"
            ).first()
            if admin:
                admin.is_active = True
                admin.save(update_fields=["is_active"])
            extend_subscription(school, months=1, by=request.user, note="Free trial on approval")

        admin = User.objects.filter(school=school, role="SCHOOL_ADMIN").first()
        if admin:
            Notification.objects.create(
                recipient=admin,
                triggered_by=request.user,
                notification_type=Notification.NotificationType.GENERAL,
                title="School approved",
                message=f"Your school '{school.name}' has been approved. Subscription started.",
            )

        return Response({
            "id": str(school.id),
            "status": school.status,
            "registration_number": school.registration_number,
            "message": "School approved.",
        })

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        school = self.get_object()
        if school.status != School.Status.PENDING.value:
            return Response(
                {"detail": "Only pending schools can be rejected."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        reason = (request.data.get("reason") or "").strip()
        if not reason:
            return Response(
                {"detail": "A rejection reason is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            school.status = School.Status.REJECTED
            school.rejection_reason = reason
            school.reviewed_by = request.user
            school.reviewed_at = timezone.now()
            school.save(
                update_fields=[
                    "status", "rejection_reason", "reviewed_by",
                    "reviewed_at", "updated_at",
                ]
            )

        admin = User.objects.filter(school=school, role="SCHOOL_ADMIN").first()
        if admin:
            Notification.objects.create(
                recipient=admin,
                triggered_by=request.user,
                notification_type=Notification.NotificationType.GENERAL,
                title="School registration rejected",
                message=(
                    f"Your school '{school.name}' was not approved. "
                    f"Reason: {reason}"
                ),
            )

        return Response({
            "id": str(school.id),
            "status": school.status,
            "message": "School rejected.",
        })

    @action(detail=False, methods=["get", "put", "patch"], url_path="settings")
    def school_settings(self, request):
        school = getattr(request.user, "school", None)
        if school is None:
            return Response(
                {"detail": "No school is linked to this account."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if request.method == "GET":
            return Response(SchoolSettingsSerializer(school).data)
        serializer = SchoolSettingsSerializer(
            instance=school, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(SchoolSerializer(school).data)


# ---------------------------------------------------------------------------
# Platform: subscription pricing
# ---------------------------------------------------------------------------

class PlatformSubscriptionPricingView(APIView):
    permission_classes = [IsAuthenticated]

    def _require_super_admin(self, request):
        user = request.user
        if not (
            user.is_authenticated
            and getattr(user, "role", None) == "SUPER_ADMIN"
            and getattr(user, "school_id", None) is None
        ):
            return Response(
                {"detail": "Only the platform administrator can perform this action."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def get(self, request, pk=None):
        blocked = self._require_super_admin(request)
        if blocked is not None:
            return blocked
        if pk is not None:
            pricing = SchoolSubscriptionPricing.objects.filter(school_id=pk).first()
            if pricing is None:
                return Response({
                    "id": None,
                    "amount": "0.00",
                    "currency": "SSP" if School.objects.filter(pk=pk, country__iexact="South Sudan").exists() else "KES",
                    "months": 1,
                    "is_active": False,
                    "manual_payment_instructions": "",
                })
            return Response(_SubscriptionPricingSerializer(pricing).data)
        pricings = SchoolSubscriptionPricing.objects.select_related("school").all()
        return Response(_SubscriptionPricingSerializer(pricings, many=True).data)

    def post(self, request):
        blocked = self._require_super_admin(request)
        if blocked is not None:
            return blocked
        serializer = _SubscriptionPricingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        school_id = request.data.get("school")
        if not school_id:
            return Response(
                {"detail": "school is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            school = School.objects.get(pk=school_id)
        except School.DoesNotExist:
            return Response(
                {"detail": "School not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        pricing, _ = SchoolSubscriptionPricing.objects.update_or_create(
            school=school,
            defaults={
                "amount": data["amount"],
                "currency": data["currency"],
                "months": data.get("months", 1),
                "is_active": data.get("is_active", True),
                "manual_payment_instructions": data.get("manual_payment_instructions", ""),
                "updated_by": request.user,
            },
        )
        return Response(_SubscriptionPricingSerializer(pricing).data, status=status.HTTP_201_CREATED)

    def put(self, request, pk=None):
        blocked = self._require_super_admin(request)
        if blocked is not None:
            return blocked
        if pk is None:
            return Response(
                {"detail": "Pricing ID is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            school = School.objects.get(pk=pk)
        except School.DoesNotExist:
            return Response(
                {"detail": "School not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = _SubscriptionPricingSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        pricing = SchoolSubscriptionPricing.objects.filter(school=school).first()
        pricing, _ = SchoolSubscriptionPricing.objects.update_or_create(
            school=school,
            defaults={
                "amount": data.get("amount", pricing.amount if pricing else "0.00"),
                "currency": data.get("currency", pricing.currency if pricing else "KES"),
                "months": data.get("months", pricing.months if pricing else 1),
                "is_active": data.get("is_active", pricing.is_active if pricing else True),
                "manual_payment_instructions": data.get(
                    "manual_payment_instructions",
                    pricing.manual_payment_instructions if pricing else "",
                ),
                "updated_by": request.user,
            },
        )
        return Response(_SubscriptionPricingSerializer(pricing).data)
        return Response(_SubscriptionPricingSerializer(pricing).data)


# ---------------------------------------------------------------------------
# Platform: earnings & pending subscription payments
# ---------------------------------------------------------------------------

class PlatformEarningsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        if not (
            user.is_authenticated
            and getattr(user, "role", None) == "SUPER_ADMIN"
            and getattr(user, "school_id", None) is None
        ):
            return Response(
                {"detail": "Only the platform administrator can perform this action."},
                status=status.HTTP_403_FORBIDDEN,
            )
        payments = SubscriptionPayment.objects.select_related("school").all()
        successful = payments.filter(status=SubscriptionPayment.Status.SUCCESS)
        totals = successful.aggregate(
            total=Sum("amount"),
            count=Count("id"),
        )
        by_currency = {
            row["currency"]: row["total"]
            for row in successful.values("currency").annotate(total=Sum("amount"))
        }
        from django.db.models.functions import TruncMonth
        monthly = [
            {"currency": row["currency"], "month": row["month"].strftime("%Y-%m"), "total": row["total"]}
            for row in successful.filter(paid_at__isnull=False)
            .annotate(month=TruncMonth("paid_at"))
            .values("month", "currency").annotate(total=Sum("amount")).order_by("month")
        ]
        subscriptions = [
            {
                "id": row.pk,
                "school": str(row.school_id),
                "school_name": row.school.name,
                "country": row.school.country,
                "plan_name": row.plan_name,
                "starts_on": row.starts_on,
                "expires_on": row.expires_on,
                "status": row.status,
            }
            for row in SchoolSubscription.objects.select_related("school").all()
        ]
        return Response({
            "total_earnings": totals["total"] or 0,
            "total_payments": totals["count"] or 0,
            "by_currency": by_currency,
            "monthly": monthly,
            "payments": _SubscriptionPaymentSerializer(payments, many=True).data,
            "subscriptions": subscriptions,
        })


class PlatformPendingSubscriptionPaymentsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        if not (
            user.is_authenticated
            and getattr(user, "role", None) == "SUPER_ADMIN"
            and getattr(user, "school_id", None) is None
        ):
            return Response(
                {"detail": "Only the platform administrator can perform this action."},
                status=status.HTTP_403_FORBIDDEN,
            )
        payments = SubscriptionPayment.objects.filter(
            status=SubscriptionPayment.Status.PENDING
        ).select_related("school").order_by("-created_at")
        return Response(_SubscriptionPaymentSerializer(payments, many=True).data)


# ---------------------------------------------------------------------------
# Platform: record manual subscription payment
# ---------------------------------------------------------------------------

class PlatformRecordManualSubscriptionPaymentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk=None):
        user = request.user
        if not (
            user.is_authenticated
            and getattr(user, "role", None) == "SUPER_ADMIN"
            and getattr(user, "school_id", None) is None
        ):
            return Response(
                {"detail": "Only the platform administrator can perform this action."},
                status=status.HTTP_403_FORBIDDEN,
            )
        school = School.objects.filter(pk=pk).first()
        if school is None:
            return Response(
                {"detail": "School not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        payment_id = request.data.get("payment_id")
        if payment_id:
            action_name = request.data.get("action")
            if action_name not in ("approve", "reject"):
                return Response({"detail": "Choose approve or reject."}, status=status.HTTP_400_BAD_REQUEST)
            with transaction.atomic():
                payment = SubscriptionPayment.objects.select_for_update().filter(
                    pk=payment_id, school=school, status=SubscriptionPayment.Status.PENDING
                ).first()
                if payment is None:
                    return Response({"detail": "Pending payment not found."}, status=status.HTTP_404_NOT_FOUND)
                payment.status = SubscriptionPayment.Status.SUCCESS if action_name == "approve" else SubscriptionPayment.Status.FAILED
                payment.verified_by = user
                payment.verified_at = timezone.now()
                if action_name == "approve":
                    payment.paid_at = timezone.now()
                    extend_subscription(school, months=payment.months, by=user, note="Verified manual payment", payment=payment)
                payment.save()
            return Response(_SubscriptionPaymentSerializer(payment).data)
        amount = request.data.get("amount")
        reference = request.data.get("reference", "")
        note = request.data.get("note", "")
        months = int(request.data.get("months", 12))
        if not amount:
            return Response(
                {"detail": "amount is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        with transaction.atomic():
            payment = SubscriptionPayment.objects.create(
                school=school,
                amount=amount,
                currency="SSP" if school.country.strip().lower() == "south sudan" else "KES",
                months=months,
                method=SubscriptionPayment.Method.MANUAL,
                reference=reference,
                status=SubscriptionPayment.Status.SUCCESS,
                recorded_by=user,
                verified_by=user,
                verified_at=timezone.now(),
                paid_at=timezone.now(),
                verification_note=note,
            )
            extend_subscription(
                school, months=months, by=user, note=note, payment=payment,
            )
        return Response(_SubscriptionPaymentSerializer(payment).data, status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------------------
# School: subscription pay (STK push) + callback
# ---------------------------------------------------------------------------

class SubscriptionPayView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        school = getattr(request.user, "school", None)
        if school is None:
            return Response(
                {"detail": "No school is linked to this account."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if school.country.strip().lower() == "south sudan":
            details = str(request.data.get("payment_details") or "").strip()
            try:
                months = int(request.data.get("months", 1))
            except (TypeError, ValueError):
                months = 0
            pricing = SchoolSubscriptionPricing.objects.filter(school=school, is_active=True).first()
            if not details or not 1 <= months <= 60 or not pricing or pricing.amount <= 0:
                return Response({"detail": "Active pricing, a valid period and payment details are required."}, status=status.HTTP_400_BAD_REQUEST)
            amount = (pricing.amount * months / pricing.months).quantize(Decimal("0.01"))
            payment = SubscriptionPayment.objects.create(
                school=school, amount=amount, currency=pricing.currency, months=months,
                method=SubscriptionPayment.Method.MANUAL, status=SubscriptionPayment.Status.PENDING,
                reference="SUB-" + uuid.uuid4().hex[:12].upper(),
                verification_note=details, submitted_at=timezone.now(), recorded_by=request.user,
            )
            return Response({"reference": payment.reference, "message": "Payment submitted for verification."}, status=status.HTTP_201_CREATED)
        amount = request.data.get("amount")
        phone_number = request.data.get("phone_number")
        reference = request.data.get("reference", "Subscription")
        months = int(request.data.get("months", 12))
        if not amount or not phone_number:
            return Response(
                {"detail": "amount and phone_number are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            amount = int(amount)
        except (ValueError, TypeError):
            return Response(
                {"detail": "Invalid amount."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if amount < 1:
            return Response(
                {"detail": "Amount must be at least KES 1."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        config = MpesaConfig.platform(
            callback_url=settings.SUBSCRIPTION_MPESA_CALLBACK_URL
        )
        if config is None or not config.shortcode:
            return Response(
                {"detail": "Platform M-Pesa is not configured."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            payment = SubscriptionPayment.objects.create(
                school=school,
                amount=amount,
                currency="KES",
                months=months,
                method=SubscriptionPayment.Method.MPESA,
                reference=reference,
                status=SubscriptionPayment.Status.PENDING,
                phone_number=str(phone_number),
                recorded_by=request.user,
            )

        try:
            response = DarajaService.stk_push(
                config,
                phone_number=str(phone_number),
                amount=amount,
                account_reference=str(reference)[:12],
                transaction_desc="Subscription",
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Subscription STK push failed for school %s", school.id)
            payment.status = SubscriptionPayment.Status.FAILED
            payment.result_description = str(exc)[:500]
            payment.save(update_fields=["status", "result_description"])
            return Response(
                {"detail": "The M-Pesa request could not be sent. Please try again."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payment.merchant_request_id = response.get("MerchantRequestID", "")
        payment.checkout_request_id = response.get("CheckoutRequestID", "")
        payment.save(
            update_fields=["merchant_request_id", "checkout_request_id"]
        )
        return Response({
            "success": True,
            "message": "STK Push sent successfully.",
            "payment_id": str(payment.id),
            "checkout_request_id": payment.checkout_request_id,
            "customer_message": response.get("CustomerMessage"),
        }, status=status.HTTP_200_OK)


class SubscriptionCallbackView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        data = request.data
        callback = data.get("Body", {}).get("stkCallback", {}) if isinstance(data, dict) else {}
        checkout_request_id = callback.get("CheckoutRequestID")

        if not checkout_request_id:
            return Response({"ResultCode": 0, "ResultDesc": "No CheckoutRequestID."})

        payment = SubscriptionPayment.objects.filter(
            checkout_request_id=checkout_request_id
        ).first()
        if payment is None:
            return Response({"ResultCode": 0, "ResultDesc": "Payment not found."})

        if payment.status != SubscriptionPayment.Status.PENDING:
            return Response({"ResultCode": 0, "ResultDesc": "Already settled."})

        config = MpesaConfig.platform(
            callback_url=settings.SUBSCRIPTION_MPESA_CALLBACK_URL
        )
        state, detail = DarajaService.verify_stk_success(
            config, checkout_request_id
        )

        if state == "success":
            payment.status = SubscriptionPayment.Status.SUCCESS
            payment.paid_at = timezone.now()
            payment.result_code = "0"
            payment.result_description = detail or ""
            payment.save(
                update_fields=["status", "paid_at", "result_code", "result_description", "updated_at"]
            )
            subscription = current_subscription(payment.school)
            if subscription is None:
                extend_subscription(
                    payment.school, months=payment.months,
                    by=payment.recorded_by, note="Subscription payment", payment=payment,
                )
            return Response({"ResultCode": 0, "ResultDesc": "Accepted"})

        if state == "failed":
            payment.status = SubscriptionPayment.Status.FAILED
            payment.result_description = (detail or payment.result_description)[:500]
            payment.save(
                update_fields=["status", "result_description", "updated_at"]
            )
            return Response({"ResultCode": 0, "ResultDesc": "Accepted"})

        return Response({"ResultCode": 0, "ResultDesc": "Accepted"})


# ---------------------------------------------------------------------------
# School: record subscription payment (manual)
# ---------------------------------------------------------------------------

class SubscriptionRecordPaymentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk=None):
        school = getattr(request.user, "school", None)
        if school is None:
            return Response(
                {"detail": "No school is linked to this account."},
                status=status.HTTP_404_NOT_FOUND,
            )
        amount = request.data.get("amount")
        reference = request.data.get("reference", "")
        note = request.data.get("note", "")
        months = int(request.data.get("months", 12))
        if not amount:
            return Response(
                {"detail": "amount is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        with transaction.atomic():
            payment = SubscriptionPayment.objects.create(
                school=school,
                amount=amount,
                currency="KES",
                months=months,
                method=SubscriptionPayment.Method.MANUAL,
                reference=reference,
                status=SubscriptionPayment.Status.PENDING,
                recorded_by=request.user,
            )
        return Response(_SubscriptionPaymentSerializer(payment).data, status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------------------
# Platform dashboard
# ---------------------------------------------------------------------------

class PlatformDashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        if not (
            user.is_authenticated
            and getattr(user, "role", None) == "SUPER_ADMIN"
            and getattr(user, "school_id", None) is None
        ):
            return Response(
                {"detail": "Only the platform administrator can perform this action."},
                status=status.HTTP_403_FORBIDDEN,
            )
        total_schools = School.objects.count()
        pending_schools = School.objects.filter(status=School.Status.PENDING).count()
        approved_schools = School.objects.filter(status=School.Status.APPROVED).count()
        suspended_schools = School.objects.filter(status=School.Status.SUSPENDED).count()
        active_subscriptions = SchoolSubscription.objects.filter(
            status=SchoolSubscription.Status.ACTIVE
        ).count()
        earnings = SubscriptionPayment.objects.filter(
            status=SubscriptionPayment.Status.SUCCESS
        ).aggregate(total=Sum("amount"))["total"] or 0
        pending_payments = SubscriptionPayment.objects.filter(
            status=SubscriptionPayment.Status.PENDING
        ).count()
        return Response({
            "total_schools": total_schools,
            "pending_schools": pending_schools,
            "approved_schools": approved_schools,
            "suspended_schools": suspended_schools,
            "active_subscriptions": active_subscriptions,
            "total_earnings": earnings,
            "pending_payments": pending_payments,
        })
