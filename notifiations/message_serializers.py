import json
from rest_framework import serializers
from accounts.models import CustomUser
from .models import InternalMessage


class InternalMessageSerializer(serializers.ModelSerializer):
    sender_name = serializers.SerializerMethodField()
    recipient_name = serializers.SerializerMethodField()
    sender_profile_picture = serializers.ImageField(source="sender.profile_picture", read_only=True)
    recipient_profile_picture = serializers.ImageField(source="recipient.profile_picture", read_only=True)

    class Meta:
        model = InternalMessage
        fields = ["id", "school", "sender", "sender_name", "sender_profile_picture", "recipient", "recipient_name", "recipient_profile_picture", "subject", "body", "is_read", "read_at", "created_at"]
        read_only_fields = ["id", "school", "sender", "sender_name", "recipient_name", "is_read", "read_at", "created_at"]

    def get_sender_name(self, obj):
        return obj.sender.get_full_name() or obj.sender.username

    def get_recipient_name(self, obj):
        return obj.recipient.get_full_name() or obj.recipient.username

    def validate_recipient(self, recipient):
        request = self.context.get("request")
        if not request:
            return recipient
        sender = request.user
        if recipient.id == sender.id:
            raise serializers.ValidationError("Choose another user as the recipient.")
        if sender.role in [CustomUser.Role.PARENT, CustomUser.Role.STUDENT] and recipient.role not in [CustomUser.Role.SCHOOL_ADMIN, CustomUser.Role.ACADEMIC_COORDINATOR, CustomUser.Role.TEACHER, CustomUser.Role.ACCOUNTANT]:
            raise serializers.ValidationError("Parents and students can message school staff, teachers, or the accountant.")
        if sender.role == CustomUser.Role.SUPER_ADMIN and recipient.role != CustomUser.Role.SCHOOL_ADMIN:
            raise serializers.ValidationError("The Pseudosphere System Admin can message school administrators only.")
        if sender.role != CustomUser.Role.SUPER_ADMIN and (not sender.school_id or recipient.school_id != sender.school_id):
            raise serializers.ValidationError("You can only message users in your own school.")
        if not recipient.is_active:
            raise serializers.ValidationError("This recipient account is inactive.")
        return recipient

    def validate(self, attrs):
        body = attrs.get("body", "").strip()
        if len(body) < 1:
            raise serializers.ValidationError({"body": "Message body cannot be empty."})
        if len(body) > 1_000_000:
            raise serializers.ValidationError({"body": "Message is too large."})
        if not body.startswith("e2ee:v1:"):
            raise serializers.ValidationError({"body": "Messages must be encrypted on the sender's device."})
        try:
            envelope = json.loads(body[len("e2ee:v1:"):])
        except (TypeError, ValueError):
            raise serializers.ValidationError({"body": "Encrypted message could not be read."})
        if not isinstance(envelope, dict) or not all(envelope.get(key) for key in ("iv", "ciphertext", "keys")) or not isinstance(envelope.get("keys"), list) or not envelope["keys"]:
            raise serializers.ValidationError({"body": "Encrypted message envelope is incomplete."})
        if any(not isinstance(key, dict) or not all(key.get(name) for name in ("user_id", "device_id", "key")) for key in envelope["keys"]):
            raise serializers.ValidationError({"body": "Encrypted message keys are incomplete."})
        if attrs.get("subject") != "Encrypted message":
            raise serializers.ValidationError({"subject": "Message subjects are encrypted with the message body."})
        return attrs
