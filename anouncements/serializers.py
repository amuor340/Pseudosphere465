
from rest_framework import serializers

from .models import Announcement
from accounts.models import CustomUser


class AnnouncementSerializer(serializers.ModelSerializer):

    # Allow an empty recipient for audience announcements.
    recipient = serializers.PrimaryKeyRelatedField(
        queryset=CustomUser.objects.all(),
        required=False,
        allow_null=True,
    )

    created_by_name = serializers.SerializerMethodField()
    recipient_name = serializers.SerializerMethodField()

    class Meta:
        model = Announcement

        fields = [
            "id",
            "title",
            "message",
            "priority",
            "target",
            "recipient",
            "recipient_name",
            "created_by",
            "created_by_name",
            "is_active",
            "created_at",
            "updated_at",
        ]

        read_only_fields = [
            "created_by",
            "created_at",
            "updated_at",
        ]

    # =====================================================
    # RECIPIENT VALIDATION
    # =====================================================

    def validate_recipient(self, recipient):

        request = self.context.get("request")

        # Audience announcements do not require an individual recipient.
        if recipient is None:
            return None

        if not request or not request.user.is_authenticated:
            raise serializers.ValidationError(
                "Authentication is required."
            )

        user = request.user

        # Platform Super Admin can send across schools.
        if user.role == CustomUser.Role.SUPER_ADMIN:
            return recipient

        # Other users must have an assigned school.
        if not user.school_id:
            raise serializers.ValidationError(
                "Your account is not assigned to a school."
            )

        # Individual recipients must belong to the same school.
        if recipient.school_id != user.school_id:
            raise serializers.ValidationError(
                "Recipients must belong to your school."
            )

        return recipient

    # =====================================================
    # RECIPIENT NAME
    # =====================================================

    def get_recipient_name(self, obj):

        if obj.recipient:
            return (
                obj.recipient.get_full_name()
                or obj.recipient.username
            )

        return None

    # =====================================================
    # CREATOR NAME
    # =====================================================

    def get_created_by_name(self, obj):

        if obj.created_by:
            return (
                obj.created_by.get_full_name()
                or obj.created_by.username
            )

        return None
