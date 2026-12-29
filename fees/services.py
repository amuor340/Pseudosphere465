
"""
Safaricom Daraja (M-Pesa) client.

School fee payments use each school's own credentials.
Pseudosphere subscription payments use platform credentials.

The two payment systems have separate callback URLs.
Secrets are never logged or returned by an API.
"""

import base64
import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.utils import timezone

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
                "Daraja OAuth failed. HTTP=%s Response=%s",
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
        timestamp = timezone.localtime(
            timezone.now()
        ).strftime("%Y%m%d%H%M%S")

        password = base64.b64encode(
            (
                f"{config.shortcode}"
                f"{config.passkey}"
                f"{timestamp}"
            ).encode()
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

        try:
            amount = Decimal(str(amount))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("Invalid M-Pesa payment amount.")

        if amount <= 0 or amount != amount.to_integral_value():
            raise ValueError(
                "M-Pesa amount must be a positive whole number."
            )

        account_reference = str(account_reference).strip()
        transaction_desc = str(transaction_desc).strip()

        if not account_reference or len(account_reference) > 12:
            raise ValueError(
                "M-Pesa AccountReference must contain 1 to 12 characters."
            )

        if not transaction_desc or len(transaction_desc) > 13:
            raise ValueError(
                "M-Pesa TransactionDesc must contain 1 to 13 characters."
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
            "Amount": int(amount),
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
            logger.error(
                "Daraja STK Push failed. HTTP=%s Response=%s",
                response.status_code,
                response.text[:1000],
            )

        response.raise_for_status()

        return response.json()

    @classmethod
    def verify_stk_success(cls, config, checkout_request_id):
        if config is None:
            return (
                "unknown",
                "No payment configuration is available to verify this payment.",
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
                logger.warning(
                    "Daraja STK query failed. HTTP=%s Response=%s",
                    response.status_code,
                    response.text[:1000],
                )

            response.raise_for_status()
            data = response.json()

        except Exception as exc:
            logger.warning(
                "Daraja verification request failed: %s",
                exc.__class__.__name__,
            )
            return (
                "unknown",
                "Could not reach the payment provider.",
            )

        if str(data.get("ResponseCode")) != "0":
            return (
                "unknown",
                data.get("errorMessage")
                or data.get("ResponseDescription")
                or "Provider could not confirm.",
            )

        result_code = str(data.get("ResultCode", ""))

        if result_code == "0":
            return ("success", data.get("ResultDesc", ""))

        if result_code == "":
            return ("unknown", "No result yet.")

        return (
            "failed",
            data.get(
                "ResultDesc",
                "Payment was not completed.",
            ),
        )
