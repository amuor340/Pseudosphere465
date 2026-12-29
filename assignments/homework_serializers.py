from rest_framework import serializers
from .models import AssignmentAttachment, ClassAssignment
from accounts.media import media_url


ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".txt", ".png", ".jpg", ".jpeg", ".webp"}
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILES = 10


def validate_homework_file(upload):
    """Type and size check used for every file a teacher attaches."""
    from pathlib import Path
    if upload.size > MAX_FILE_BYTES:
        raise serializers.ValidationError(f"{upload.name}: files must be 10 MB or smaller.")
    if Path(upload.name).suffix.lower() not in ALLOWED_EXTENSIONS:
        raise serializers.ValidationError(f"{upload.name}: allowed files are PDF, Word, PowerPoint, Excel, text and images.")
    return upload


class AssignmentAttachmentSerializer(serializers.ModelSerializer):
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = AssignmentAttachment
        fields = ["id", "original_name", "content_type", "size", "download_url"]

    def get_download_url(self, obj):
        request = self.context.get("request")
        path = f"/api/assignments/homework/{obj.assignment_id}/attachments/{obj.id}/download/"
        return request.build_absolute_uri(path) if request else path


class ClassAssignmentSerializer(serializers.ModelSerializer):
    attachments = AssignmentAttachmentSerializer(many=True, read_only=True)
    classroom_name = serializers.SerializerMethodField()
    subject_name = serializers.CharField(source="subject.name", read_only=True)
    teacher_name = serializers.SerializerMethodField()
    teacher_photo = serializers.SerializerMethodField()
    attachment_url = serializers.SerializerMethodField()
    e2ee_recipient_user_ids = serializers.SerializerMethodField()

    class Meta:
        model = ClassAssignment
        fields = ["id", "school", "classroom", "classroom_name", "subject", "subject_name", "created_by", "teacher_name", "teacher_photo", "e2ee_recipient_user_ids", "title", "instructions", "attachment", "attachment_url", "attachments", "due_date", "created_at", "updated_at"]
        read_only_fields = ["id", "school", "created_by", "created_at", "updated_at", "teacher_name"]

    def get_classroom_name(self, obj):
        return str(obj.classroom)

    def get_teacher_name(self, obj):
        return obj.created_by.get_full_name() or obj.created_by.username

    def get_teacher_photo(self, obj):
        return media_url(self.context.get("request"), obj.created_by.profile_picture)

    def get_e2ee_recipient_user_ids(self, obj):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return []
        user = request.user
        recipients = {str(user.id), str(obj.created_by_id)}
        return sorted(recipients)

    def get_attachment_url(self, obj):
        request = self.context.get("request")
        if not obj.attachment:
            return None
        url = obj.attachment.url
        return request.build_absolute_uri(url) if request else url

    def validate_attachment(self, value):
        if value:
            if value.size > 10 * 1024 * 1024:
                raise serializers.ValidationError("Attachments must be 10 MB or smaller.")
            allowed = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".png", ".jpg", ".jpeg"}
            from pathlib import Path
            if Path(value.name).suffix.lower() not in allowed:
                raise serializers.ValidationError("Allowed attachments: PDF, Word, PowerPoint, PNG, or JPEG files.")
        return value

    def validate(self, attrs):
        request = self.context.get("request")
        if request and request.user.is_authenticated:
            user = request.user
            classroom = attrs.get("classroom", getattr(self.instance, "classroom", None))
            subject = attrs.get("subject", getattr(self.instance, "subject", None))
            if user.role != "SUPER_ADMIN":
                if not user.school_id or not classroom or classroom.school_id != user.school_id:
                    raise serializers.ValidationError({"classroom": "Choose a classroom from your school."})
                if subject and subject.school_id != user.school_id:
                    raise serializers.ValidationError({"subject": "Choose a subject from your school."})
        return attrs
