from decimal import Decimal

from django.db import models

from accounts.models import AccountantProfile
from students.models import Student
from classes.models import ClassRoom


# =====================================================
# Fee Structure
# =====================================================
class FeeStructure(models.Model):

    class Term(models.TextChoices):
        TERM_1 = "Term 1", "Term 1"
        TERM_2 = "Term 2", "Term 2"
        TERM_3 = "Term 3", "Term 3"

    classroom = models.ForeignKey(
        ClassRoom,
        on_delete=models.CASCADE,
        related_name="fee_structures",
    )

    academic_year = models.PositiveIntegerField()

    term = models.CharField(
        max_length=20,
        choices=Term.choices,
    )

    tuition_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    activity_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    exam_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    other_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    class Meta:
        unique_together = (
            "classroom",
            "academic_year",
            "term",
        )

        ordering = [
            "-academic_year",
            "term",
            "classroom",
        ]

    @property
    def total_fee(self):
        return (
            self.tuition_fee
            + self.activity_fee
            + self.exam_fee
            + self.other_fee
        )

    def __str__(self):
        return (
            f"{self.classroom} - "
            f"{self.term} {self.academic_year}"
        )


# =====================================================
# Student Fee Account
# =====================================================
class StudentFee(models.Model):

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="fee_accounts",
    )

    fee_structure = models.ForeignKey(
        FeeStructure,
        on_delete=models.CASCADE,
        related_name="student_fees",
    )

    total_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    amount_paid = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    balance = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    class Meta:
        unique_together = (
            "student",
            "fee_structure",
        )

        ordering = [
            "student",
        ]

    def save(self, *args, **kwargs):
        self.balance = self.total_fee - self.amount_paid
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.student} - Balance: {self.balance}"


# =====================================================
# Fee Payment
# =====================================================
class FeePayment(models.Model):

    class PaymentMethod(models.TextChoices):
        CASH = "Cash", "Cash"
        MPESA = "M-Pesa", "M-Pesa"

    class PaymentStatus(models.TextChoices):
        PENDING = "Pending", "Pending"
        SUCCESS = "Success", "Success"
        FAILED = "Failed", "Failed"
        CANCELLED = "Cancelled", "Cancelled"

    student_fee = models.ForeignKey(
        StudentFee,
        on_delete=models.CASCADE,
        related_name="payments",
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    payment_method = models.CharField(
        max_length=20,
        choices=PaymentMethod.choices,
    )

    payment_status = models.CharField(
        max_length=20,
        choices=PaymentStatus.choices,
        default=PaymentStatus.SUCCESS,
    )

    # Assigned automatically, only once a payment is verified successful.
    # Pending, failed and cancelled payments never have a receipt number.
    receipt_number = models.CharField(
        max_length=50,
        unique=True,
        null=True,
        blank=True,
    )

    # The school that received the money (denormalised from the student for
    # per-school receipt numbering and fast, safe filtering).
    school = models.ForeignKey(
        "schools.School",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="fee_payments",
    )

    receipt_sequence = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Running receipt number inside the school.",
    )

    receipt_issued_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    payment_date = models.DateField(
        auto_now_add=True,
    )

    received_by = models.ForeignKey(
        AccountantProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="received_payments",
    )

    # =================================================
    # DARAJA / M-PESA FIELDS
    # =================================================

    phone_number = models.CharField(
        max_length=15,
        blank=True,
    )

    external_reference = models.CharField(
        max_length=100,
        blank=True,
        help_text="Admission number or school payment reference.",
    )

    notes = models.TextField(
        blank=True,
        default="",
        help_text=(
            "Free-text note entered by the accountant "
            "recording the payment."
        ),
    )

    mpesa_receipt = models.CharField(
        max_length=50,
        unique=True,
        null=True,
        blank=True,
    )

    merchant_request_id = models.CharField(
        max_length=100,
        blank=True,
    )

    checkout_request_id = models.CharField(
        max_length=100,
        blank=True,
    )

    transaction_date = models.DateTimeField(
        null=True,
        blank=True,
    )

    result_code = models.CharField(
        max_length=10,
        blank=True,
    )

    result_description = models.TextField(
        blank=True,
    )

    is_reconciled = models.BooleanField(
        default=False,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["school", "receipt_sequence"],
                name="unique_receipt_sequence_per_school",
            ),
        ]

    def __str__(self):
        return (
            f"{self.receipt_number or 'no receipt'} - "
            f"{self.student_fee.student}"
        )


# =====================================================
# M-Pesa Callback Log
# =====================================================
class MpesaCallbackLog(models.Model):

    checkout_request_id = models.CharField(
        max_length=100,
        unique=True,
    )

    payload = models.JSONField()

    received_at = models.DateTimeField(
        auto_now_add=True,
    )

    def __str__(self):
        return self.checkout_request_id

# =====================================================
# Receipt delivery history (issued / sent / resent)
# =====================================================
class ReceiptDelivery(models.Model):

    class Channel(models.TextChoices):
        IN_APP = "in_app", "In-app notification"
        EMAIL = "email", "Email"

    class Result(models.TextChoices):
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    payment = models.ForeignKey(
        FeePayment,
        on_delete=models.CASCADE,
        related_name="deliveries",
    )

    recipient = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    recipient_email = models.EmailField(blank=True)

    channel = models.CharField(max_length=10, choices=Channel.choices)

    result = models.CharField(max_length=10, choices=Result.choices)

    detail = models.CharField(max_length=255, blank=True)

    sent_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Empty for the automatic delivery after payment.",
    )

    is_resend = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.payment_id} → {self.channel} ({self.result})"
