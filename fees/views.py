from django.db.models import Sum, Count, Q, CharField, Value
from django.db.models.functions import Concat, TruncMonth
from django.db import transaction
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
import logging
from decimal import Decimal
from datetime import date

from accounts.media import student_photo_url
from results.utils import school_header
from .receipts import balance_figures, deliver_receipt, issue_receipt, parent_user_of
from .services import DarajaService, MpesaConfig
from students.models import Student
from .models import (
    FeeStructure,
    StudentFee,
    FeePayment,
    MpesaCallbackLog,
)
from .serializers import (
    FeeStructureSerializer,
    StudentFeeSerializer,
    FeePaymentSerializer,
)
from .permissions import (
    IsSuperAdminOrAccountant,
)

logger = logging.getLogger(__name__)


# =====================================================
# FEE STRUCTURE
# =====================================================
class FeeStructureViewSet(viewsets.ModelViewSet):
    queryset = FeeStructure.objects.all().order_by(
        "-academic_year",
        "term",
    )
    serializer_class = FeeStructureSerializer
    permission_classes = [IsAuthenticated, IsSuperAdminOrAccountant]

    def get_queryset(self):
        qs = FeeStructure.objects.select_related("classroom").order_by("-academic_year", "term")
        user = self.request.user
        if user.is_authenticated and user.role != "SUPER_ADMIN":
            return qs.filter(classroom__school_id=user.school_id) if user.school_id else qs.none()
        return qs

    def perform_create(self, serializer):
        user = self.request.user
        classroom = serializer.validated_data.get("classroom")
        if user.role != "SUPER_ADMIN" and (not user.school_id or classroom.school_id != user.school_id):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("You can only create fee structures for your own school.")
        serializer.save()

    @action(detail=True, methods=["post"])
    def generate_accounts(self, request, pk=None):
        fee_structure = self.get_object()
        students = Student.objects.filter(
            classroom=fee_structure.classroom
        )
        created = 0
        skipped = 0
        for student in students:
            _, was_created = StudentFee.objects.get_or_create(
                student=student,
                fee_structure=fee_structure,
                defaults={
                    "total_fee": fee_structure.total_fee,
                    "amount_paid": 0,
                    "balance": fee_structure.total_fee,
                },
            )
            if was_created:
                created += 1
            else:
                skipped += 1
        return Response(
            {
                "message": "Fee accounts generated successfully.",
                "created": created,
                "skipped": skipped,
            },
            status=status.HTTP_200_OK,
        )

# =====================================================
# STUDENT FEE ACCOUNTS — WITH FILTERS
# =====================================================
class StudentFeeViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Fee accounts with filtering by class & payment status.
    Query params:
      - classroom: "all" or classroom ID
      - status: "all" / "paid" / "unpaid"
    SUPER_ADMIN / SCHOOL_ADMIN / ACCOUNTANT:
        Can view fee records within their permitted school scope.
    PARENT:
        Can only view fee records belonging to their children.
    """
    serializer_class = StudentFeeSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        classroom_id = self.request.query_params.get("classroom")
        status_filter = self.request.query_params.get("status")

        # Base queryset
        if getattr(user, "role", None) in [
            "SUPER_ADMIN", "SCHOOL_ADMIN", "ACCOUNTANT",
        ]:
            qs = StudentFee.objects.select_related(
                "student", "fee_structure", "fee_structure__classroom"
            )
        elif getattr(user, "role", None) == "PARENT":
            parent_profile = getattr(user, "parent_profile", None)
            if not parent_profile:
                return StudentFee.objects.none()
            qs = StudentFee.objects.filter(
                student__parent=parent_profile
            ).select_related(
                "student", "fee_structure", "fee_structure__classroom"
            )
        else:
            return StudentFee.objects.none()

        if user.role != "SUPER_ADMIN":
            if not user.school_id:
                return StudentFee.objects.none()
            # Classroom school is the canonical scope. Some legacy student rows
            # may have a null school field even though their classroom is assigned.
            qs = qs.filter(fee_structure__classroom__school_id=user.school_id)

        # Apply classroom filter
        if classroom_id and classroom_id != "all" and classroom_id is not None:
            qs = qs.filter(fee_structure__classroom_id=classroom_id)

        # Apply payment status filter
        if status_filter == "paid":
            qs = qs.filter(balance__lte=0, total_fee__gt=0)
        elif status_filter == "partial":
            qs = qs.filter(amount_paid__gt=0, balance__gt=0)
        elif status_filter == "unpaid":
            qs = qs.filter(amount_paid__lte=0, total_fee__gt=0)

        return qs.order_by("student__first_name")

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """Return paid/unpaid counts + totals per class & overall"""
        user = request.user
        classroom_id = request.query_params.get("classroom")

        if getattr(user, "role", None) not in [
            "SUPER_ADMIN", "SCHOOL_ADMIN", "ACCOUNTANT",
        ]:
            return Response(
                {"detail": "Not authorized"},
                status=status.HTTP_403_FORBIDDEN,
            )

        qs = StudentFee.objects.all()
        if request.user.role != "SUPER_ADMIN":
            qs = qs.filter(fee_structure__classroom__school_id=request.user.school_id) if request.user.school_id else qs.none()
        if classroom_id and classroom_id != "all":
            qs = qs.filter(fee_structure__classroom_id=classroom_id)

        # Overall totals
        overall = qs.aggregate(
            total_students=Count("student", distinct=True),
            paid_students=Count("student", filter=Q(balance__lte=0, total_fee__gt=0), distinct=True),
            partial_students=Count("student", filter=Q(amount_paid__gt=0, balance__gt=0), distinct=True),
            unpaid_students=Count("student", filter=Q(amount_paid__lte=0, total_fee__gt=0), distinct=True),
            total_fee=Sum("total_fee"),
            total_paid=Sum("amount_paid"),
            total_balance=Sum("balance"),
        )

        # Per-class breakdown
        per_class = qs.annotate(
            classroom_name=Concat(
                "fee_structure__classroom__grade",
                Value(" "),
                "fee_structure__classroom__stream",
                output_field=CharField(),
            )
        ).values(
            "fee_structure__classroom__id",
            "classroom_name",
        ).annotate(
            total_students=Count("student", distinct=True),
            paid_students=Count("student", filter=Q(balance__lte=0, total_fee__gt=0), distinct=True),
            partial_students=Count("student", filter=Q(amount_paid__gt=0, balance__gt=0), distinct=True),
            unpaid_students=Count("student", filter=Q(amount_paid__lte=0, total_fee__gt=0), distinct=True),
            total_fee=Sum("total_fee"),
            total_paid=Sum("amount_paid"),
            total_balance=Sum("balance"),
        ).order_by("classroom_name")

        return Response({
            "overall": overall,
            "per_class": per_class,
        })

# =====================================================
# STUDENT FEE DASHBOARD
# =====================================================
class StudentFeeDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, student_id):
        user = request.user
        try:
            student_qs = Student.objects.select_related("parent", "classroom")
            if user.role != "SUPER_ADMIN":
                student_qs = student_qs.filter(classroom__school_id=user.school_id) if user.school_id else student_qs.none()
            student = student_qs.get(id=student_id)
        except Student.DoesNotExist:
            return Response(
                {"success": False, "message": "Student not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        role = getattr(user, "role", None)
        allowed_staff_roles = [
            "SUPER_ADMIN", "SCHOOL_ADMIN", "ACCOUNTANT",
        ]

        if role == "PARENT":
            parent_profile = getattr(user, "parent_profile", None)
            if not parent_profile or student.parent_id != parent_profile.id:
                return Response(
                    {"success": False, "message": "Not authorized to view this student's fees."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        elif role not in allowed_staff_roles:
            return Response(
                {"success": False, "message": "Not authorized."},
                status=status.HTTP_403_FORBIDDEN,
            )

        fee_accounts = StudentFee.objects.filter(
            student=student
        ).select_related(
            "student", "fee_structure", "fee_structure__classroom"
        ).order_by(
            "-fee_structure__academic_year", "-fee_structure__term"
        )

        serializer = StudentFeeSerializer(fee_accounts, many=True)

        total_fee = sum(float(f.total_fee) for f in fee_accounts)
        total_paid = sum(float(f.amount_paid) for f in fee_accounts)
        total_balance = sum(float(f.balance) for f in fee_accounts)

        classroom_name = None
        if student.classroom:
            classroom_name = (
                getattr(student.classroom, "name", None)
                or getattr(student.classroom, "class_name", None)
                or str(student.classroom)
            )

        return Response({
            "success": True,
            "student": {
                "id": student.id,
                "admission_number": student.admission_number,
                "first_name": student.first_name,
                "last_name": student.last_name,
                "classroom": classroom_name,
            },
            "summary": {
                "total_fee": total_fee,
                "total_paid": total_paid,
                "total_balance": total_balance,
            },
            "fee_accounts": serializer.data,
        })

# =====================================================
# FEE PAYMENTS
# =====================================================
class FeePaymentViewSet(viewsets.ModelViewSet):
    """
    Official fee records = successful payments only. Pending/failed attempts are kept for
    troubleshooting and are returned only when asked for (?status=pending|failed|all).
    Payments are never edited or deleted through the API (they back issued receipts).
    """
    serializer_class = FeePaymentSerializer
    permission_classes = [IsAuthenticated, IsSuperAdminOrAccountant]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        qs = FeePayment.objects.select_related(
            "student_fee", "student_fee__student", "student_fee__fee_structure__classroom", "received_by", "school"
        ).order_by("-created_at")
        user = self.request.user
        if user.role != "SUPER_ADMIN":
            qs = qs.filter(student_fee__student__school_id=user.school_id) if user.school_id else qs.none()

        if self.action == "list":
            wanted = (self.request.query_params.get("status") or "success").lower()
            states = {
                "success": [FeePayment.PaymentStatus.SUCCESS],
                "pending": [FeePayment.PaymentStatus.PENDING],
                "failed": [FeePayment.PaymentStatus.FAILED, FeePayment.PaymentStatus.CANCELLED],
            }
            if wanted in states:
                qs = qs.filter(payment_status__in=states[wanted])
            elif wanted != "all":
                qs = qs.filter(payment_status=FeePayment.PaymentStatus.SUCCESS)
        return qs

    def perform_create(self, serializer):
        from rest_framework.exceptions import PermissionDenied
        user = self.request.user
        student_fee = serializer.validated_data.get("student_fee")
        student = student_fee.student
        school = student.school or student_fee.fee_structure.classroom.school
        if user.role != "SUPER_ADMIN" and (not user.school_id or school is None or school.id != user.school_id):
            raise PermissionDenied("You can only record payments for your own school.")
        accountant_profile = getattr(user, "accountant_profile", None)
        # Manual (cash) payments are recorded by an authorised accountant, so they are
        # successful by definition; M-Pesa payments only become successful via verification.
        with transaction.atomic():
            payment = serializer.save(
                received_by=accountant_profile,
                school=school,
                payment_status=FeePayment.PaymentStatus.SUCCESS,
            )
            payment = issue_receipt(payment)
        deliver_receipt(payment, sent_by=user)
        serializer.instance = payment

    @action(detail=False, methods=["get"])
    def successful(self, request):
        qs = self.get_queryset().filter(payment_status=FeePayment.PaymentStatus.SUCCESS)
        return Response(self.get_serializer(qs, many=True).data)

    @action(detail=False, methods=["get"])
    def pending(self, request):
        qs = self.get_queryset().filter(payment_status=FeePayment.PaymentStatus.PENDING)
        return Response(self.get_serializer(qs, many=True).data)

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        """Re-check a pending M-Pesa payment with Safaricom (for a missed callback)."""
        payment = self.get_object()
        if payment.payment_method != FeePayment.PaymentMethod.MPESA or not payment.checkout_request_id:
            return Response({"detail": "Only M-Pesa payments can be verified."}, status=status.HTTP_400_BAD_REQUEST)
        payment = settle_mpesa_payment(payment)
        return Response(self.get_serializer(payment).data)

    @action(detail=True, methods=["post"], url_path="send-receipt")
    def send_receipt(self, request, pk=None):
        """Send (or resend) the receipt to the parent linked to the student."""
        payment = self.get_object()
        if payment.payment_status != FeePayment.PaymentStatus.SUCCESS or not payment.receipt_number:
            return Response({"detail": "Only successful payments have receipts."}, status=status.HTTP_400_BAD_REQUEST)
        resend = payment.deliveries.exists()
        result = deliver_receipt(payment, sent_by=request.user, is_resend=resend)
        return Response(result, status=status.HTTP_200_OK if result.get("sent") else status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["get"])
    def deliveries(self, request, pk=None):
        payment = self.get_object()
        rows = [
            {
                "id": d.id, "channel": d.channel, "result": d.result, "detail": d.detail,
                "recipient_email": d.recipient_email, "is_resend": d.is_resend, "created_at": d.created_at,
                "sent_by": (d.sent_by.get_full_name() or d.sent_by.username) if d.sent_by else None,
            }
            for d in payment.deliveries.select_related("sent_by")
        ]
        return Response(rows)

# =====================================================
# ACCOUNTANT DASHBOARD
# =====================================================
class AccountantDashboardAPIView(APIView):
    permission_classes = [
        IsAuthenticated,
        IsSuperAdminOrAccountant,
    ]

    def get(self, request):
        fee_qs = StudentFee.objects.all()
        payment_qs = FeePayment.objects.all()
        if request.user.role != "SUPER_ADMIN":
            if not request.user.school_id:
                return Response({"detail": "Account is not assigned to a school."}, status=status.HTTP_403_FORBIDDEN)
            fee_qs = fee_qs.filter(fee_structure__classroom__school_id=request.user.school_id)
            payment_qs = payment_qs.filter(student_fee__fee_structure__classroom__school_id=request.user.school_id)
        total_expected = fee_qs.aggregate(total=Sum("total_fee"))["total"] or 0
        total_paid = fee_qs.aggregate(total=Sum("amount_paid"))["total"] or 0
        total_balance = fee_qs.aggregate(total=Sum("balance"))["total"] or 0
        total_payments = payment_qs.filter(payment_status=FeePayment.PaymentStatus.SUCCESS).count()

        return Response({
            "students": fee_qs.count(),
            "payments": total_payments,
            "total_expected": total_expected,
            "total_paid": total_paid,
            "total_balance": total_balance,
        })


class FeeDashboardStatsAPIView(APIView):
    permission_classes = [IsAuthenticated, IsSuperAdminOrAccountant]

    def get(self, request):
        user = request.user
        fees = StudentFee.objects.select_related("fee_structure__classroom")
        payments = FeePayment.objects.filter(
            payment_status=FeePayment.PaymentStatus.SUCCESS
        )
        if user.role != "SUPER_ADMIN":
            if not user.school_id:
                return Response(
                    {"detail": "Your account is not assigned to a school."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            fees = fees.filter(fee_structure__classroom__school_id=user.school_id)
            payments = payments.filter(
                Q(school_id=user.school_id)
                | Q(
                    school__isnull=True,
                    student_fee__fee_structure__classroom__school_id=user.school_id,
                )
            )

        totals = fees.aggregate(
            total_expected=Sum("total_fee"),
            total_collected=Sum("amount_paid"),
            total_pending=Sum("balance"),
        )
        total_expected = totals["total_expected"] or Decimal("0.00")
        total_collected = totals["total_collected"] or Decimal("0.00")
        total_pending = totals["total_pending"] or Decimal("0.00")
        today = timezone.localdate()
        month_start = today.replace(day=1)
        this_month_collected = payments.filter(
            payment_date__gte=month_start, payment_date__lte=today
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

        month_starts = []
        for offset in reversed(range(6)):
            index = today.year * 12 + today.month - 1 - offset
            month_starts.append((index // 12, index % 12 + 1))
        first_year, first_month = month_starts[0]
        first_date = today.replace(year=first_year, month=first_month, day=1)
        grouped = payments.filter(payment_date__gte=first_date).annotate(
            month=TruncMonth("payment_date")
        ).values("month", "payment_method").annotate(total=Sum("amount"))

        month_map = {
            f"{year:04d}-{month:02d}": {
                "month": f"{year:04d}-{month:02d}",
                "label": date(year, month, 1).strftime("%b %Y"),
                "cash": 0.0,
                "mpesa": 0.0,
                "total": 0.0,
            }
            for year, month in month_starts
        }
        for row in grouped:
            if row["month"] is None:
                continue
            key = row["month"].strftime("%Y-%m")
            point = month_map.get(key)
            if not point:
                continue
            method = {
                FeePayment.PaymentMethod.CASH: "cash",
                FeePayment.PaymentMethod.MPESA: "mpesa",
            }.get(row["payment_method"])
            amount = float(row["total"] or 0)
            if method:
                point[method] += amount
                point["total"] += amount

        methods = payments.values("payment_method").annotate(total=Sum("amount"))
        method_totals = [
            {"method": row["payment_method"], "total": float(row["total"] or 0)}
            for row in methods
        ]
        expected = float(total_expected)
        collected = float(total_collected)
        return Response({
            "students": fees.values("student_id").distinct().count(),
            "total_expected": expected,
            "total_collected": collected,
            "total_paid": collected,
            "total_pending": float(total_pending),
            "total_overdue": float(total_pending),
            "this_month_collected": float(this_month_collected),
            "collection_percentage": round(collected / expected * 100, 2) if expected else 0,
            "monthly_collections": list(month_map.values()),
            "payment_methods": method_totals,
        })

# =====================================================
# DARAJA TOKEN
# =====================================================
class DarajaTokenAPIView(APIView):
    """Checks that the school's M-Pesa credentials work. The access token itself is never returned."""
    permission_classes = [IsAuthenticated, IsSuperAdminOrAccountant]

    def get(self, request):
        config = MpesaConfig.for_school(getattr(request.user, "school", None))
        if config is None:
            return Response({"success": False, "error": "Your school has not set up M-Pesa payments."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            DarajaService.get_access_token(config)
            return Response({"success": True})
        except Exception:
            logger.exception("M-Pesa credential check failed")
            return Response({"success": False, "error": "M-Pesa rejected the school's credentials."}, status=status.HTTP_400_BAD_REQUEST)


# =====================================================
# STK PUSH
# =====================================================
class StkPushAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        student_id = request.data.get("student_id")
        amount = request.data.get("amount")
        phone_number = request.data.get("phone")
        description = request.data.get("description") or "School Fees"

        if not student_id:
            return Response(
                {"success": False, "message": "student_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not amount:
            return Response(
                {"success": False, "message": "amount is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not phone_number:
            return Response(
                {"success": False, "message": "phone is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            student = Student.objects.select_related(
                "parent", "classroom"
            ).get(id=student_id)
        except Student.DoesNotExist:
            return Response(
                {"success": False, "message": "Student not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        user = request.user
        is_parent = getattr(user, "role", None) == "PARENT"
        if is_parent:
            parent_profile = getattr(user, "parent_profile", None)
            if not parent_profile or student.parent_id != parent_profile.id:
                return Response(
                    {"success": False, "message": "Not authorized to pay for this student."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        else:
            if getattr(user, "role", None) not in [
                "SUPER_ADMIN", "SCHOOL_ADMIN", "ACCOUNTANT",
            ]:
                return Response(
                    {"success": False, "message": "Not authorized."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if user.role != "SUPER_ADMIN" and (
                not user.school_id or student.classroom.school_id != user.school_id
            ):
                return Response(
                    {"success": False, "message": "You can only process fees for your own school."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        student_fee = StudentFee.objects.select_related(
            "student", "fee_structure"
        ).filter(student=student).order_by(
            "-fee_structure__academic_year", "-fee_structure__term"
        ).first()

        if not student_fee:
            return Response(
                {"success": False, "message": "No fee account found for this student."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            amount = int(float(amount))
        except (ValueError, TypeError):
            return Response(
                {"success": False, "message": "Invalid payment amount."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if amount < 100:
            return Response(
                {"success": False, "message": "Payment must be at least KES 100."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if amount > float(student_fee.balance):
            return Response(
                {
                    "success": False,
                    "message": f"Amount exceeds balance of KES {student_fee.balance}.",
                    "balance": student_fee.balance,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        phone_number = str(phone_number).replace(" ", "").replace("-", "").replace("+", "")
        if phone_number.startswith("0"):
            phone_number = "254" + phone_number[1:]
        elif phone_number.startswith("7"):
            phone_number = "254" + phone_number
        if len(phone_number) != 12 or not phone_number.isdigit() or not phone_number.startswith(("2547", "2541")):
            return Response(
                {"success": False, "message": "Invalid Kenyan M-Pesa number."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        school = student.school or student.classroom.school
        config = MpesaConfig.for_school(school)
        if config is None:
            cash_only = getattr(school, "country", "") == "South Sudan"
            return Response(
                {"success": False, "cash_only": cash_only,
                 "message": "Fees at this school are paid in cash at the school office and recorded by the accountant." if cash_only else "This school has not set up M-Pesa payments yet. Please pay at the school or contact the accountant."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        accountant = getattr(user, "accountant_profile", None)
        payment = FeePayment.objects.create(
            student_fee=student_fee,
            amount=amount,
            payment_method=FeePayment.PaymentMethod.MPESA,
            payment_status=FeePayment.PaymentStatus.PENDING,
            school=student.school or student.classroom.school,
            phone_number=phone_number,
            received_by=accountant,
        )

        try:
            response = DarajaService.stk_push(
                config,
                phone_number=phone_number,
                amount=amount,
                account_reference=str(student.admission_number),
                transaction_desc=(description[:13] if description else
                    f"School Fees - {student.first_name} {student.last_name}"),
            )
        except Exception as e:
            logger.exception("STK push failed for student %s", student.pk)
            payment.payment_status = FeePayment.PaymentStatus.FAILED
            payment.result_description = str(e)[:500]
            payment.save(update_fields=["payment_status", "result_description"])
            return Response(
                {"success": False, "message": "The M-Pesa request could not be sent. Please try again."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payment.merchant_request_id = response.get("MerchantRequestID", "")
        payment.checkout_request_id = response.get("CheckoutRequestID", "")
        payment.save(update_fields=["merchant_request_id", "checkout_request_id"])

        return Response(
            {
                "success": True,
                "message": "STK Push sent successfully.",
                "payment_id": payment.id,
                "student_id": student.id,
                "student_name": f"{student.first_name} {student.last_name}",
                "amount": payment.amount,
                "merchant_request_id": payment.merchant_request_id,
                "checkout_request_id": payment.checkout_request_id,
                "customer_message": response.get("CustomerMessage"),
            },
            status=status.HTTP_200_OK,
        )

# =====================================================
# MPESA CALLBACK
# =====================================================
class MpesaCallbackAPIView(APIView):
    """
    Safaricom posts the STK result here. The URL is public, so the body is NOT trusted:
    a "success" is only accepted after Safaricom confirms it through the STK query API
    and the amount matches. Anything else stays Pending (or becomes Failed when the
    provider says the payment did not complete).
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        data = request.data
        callback = data.get("Body", {}).get("stkCallback", {}) if isinstance(data, dict) else {}
        checkout_request_id = callback.get("CheckoutRequestID")

        if not checkout_request_id:
            return Response({"ResultCode": 0, "ResultDesc": "No CheckoutRequestID."})

        MpesaCallbackLog.objects.get_or_create(
            checkout_request_id=checkout_request_id,
            defaults={"payload": data},
        )

        payment = FeePayment.objects.filter(checkout_request_id=checkout_request_id).first()
        if payment is None:
            return Response({"ResultCode": 0, "ResultDesc": "Payment not found."})

        settle_mpesa_payment(payment, callback)
        return Response({"ResultCode": 0, "ResultDesc": "Accepted"})



def _callback_metadata(callback):
    items = (callback.get("CallbackMetadata") or {}).get("Item", [])
    return {item.get("Name"): item.get("Value") for item in items if item.get("Name")}


def settle_mpesa_payment(payment, callback=None):
    """
    Move a pending M-Pesa payment to Success/Failed after verifying with the provider.
    Idempotent: a payment that is already settled is returned untouched, and the receipt
    is issued exactly once. Returns the payment.
    """
    if payment.payment_status != FeePayment.PaymentStatus.PENDING:
        return payment

    callback = callback or {}
    metadata = _callback_metadata(callback)
    if callback.get("ResultCode") is not None:
        payment.result_code = str(callback.get("ResultCode"))
        payment.result_description = str(callback.get("ResultDesc", ""))[:500]

    state, detail = DarajaService.verify_stk_success(
        MpesaConfig.for_school(payment.school), payment.checkout_request_id
    )

    if state == "success":
        paid = metadata.get("Amount")
        try:
            if paid is not None and Decimal(str(paid)) != Decimal(str(payment.amount)):
                logger.warning("M-Pesa amount mismatch on payment %s: %s vs %s", payment.pk, paid, payment.amount)
                payment.payment_status = FeePayment.PaymentStatus.FAILED
                payment.result_description = "Amount received does not match the amount requested."
                payment.save()
                return payment
        except Exception:
            logger.exception("Could not compare M-Pesa amounts for payment %s", payment.pk)
            return payment

        with transaction.atomic():
            locked = FeePayment.objects.select_for_update().get(pk=payment.pk)
            if locked.payment_status != FeePayment.PaymentStatus.PENDING:
                return locked
            if metadata.get("MpesaReceiptNumber"):
                locked.mpesa_receipt = metadata.get("MpesaReceiptNumber")
            if metadata.get("PhoneNumber"):
                locked.phone_number = str(metadata.get("PhoneNumber"))
            locked.transaction_date = timezone.now()
            locked.result_code = "0"
            locked.payment_status = FeePayment.PaymentStatus.SUCCESS
            # The post_save signal recalculates the student's balance from successful payments only.
            locked.save()
            locked = issue_receipt(locked)
        deliver_receipt(locked)
        return locked

    if state == "failed":
        payment.payment_status = FeePayment.PaymentStatus.FAILED
        payment.result_description = (detail or payment.result_description)[:500]
        payment.save()
        return payment

    # Unknown: the provider could not confirm. Keep it pending; an accountant can re-check later.
    logger.warning("M-Pesa payment %s left pending: %s", payment.pk, detail)
    payment.save(update_fields=["result_code", "result_description", "updated_at"])
    return payment


# =====================================================
# RECEIPT BY NUMBER
# =====================================================
class ReceiptByNumberAPIView(APIView):
    """A school-branded receipt. Only successful payments have one."""
    permission_classes = [IsAuthenticated]

    def get(self, request, receipt_number):
        payment = (
            FeePayment.objects.select_related(
                "school", "received_by__user", "student_fee__student__parent__user",
                "student_fee__student__classroom", "student_fee__fee_structure",
            )
            .filter(receipt_number=receipt_number, payment_status=FeePayment.PaymentStatus.SUCCESS)
            .first()
        )
        user = request.user
        role = getattr(user, "role", None)
        student = payment.student_fee.student if payment else None

        allowed = False
        if payment:
            if role == "SUPER_ADMIN":
                allowed = False  # platform admins do not read a school's financial records
            elif role == "PARENT":
                allowed = bool(student.parent and student.parent.user_id == user.id)
            elif role in ("SCHOOL_ADMIN", "ACCOUNTANT"):
                allowed = bool(user.school_id) and payment.school_id == user.school_id
        if not allowed:
            return Response({"detail": "Receipt not found."}, status=status.HTTP_404_NOT_FOUND)

        before, after = balance_figures(payment)
        parent_user = parent_user_of(payment)
        fee = payment.student_fee.fee_structure
        issuer = payment.received_by.user if payment.received_by_id else None
        return Response({
            "id": payment.id,
            "receipt_number": payment.receipt_number,
            "school": school_header(payment.school, request),
            "school_name": payment.school.name,
            "student": {
                "name": f"{student.first_name} {student.last_name}",
                "admission_number": student.admission_number,
                "classroom": str(student.classroom) if student.classroom else "",
                "photo": student_photo_url(request, student),
            },
            "student_name": f"{student.first_name} {student.last_name}",
            "admission_number": student.admission_number,
            "guardian": {
                "name": (parent_user.get_full_name() or parent_user.username) if parent_user else None,
                "phone": (parent_user.phone_number if parent_user else None),
            },
            "fee_description": f"{fee.term} {fee.academic_year}",
            "amount": payment.amount,
            "previous_balance": before,
            "remaining_balance": after,
            "payment_method": payment.payment_method,
            "payment_status": payment.payment_status,
            "payment_date": payment.payment_date,
            "transaction_date": payment.transaction_date,
            "phone_number": payment.phone_number,
            "mpesa_receipt": payment.mpesa_receipt,
            "reference": payment.mpesa_receipt or payment.external_reference or "",
            "issued_by": (issuer.get_full_name() or issuer.username) if issuer else "Online payment (M-Pesa)",
            "issued_at": payment.receipt_issued_at,
        }, status=status.HTTP_200_OK)
