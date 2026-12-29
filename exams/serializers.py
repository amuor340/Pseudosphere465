
from rest_framework import serializers

from .models import Exam


class ExamSerializer(serializers.ModelSerializer):

    classroom_name = serializers.CharField(
        source="classroom.__str__",
        read_only=True,
    )

    subject_name = serializers.CharField(
        source="subject.name",
        read_only=True,
    )

    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Exam

        fields = [
            "id",
            "classroom",
            "classroom_name",
            "subject",
            "subject_name",
            "created_by",
            "created_by_name",
            "exam_type",
            "term",
            "academic_year",
            "exam_date",
            "total_marks",
            "created_at",
            "updated_at",
        ]

        read_only_fields = [
            "id",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def validate(self, attrs):
        classroom = attrs.get("classroom")
        subject = attrs.get("subject")

        if self.instance:
            classroom = classroom or self.instance.classroom
            subject = subject or self.instance.subject

        if classroom and subject:
            if classroom.school_id != subject.school_id:
                raise serializers.ValidationError({
                    "subject": (
                        "The selected subject and classroom "
                        "must belong to the same school."
                    )
                })

        return attrs

    def get_created_by_name(self, obj):
        if not obj.created_by:
            return None

        return (
            obj.created_by.get_full_name()
            or obj.created_by.username
        )
