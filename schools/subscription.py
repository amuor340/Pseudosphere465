"""
Subscription / entitlement rules for schools.

Policy (controlled suspension, never data loss):
  * a school with an active subscription period has full access;
  * after the period ends there is a grace window (SUBSCRIPTION_GRACE_DAYS, default 14) in which the
    school can still VIEW everything but cannot change data;
  * after the grace window access is blocked except for the subscription/payment pages;
  * a school suspended or not yet approved is blocked;
  * nothing is ever deleted. A platform admin (or a successful subscription payment) restores access.
"""
import datetime

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import School, SchoolStatusLog, SchoolSubscription


def grace_days():
    return int(getattr(settings, "SUBSCRIPTION_GRACE_DAYS", 14))


def current_subscription(school):
    return school.subscriptions.filter(status=SchoolSubscription.Status.ACTIVE).order_by("-expires_on", "-id").first()


def access_state(school, today=None):
    """Describe a school's entitlement right now."""
    today = today or timezone.localdate()
    base = {"expires_on": None, "days_left": None, "read_only": False, "blocked": False, "code": "active", "message": ""}

    if school.status != School.Status.APPROVED:
        label = {"PENDING": "pending approval", "REJECTED": "rejected", "SUSPENDED": "suspended"}.get(school.status, school.status.lower())
        code = "school_suspended" if school.status == School.Status.SUSPENDED else "school_not_active"
        return {**base, "blocked": True, "code": code, "message": f"This school is {label}. Contact the Pseudosphere team."}

    subscription = current_subscription(school)
    if subscription is None:
        return {**base, "blocked": True, "code": "subscription_expired",
                "message": "This school has no active subscription. Please renew to continue. All your data is safe."}

    days_left = (subscription.expires_on - today).days
    base.update(expires_on=subscription.expires_on, days_left=days_left)
    if days_left >= 0:
        return {**base, "code": "active" if days_left > 14 else "expiring_soon",
                "message": "" if days_left > 14 else f"Your subscription expires in {days_left} day(s)."}
    if -days_left <= grace_days():
        return {**base, "read_only": True, "code": "subscription_grace",
                "message": "Your subscription has expired. You can view your data but cannot make changes until you renew."}
    return {**base, "blocked": True, "code": "subscription_expired",
            "message": "Your subscription has expired. Please renew to continue. All your data is safe and will be available again."}


@transaction.atomic
def extend_subscription(school, *, months=None, expires_on=None, plan_name="Standard", by=None, note="", payment=None):
    """
    Add a subscription period. It starts the day after the current period ends (or today if the
    school has lapsed), so paying early never wastes time. Returns the new SchoolSubscription.
    """
    today = timezone.localdate()
    latest = current_subscription(school)
    starts_on = max(today, latest.expires_on + datetime.timedelta(days=1)) if latest else today
    if expires_on is None:
        if not months or months < 1:
            raise ValueError("Provide a number of months or an expiry date.")
        # calendar-month arithmetic without extra dependencies
        month_index = starts_on.month - 1 + int(months)
        year, month = starts_on.year + month_index // 12, month_index % 12 + 1
        day = min(starts_on.day, [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
        expires_on = datetime.date(year, month, day) - datetime.timedelta(days=1)
    if expires_on < starts_on:
        raise ValueError("The expiry date must be after the start date.")
    subscription = SchoolSubscription.objects.create(
        school=school, plan_name=plan_name, starts_on=starts_on, expires_on=expires_on, created_by=by, notes=note[:255],
    )
    if payment is not None:
        payment.subscription = subscription
        payment.save(update_fields=["subscription"])
    SchoolStatusLog.objects.create(
        school=school, action="subscription_extended", performed_by=by,
        note=f"{starts_on} → {expires_on}. {note}".strip(),
    )
    return subscription
