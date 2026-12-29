
import uuid

from django.db import models
from django.utils.text import slugify

from .crypto import EncryptedTextField
from .education import DEFAULT_SYSTEM


def default_education_systems():
    return [DEFAULT_SYSTEM]


class School(models.Model):

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending approval"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        SUSPENDED = "SUSPENDED", "Suspended"

    class Category(models.TextChoices):
        PRE_PRIMARY = "PRE_PRIMARY", "Pre-primary / early childhood"
        PRIMARY = "PRIMARY", "Primary"
        JUNIOR = "JUNIOR", "Junior school"
        SECONDARY = "SECONDARY", "Secondary / senior school"
        COMPREHENSIVE = "COMPREHENSIVE", "Primary and secondary"
        OTHER = "OTHER", "Other"

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    name = models.CharField(max_length=180)
    slug = models.SlugField(max_length=200, unique=True, blank=True)
    registration_number = models.CharField(max_length=100, blank=True)
    email = models.EmailField()
    phone = models.CharField(max_length=40, blank=True)
    address = models.TextField(blank=True)
    logo = models.ImageField(upload_to="schools/logos/", blank=True, null=True)
    photo = models.ImageField(upload_to="schools/photos/", blank=True, null=True)

    country = models.CharField(max_length=60, blank=True, db_index=True)
    region = models.CharField(
        max_length=100,
        blank=True,
        help_text="County / state / administrative region"
    )
    town = models.CharField(
        max_length=100,
        blank=True,
        help_text="Town, district or local area"
    )
    category = models.CharField(
        max_length=20,
        choices=Category.choices,
        blank=True
    )
    education_systems = models.JSONField(
        default=default_education_systems,
        blank=True
    )

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True
    )
    rejection_reason = models.TextField(blank=True)
    approved_at = models.DateTimeField(blank=True, null=True)

    reviewed_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Platform administrator who approved or rejected the application."
    )
    reviewed_at = models.DateTimeField(blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["registration_number"],
                condition=~models.Q(registration_number=""),
                name="unique_school_registration_number",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or "school"
            candidate = base
            suffix = 2

            while School.objects.filter(
                slug=candidate
            ).exclude(pk=self.pk).exists():
                candidate = f"{base}-{suffix}"
                suffix += 1

            self.slug = candidate

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.status})"


REGISTRATION_PREFIX = "PSA"


def assign_registration_number(school):
    """
    Assign a permanent unique school registration number.
    """
    from django.db import IntegrityError, transaction
    from django.utils import timezone

    if school.registration_number:
        return school.registration_number

    year = timezone.now().year
    prefix = f"{REGISTRATION_PREFIX}-{year}-"

    for _ in range(10):
        existing = (
            School.objects
            .filter(registration_number__startswith=prefix)
            .values_list("registration_number", flat=True)
        )

        highest = max(
            (
                int(number.rsplit("-", 1)[1])
                for number in existing
                if number.rsplit("-", 1)[1].isdigit()
            ),
            default=0
        )

        school.registration_number = f"{prefix}{highest + 1:05d}"

        try:
            with transaction.atomic():
                school.save(
                    update_fields=["registration_number", "updated_at"]
                )
            return school.registration_number

        except IntegrityError:
            school.registration_number = ""

    raise RuntimeError("Could not allocate a registration number.")


class SchoolStatusLog(models.Model):
    """Audit trail of platform decisions about a school."""

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="status_logs"
    )
    action = models.CharField(max_length=40)
    note = models.TextField(blank=True)

    performed_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class SchoolPaymentConfig(models.Model):
    """
    Payment configuration for a school collecting fees from parents.

    This is NOT used for Pseudosphere subscription payments.
    """

    class Provider(models.TextChoices):
        MPESA = "MPESA", "M-Pesa (Kenya)"
        MANUAL = (
            "MANUAL",
            "Manual only (cash / bank / mobile money recorded by accountant)"
        )

    school = models.OneToOneField(
        School,
        on_delete=models.CASCADE,
        related_name="payment_config"
    )

    provider = models.CharField(
        max_length=10,
        choices=Provider.choices,
        default=Provider.MANUAL
    )

    environment = models.CharField(max_length=12, default="sandbox")
    shortcode = models.CharField(max_length=20, blank=True)

    consumer_key = EncryptedTextField(blank=True)
    consumer_secret = EncryptedTextField(blank=True)
    passkey = EncryptedTextField(blank=True)

    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)


class SchoolSubscription(models.Model):
    """A paid-for period of access to Pseudosphere."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        CANCELLED = "CANCELLED", "Cancelled"

    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="subscriptions"
    )

    plan_name = models.CharField(max_length=60, default="Standard")
    starts_on = models.DateField()
    expires_on = models.DateField()

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.ACTIVE
    )

    notes = models.CharField(max_length=255, blank=True)

    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-expires_on", "-id"]


class SchoolSubscriptionPricing(models.Model):
    """
    Custom subscription price assigned by the Pseudosphere System Admin.

    Each school has its own price and billing period.
    """

    class Currency(models.TextChoices):
        KES = "KES", "Kenyan Shilling"
        SSP = "SSP", "South Sudanese Pound"

    school = models.OneToOneField(
        School,
        on_delete=models.CASCADE,
        related_name="subscription_pricing"
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    currency = models.CharField(
        max_length=3,
        choices=Currency.choices
    )

    months = models.PositiveSmallIntegerField(default=1)

    manual_payment_instructions = models.TextField(blank=True)

    is_active = models.BooleanField(default=True)

    updated_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["school__name"]

    def __str__(self):
        return (
            f"{self.school.name}: "
            f"{self.amount} {self.currency} / {self.months} month(s)"
        )


class SubscriptionPayment(models.Model):
    """
    Money paid to Pseudosphere for platform subscription access.

    These records are separate from school fee payments.
    Only SUCCESS payments count as platform earnings.
    """

    class Method(models.TextChoices):
        MPESA = "MPESA", "M-Pesa"
        MANUAL = "MANUAL", "Manual payment"

        # Retained for compatibility with older payment records.
        BANK = "BANK", "Bank transfer"
        CASH = "CASH", "Cash"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending verification"
        SUCCESS = "SUCCESS", "Successful"
        FAILED = "FAILED", "Failed"

    school = models.ForeignKey(
        School,
        on_delete=models.PROTECT,
        related_name="subscription_payments"
    )

    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="KES")
    months = models.PositiveSmallIntegerField(default=12)

    method = models.CharField(
        max_length=10,
        choices=Method.choices
    )

    reference = models.CharField(max_length=100, blank=True)

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True
    )

    phone_number = models.CharField(max_length=20, blank=True)

    merchant_request_id = models.CharField(max_length=100, blank=True)
    checkout_request_id = models.CharField(
        max_length=100,
        blank=True,
        db_index=True
    )

    result_description = models.CharField(max_length=500, blank=True)

    subscription = models.OneToOneField(
        SchoolSubscription,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="payment"
    )

    recorded_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+"
    )

    # Manual payment verification audit fields.
    submitted_at = models.DateTimeField(null=True, blank=True)

    verified_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+"
    )

    verified_at = models.DateTimeField(null=True, blank=True)

    verification_note = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return (
            f"{self.school.name} - "
            f"{self.amount} {self.currency} - {self.status}"
        )
