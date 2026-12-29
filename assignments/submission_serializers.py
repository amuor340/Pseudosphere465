from rest_framework import serializers
from .models import HomeworkSubmission, ClassAssignment

class HomeworkSubmissionSerializer(serializers.ModelSerializer):
    student_name = serializers.SerializerMethodField()
    assignment_title = serializers.CharField(source="assignment.title", read_only=True)
    e2ee_recipient_user_ids = serializers.SerializerMethodField()
    class Meta:
        model = HomeworkSubmission
        fields = ["id", "assignment", "assignment_title", "e2ee_recipient_user_ids", "student", "student_name", "text_response", "attachment", "status", "grade", "feedback", "submitted_at", "updated_at", "graded_by"]
        read_only_fields = ["id", "student", "status", "grade", "feedback", "submitted_at", "updated_at", "graded_by"]
    def get_fields(self):
        fields = super().get_fields()
        user = self.context.get("request").user if self.context.get("request") else None
        if user and getattr(user, "role", None) in {"TEACHER", "SCHOOL_ADMIN", "ACADEMIC_COORDINATOR"}:
            for name in ("status", "grade", "feedback", "graded_by"):
                fields[name].read_only = False
        return fields
    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}".strip()

    def get_e2ee_recipient_user_ids(self, obj):
        recipients = {str(obj.student.user_id)} if obj.student.user_id else set()
        recipients.add(str(obj.assignment.created_by_id))
        return sorted(recipients)

    def validate_text_response(self, value):
        if value and not value.startswith("e2ee:v1:"):
            raise serializers.ValidationError("Written responses must be encrypted on the student's device.")
        return value
    def validate_assignment(self, assignment):
        user = self.context["request"].user
        if user.role != "SUPER_ADMIN" and assignment.school_id != user.school_id:
            raise serializers.ValidationError("Assignment must belong to your school.")
        return assignment
