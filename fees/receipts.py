"""
Receipts and their delivery.

Rules (see the project requirements):
  * only a payment verified as SUCCESS ever gets a receipt;
  * receipt numbers run in sequence *per school*;
  * issuing is idempotent, so a repeated M-Pesa callback never creates a second receipt;
  * every automatic or manual send is logged in ReceiptDelivery.
"""
import logging
from decimal import Decimal

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone

from notifiations.models import Notification
from schools.models import School

from .models import FeePayment, ReceiptDelivery

logger = logging.getLogger(__name__)


def school_of(payment):
    student = payment.student_fee.student
    return student.school or getattr(student.classroom, "school", None)


def format_receipt_number(school, sequence):
    """e.g. PSA-2026-00001-000042 — the school's registration number plus its own running number."""
    prefix = school.registration_number or str(school.pk).split("-")[0].upper()
    return f"{prefix}-{sequence:06d}"


@transaction.atomic
def issue_receipt(payment):
    """
    Give a successful payment its receipt number. Safe to call repeatedly.
    Returns the payment, or None when it is not (yet) a successful payment.
    """
    payment = FeePayment.objects.select_for_update().select_related("student_fee__student__classroom").get(pk=payment.pk)
    if payment.payment_status != FeePayment.PaymentStatus.SUCCESS:
        return None
    if payment.receipt_sequence:
        return payment

    school = school_of(payment)
    if school is None:
        raise ValueError("This payment's student is not assigned to a school.")

    # Lock the school row so two simultaneous payments cannot take the same number.
    School.objects.select_for_update().get(pk=school.pk)
    last = FeePayment.objects.filter(school=school).aggregate(top=Max("receipt_sequence"))["top"] or 0
    payment.school = school
    payment.receipt_sequence = last + 1
    payment.receipt_number = format_receipt_number(school, payment.receipt_sequence)
    payment.receipt_issued_at = timezone.now()
    payment.save(update_fields=["school", "receipt_sequence", "receipt_number", "receipt_issued_at", "updated_at"])
    return payment


def balance_figures(payment):
    """Balance before and after this payment, counting only earlier *successful* payments."""
    student_fee = payment.student_fee
    earlier = (
        FeePayment.objects.filter(student_fee=student_fee, payment_status=FeePayment.PaymentStatus.SUCCESS, id__lt=payment.id)
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )
    before = student_fee.total_fee - earlier
    return before, before - payment.amount


def parent_user_of(payment):
    parent = payment.student_fee.student.parent
    return parent.user if parent else None


def _log(payment, channel, result, *, recipient=None, email="", detail="", sent_by=None, is_resend=False):
    ReceiptDelivery.objects.create(
        payment=payment, recipient=recipient, recipient_email=email, channel=channel,
        result=result, detail=detail[:255], sent_by=sent_by, is_resend=is_resend,
    )


def deliver_receipt(payment, sent_by=None, is_resend=False):
    """
    Make the receipt available to the child's parent: in-app notification + email.
    Never raises (a mail problem must not undo a payment); outcomes are logged.
    Returns a short summary dict for the API.
    """
    if payment.payment_status != FeePayment.PaymentStatus.SUCCESS or not payment.receipt_number:
        return {"sent": False, "detail": "Only successful payments have receipts."}

    parent_user = parent_user_of(payment)
    if parent_user is None:
        _log(payment, ReceiptDelivery.Channel.IN_APP, ReceiptDelivery.Result.SKIPPED,
             detail="No parent or guardian is linked to this student.", sent_by=sent_by, is_resend=is_resend)
        return {"sent": False, "detail": "No parent or guardian is linked to this student."}

    school = payment.school
    student = payment.student_fee.student
    before, after = balance_figures(payment)
    summary = (
        f"Receipt {payment.receipt_number} from {school.name}: KES {payment.amount} received for "
        f"{student.first_name} {student.last_name} (Adm {student.admission_number}). "
        f"Balance before KES {before}, remaining KES {after}."
    )

    try:
        Notification.objects.create(
            recipient=parent_user, triggered_by=sent_by,
            notification_type=Notification.NotificationType.FEES,
            title=f"Fee receipt {payment.receipt_number}", message=summary,
        )
        _log(payment, ReceiptDelivery.Channel.IN_APP, ReceiptDelivery.Result.SENT,
             recipient=parent_user, sent_by=sent_by, is_resend=is_resend)
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("Receipt notification failed for payment %s", payment.pk)
        _log(payment, ReceiptDelivery.Channel.IN_APP, ReceiptDelivery.Result.FAILED,
             recipient=parent_user, detail=str(exc), sent_by=sent_by, is_resend=is_resend)

    email = (parent_user.email or "").strip()
    if not email:
        _log(payment, ReceiptDelivery.Channel.EMAIL, ReceiptDelivery.Result.SKIPPED,
             recipient=parent_user, detail="The parent has no email address.", sent_by=sent_by, is_resend=is_resend)
        return {"sent": True, "email": False, "detail": "Receipt is in the parent's notifications; no email address on file."}

    link = f"{settings.FRONTEND_URL.rstrip('/')}/parent-dashboard/fees"
    body = (
        f"Dear {parent_user.get_full_name() or 'Parent/Guardian'},\n\n{summary}\n"
        f"Payment method: {payment.payment_method}\n"
        f"Reference: {payment.mpesa_receipt or payment.external_reference or '—'}\n"
        f"Date: {payment.payment_date}\n\n"
        f"You can view and print the full receipt here: {link}\n\n{school.name}"
    )
    try:
        send_mail(f"Fee receipt {payment.receipt_number} — {school.name}", body,
                  settings.DEFAULT_FROM_EMAIL, [email], fail_silently=False)
        _log(payment, ReceiptDelivery.Channel.EMAIL, ReceiptDelivery.Result.SENT,
             recipient=parent_user, email=email, sent_by=sent_by, is_resend=is_resend)
        return {"sent": True, "email": True, "detail": f"Receipt sent to {email}."}
    except Exception as exc:
        logger.exception("Receipt email failed for payment %s", payment.pk)
        _log(payment, ReceiptDelivery.Channel.EMAIL, ReceiptDelivery.Result.FAILED,
             recipient=parent_user, email=email, detail=str(exc), sent_by=sent_by, is_resend=is_resend)
        return {"sent": True, "email": False, "detail": "Receipt saved to notifications but the email could not be sent."}
