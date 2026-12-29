"""Encrypted-at-rest text field for payment secrets (M-Pesa consumer key/secret, passkey).

Values are encrypted with Fernet. The key comes from FIELD_ENCRYPTION_KEY (a Fernet key) when set,
otherwise it is derived from SECRET_KEY. If you rotate SECRET_KEY without setting FIELD_ENCRYPTION_KEY,
stored secrets can no longer be read and must be re-entered by the school administrator.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import models

PREFIX = "enc$"


def _fernet():
    key = getattr(settings, "FIELD_ENCRYPTION_KEY", "") or ""
    if not key:
        key = base64.urlsafe_b64encode(hashlib.sha256(("pseudosphere-fields:" + settings.SECRET_KEY).encode()).digest()).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


class EncryptedTextField(models.TextField):
    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if not value or value.startswith(PREFIX):
            return value
        return PREFIX + _fernet().encrypt(value.encode()).decode()

    def from_db_value(self, value, expression, connection):
        if not value or not value.startswith(PREFIX):
            return value  # legacy plain-text value; it is encrypted the next time it is saved
        try:
            return _fernet().decrypt(value[len(PREFIX):].encode()).decode()
        except InvalidToken:
            return ""
