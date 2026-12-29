from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from accounts.models import CustomUser, ParentProfile
from accounts.media import media_url
from students.models import Student, StudentTransfer
from classes.models import ClassRoom


class StudentSerializer(serializers.ModelSerializer):
    classroom_name = serializers.SerializerMethodField()
    class_teacher = serializers.SerializerMethodField()
    parent_name = serializers.SerializerMethodField()
    parent_photo = serializers.SerializerMethodField()
    username = serializers.SerializerMethodField()

    phone_number = serializers.CharField(
        write_only=True, required=False, allow_blank=False
    )

    # Queryset is intentionally broad here. validate() checks the selected
    # account against the classroom's school, including for Super Admins.
    user = serializers.PrimaryKeyRelatedField(
        queryset=CustomUser.objects.filter(role=CustomUser.Role.STUDENT),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Student
        fields = [
            "id", "user", "username",
            "admission_number", "assessment_number",
            "first_name", "last_name", "gender", "date_of_birth",
            "classroom", "classroom_name", "class_teacher",
            "phone_number", "guardian_phone", "parent_name", "parent_photo",
            "status", "photo", "date_admitted", "date_left",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "guardian_phone", "date_admitted", "created_at",
            "updated_at", "classroom_name", "class_teacher",
            "parent_name", "username",
        ]

    def get_username(self, obj):
        return obj.user.username if obj.user_id else None

    def get_classroom_name(self, obj):
        return str(obj.classroom) if obj.classroom_id else None

    def get_class_teacher(self, obj):
        teacher = getattr(obj.classroom, "class_teacher", None)
        if teacher and teacher.user_id:
            return teacher.user.get_full_name() or teacher.user.username
        return None

    def get_parent_name(self, obj):
        if obj.parent_id and obj.parent.user_id:
            return obj.parent.user.get_full_name() or obj.parent.user.username
        return None

    def get_parent_photo(self, obj):
        request = self.context.get("request")
        if obj.parent_id and obj.parent.user_id:
            return media_url(request, obj.parent.user.profile_picture)
        return None

    def validate_photo(self, value):
        from accounts.validators import validate_profile_image
        try:
            return validate_profile_image(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))

    @staticmethod
    def _profile_school_id(profile):
        # ParentProfile deployments may carry an explicit school FK.
        explicit_school_id = getattr(profile, "school_id", None)
        user_school_id = getattr(profile.user, "school_id", None)
        if explicit_school_id and user_school_id and explicit_school_id != user_school_id:
            raise serializers.ValidationError(
                {"phone_number": "The parent profile has inconsistent school ownership."}
            )
        return explicit_school_id or user_school_id

    def validate_user(self, value):
        if value is None:
            return value

        qs = Student.objects.filter(user=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                "This login account is already linked to another student record."
            )
        return value

    def validate(self, attrs):
        request = self.context.get("request")
        actor = getattr(request, "user", None)
        classroom = attrs.get(
            "classroom",
            getattr(self.instance, "classroom", None),
        )
        linked_user = attrs.get("user", getattr(self.instance, "user", None))

        if classroom is None:
            raise serializers.ValidationError({"classroom": "A classroom is required."})
        classroom_school_id = classroom.school_id
        if not classroom_school_id:
            raise serializers.ValidationError(
                {"classroom": "The selected classroom is not assigned to a school."}
            )

        # Every student record must be tenant-bound to its classroom.
        if self.instance and self.instance.school_id and self.instance.school_id != classroom_school_id:
            raise serializers.ValidationError(
                {"classroom": "A student cannot be moved to a classroom in another school. Use the transfer process."}
            )

        if actor and actor.is_authenticated:
            if actor.role != CustomUser.Role.SUPER_ADMIN:
                if not actor.school_id:
                    raise serializers.ValidationError(
                        {"school": "Your account is not assigned to a school."}
                    )
                if classroom_school_id != actor.school_id:
                    raise serializers.ValidationError(
                        {"classroom": "Choose a classroom from your school."}
                    )

        if linked_user:
            if linked_user.role != CustomUser.Role.STUDENT:
                raise serializers.ValidationError(
                    {"user": "Only a student login account can be linked."}
                )
            if linked_user.school_id != classroom_school_id:
                raise serializers.ValidationError(
                    {"user": "The student login account must belong to the classroom's school."}
                )

        parent = self.instance.parent if self.instance else None
        phone_number = attrs.get("phone_number")
        if phone_number:
            parent = self._resolve_parent(phone_number, classroom_school_id)
        elif self.instance and parent:
            parent_school_id = self._profile_school_id(parent)
            if parent_school_id and parent_school_id != classroom_school_id:
                raise serializers.ValidationError(
                    {"parent": "The parent account must belong to the student's school."}
                )

        attrs["_resolved_parent"] = parent
        attrs["_school_id"] = classroom_school_id
        return attrs

    def validate_phone_number(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter a parent/guardian phone number.")
        return value

    def _resolve_parent(self, phone_number, school_id):
        profiles = ParentProfile.objects.select_related("user").filter(
            user__phone_number=phone_number,
            user__school_id=school_id,
        )
        profile = profiles.first()
        if profile:
            explicit_school_id = getattr(profile, "school_id", None)
            if explicit_school_id and explicit_school_id != school_id:
                raise serializers.ValidationError({
                    "phone_number": "This parent profile belongs to another school."
                })
            return profile

        # A guardian can have another staff role, but the account must be
        # explicitly attached to this same school. Never create a profile
        # for a user from a different tenant.
        users = CustomUser.objects.filter(
            phone_number=phone_number,
            school_id=school_id,
            is_active=True,
        ).exclude(
            role__in=[CustomUser.Role.STUDENT, CustomUser.Role.SUPER_ADMIN]
        )
        count = users.count()
        if count == 1:
            # Return the account here. The ParentProfile is created only in
            # create()/update(), after all serializer validation has passed.
            return users.first()
        if count == 0:
            message = (
                "No guardian account at this school has this phone number. "
                "Register the parent first or use the phone number saved on their account."
            )
        else:
            message = (
                "More than one account uses this phone number. "
                "Ask the parent to update their account details."
            )
        raise serializers.ValidationError({"phone_number": message})

    def create(self, validated_data):
        phone_number = validated_data.pop("phone_number", None)
        parent = validated_data.pop("_resolved_parent", None)
        school_id = validated_data.pop("_school_id")
        validated_data.pop("guardian_phone", None)

        if not phone_number:
            raise serializers.ValidationError({
                "phone_number": "Parent/guardian phone number is required to register a student."
            })
        if isinstance(parent, CustomUser):
            parent, _ = ParentProfile.objects.get_or_create(
                user=parent,
                defaults={"school_id": school_id},
            )
        if not parent:
            parent = self._resolve_parent(phone_number, school_id)
            if isinstance(parent, CustomUser):
                parent, _ = ParentProfile.objects.get_or_create(
                    user=parent,
                    defaults={"school_id": school_id},
                )
        if not validated_data.get("photo"):
            raise serializers.ValidationError({
                "photo": "A student photo is required to register a student."
            })

        student = Student.objects.create(
            parent=parent,
            guardian_phone=phone_number,
            school_id=school_id,
            **validated_data,
        )
        if student.user_id and student.photo and not student.user.profile_picture:
            student.user.profile_picture.name = student.photo.name
            student.user.save(update_fields=["profile_picture"])
        return student

    def update(self, instance, validated_data):
        phone_number = validated_data.pop("phone_number", None)
        parent = validated_data.pop("_resolved_parent", None)
        school_id = validated_data.pop("_school_id", instance.school_id)
        validated_data.pop("guardian_phone", None)

        if phone_number:
            if not parent:
                parent = self._resolve_parent(phone_number, school_id)
            if isinstance(parent, CustomUser):
                parent, _ = ParentProfile.objects.get_or_create(
                    user=parent,
                    defaults={"school_id": school_id},
                )
            instance.parent = parent
            instance.guardian_phone = phone_number

        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        instance.school_id = school_id
        instance.save()
        if instance.user_id and instance.photo and not instance.user.profile_picture:
            instance.user.profile_picture.name = instance.photo.name
            instance.user.save(update_fields=["profile_picture"])
        return instance


class StudentListSerializer(serializers.ModelSerializer):
    classroom_name = serializers.SerializerMethodField()
    class_teacher = serializers.SerializerMethodField()
    parent_name = serializers.SerializerMethodField()
    parent_photo = serializers.SerializerMethodField()
    username = serializers.SerializerMethodField()

    class Meta:
        model = Student
        fields = [
            "id", "user", "username",
            "admission_number", "assessment_number",
            "first_name", "last_name", "gender", "date_of_birth",
            "classroom", "classroom_name", "class_teacher",
            "parent_name", "parent_photo", "status", "photo",
            "date_admitted", "date_left", "created_at", "updated_at",
        ]
        read_only_fields = fields

    def get_username(self, obj):
        return obj.user.username if obj.user_id else None

    def get_classroom_name(self, obj):
        return str(obj.classroom) if obj.classroom_id else None

    def get_class_teacher(self, obj):
        teacher = getattr(obj.classroom, "class_teacher", None)
        if teacher and teacher.user_id:
            return teacher.user.get_full_name() or teacher.user.username
        return None

    def get_parent_name(self, obj):
        if obj.parent_id and obj.parent.user_id:
            return obj.parent.user.get_full_name() or obj.parent.user.username
        return None

    def get_parent_photo(self, obj):
        request = self.context.get("request")
        if obj.parent_id and obj.parent.user_id:
            return media_url(request, obj.parent.user.profile_picture)
        return None


class StudentTransferSerializer(serializers.ModelSerializer):
    student_name = serializers.SerializerMethodField()
    from_classroom_name = serializers.SerializerMethodField()
    to_classroom_name = serializers.SerializerMethodField()
    transferred_by_name = serializers.SerializerMethodField()

    class Meta:
        model = StudentTransfer
        fields = [
            "id", "student", "student_name",
            "from_classroom", "from_classroom_name",
            "to_classroom", "to_classroom_name",
            "transferred_by", "transferred_by_name",
            "reason", "transfer_date", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "student_name", "from_classroom_name",
            "to_classroom_name", "transferred_by",
            "transferred_by_name", "transfer_date",
            "created_at", "updated_at",
        ]

    def get_student_name(self, obj):
        return str(obj.student)

    def get_from_classroom_name(self, obj):
        return str(obj.from_classroom)

    def get_to_classroom_name(self, obj):
        return str(obj.to_classroom)

    def get_transferred_by_name(self, obj):
        if obj.transferred_by_id:
            return obj.transferred_by.get_full_name() or obj.transferred_by.username
        return None

    def validate(self, attrs):
        student = attrs.get("student")
        from_classroom = attrs.get("from_classroom")
        to_classroom = attrs.get("to_classroom")
        if not all((student, from_classroom, to_classroom)):
            raise serializers.ValidationError(
                "Student, current classroom and destination classroom are required."
            )
        if from_classroom.pk == to_classroom.pk:
            raise serializers.ValidationError({
                "to_classroom": "Student cannot be transferred to the same classroom."
            })
        if student.classroom_id != from_classroom.pk:
            raise serializers.ValidationError({
                "from_classroom": "The student's current classroom does not match the selected classroom."
            })

        school_id = student.school_id
        if not school_id or from_classroom.school_id != school_id or to_classroom.school_id != school_id:
            raise serializers.ValidationError({
                "to_classroom": "The student and both classrooms must belong to the same school."
            })

        request = self.context.get("request")
        actor = getattr(request, "user", None)
        if actor and actor.is_authenticated:
            if actor.role != CustomUser.Role.SUPER_ADMIN:
                if not actor.school_id or actor.school_id != school_id:
                    raise serializers.ValidationError(
                        "You can only transfer students within your own school."
                    )
        return attrs
