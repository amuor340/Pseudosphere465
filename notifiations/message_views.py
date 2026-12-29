from django.db.models import Q
from django.utils import timezone
import json
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import ValidationError
from accounts.models import CustomUser
from .models import EncryptionDevice, InternalMessage, Notification
from .message_serializers import InternalMessageSerializer


class EncryptionDeviceView(APIView):
    """Register and list only the signed-in user's public encryption keys."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        devices = EncryptionDevice.objects.filter(user=request.user).values("device_id", "public_key")
        return Response(list(devices))

    def post(self, request):
        device_id = request.data.get("device_id")
        public_key = request.data.get("public_key")
        if not isinstance(public_key, dict) or public_key.get("kty") != "RSA" or not public_key.get("n") or not public_key.get("e"):
            raise ValidationError({"public_key": "A valid RSA public key is required."})
        if len(str(public_key)) > 4096:
            raise ValidationError({"public_key": "The public key is too large."})
        try:
            from uuid import UUID
            device_id = UUID(str(device_id))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError({"device_id": "A valid device ID is required."})
        encoded_key = json.dumps(public_key, sort_keys=True, separators=(",", ":"))
        device = EncryptionDevice.objects.filter(user=request.user, device_id=device_id).first()
        if device and device.public_key != encoded_key:
            return Response({"detail": "This device is already registered with a different key."}, status=status.HTTP_409_CONFLICT)
        if device is None:
            device = EncryptionDevice.objects.create(user=request.user, device_id=device_id, public_key=encoded_key)
        else:
            device.save(update_fields=["last_seen"])
        return Response({"device_id": str(device.device_id)}, status=status.HTTP_200_OK)


class UserEncryptionKeysView(APIView):
    """Expose public keys only inside the same messaging boundary."""
    permission_classes = [IsAuthenticated]

    def get(self, request, user_id):
        sender = request.user
        recipient = CustomUser.objects.filter(pk=user_id, is_active=True).first()
        if recipient is None:
            return Response({"detail": "User not found."}, status=status.HTTP_404_NOT_FOUND)
        if sender.role == CustomUser.Role.SUPER_ADMIN:
            allowed = recipient.role == CustomUser.Role.SCHOOL_ADMIN and recipient.school_id is not None
        else:
            allowed = bool(sender.school_id and recipient.school_id == sender.school_id and recipient.id != sender.id)
            if sender.role in [CustomUser.Role.PARENT, CustomUser.Role.STUDENT]:
                allowed = allowed and recipient.role in [
                    CustomUser.Role.SCHOOL_ADMIN,
                    CustomUser.Role.ACADEMIC_COORDINATOR,
                    CustomUser.Role.TEACHER,
                    CustomUser.Role.ACCOUNTANT,
                ]
                if sender.role == CustomUser.Role.STUDENT and recipient.role == CustomUser.Role.PARENT:
                    from students.models import Student
                    allowed = bool(Student.objects.filter(user=sender, parent__user=recipient).exists())
        if not allowed:
            return Response({"detail": "You cannot access encryption keys for this user."}, status=status.HTTP_403_FORBIDDEN)
        devices = EncryptionDevice.objects.filter(user=recipient).values("device_id", "public_key")
        return Response(list(devices))


class InternalMessageViewSet(viewsets.ModelViewSet):
    serializer_class = InternalMessageSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        user = self.request.user
        qs = InternalMessage.objects.select_related("school", "sender", "recipient")
        if user.role == CustomUser.Role.SUPER_ADMIN:
            return qs.filter(Q(sender=user) | Q(recipient=user))
        if not user.school_id:
            return qs.none()
        return qs.filter(school_id=user.school_id).filter(Q(sender=user) | Q(recipient=user))

    def perform_create(self, serializer):
        sender = self.request.user
        recipient = serializer.validated_data["recipient"]
        if sender.role == CustomUser.Role.SUPER_ADMIN:
            if recipient.role != CustomUser.Role.SCHOOL_ADMIN:
                raise PermissionDenied("The Pseudosphere System Admin can message school administrators only.")
            school = recipient.school
            if school is None:
                raise PermissionDenied("Platform messages must target a user assigned to a school.")
        else:
            school = sender.school
            if school is None or recipient.school_id != school.id:
                raise PermissionDenied("You can only message users in your own school.")
        message = serializer.save(sender=sender, school=school)
        Notification.objects.create(
            recipient=recipient,
            triggered_by=sender,
            notification_type=Notification.NotificationType.GENERAL,
            title=f"New message: {message.subject}",
            message=f"You received a message from {sender.get_full_name() or sender.username}.",
        )

    @action(detail=True, methods=["post"])
    def mark_read(self, request, pk=None):
        message = self.get_object()
        if message.recipient_id != request.user.id:
            raise PermissionDenied("Only the recipient can mark this message as read.")
        message.is_read = True
        message.read_at = timezone.now()
        message.save(update_fields=["is_read", "read_at"])
        return Response(self.get_serializer(message).data, status=status.HTTP_200_OK)

    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        count = self.get_queryset().filter(recipient=request.user, is_read=False).count()
        return Response({"unread_count": count})

    @action(detail=False, methods=["get"])
    def inbox(self, request):
        qs = self.get_queryset().filter(recipient=request.user)
        return Response(self.get_serializer(qs, many=True).data)

    @action(detail=False, methods=["get"])
    def sent(self, request):
        qs = self.get_queryset().filter(sender=request.user)
        return Response(self.get_serializer(qs, many=True).data)
