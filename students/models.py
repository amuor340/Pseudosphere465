from django.core.exceptions import ValidationError
from django.db import models

from accounts.models import ParentProfile, CustomUser
from classes.models import ClassRoom


class Student(models.Model):
    class Gender(models.TextChoices):
        MALE = "Male", "Male"
        FEMALE = "Female", "Female"

    class Status(models.TextChoices):
        ACTIVE = "Active", "Active"
        TRANSFERRED = "Transferred", "Transferred"
        GRADUATED = "Graduated", "Graduated"

    user = models.OneToOneField(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_record",
        limit_choices_to={"role": "STUDENT"},
    )

    school = models.ForeignKey(
        "schools.School",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="students",
        db_index=True,
    )

    admission_number = models.CharField(max_length=20, db_index=True)

    # Uniqueness is tenant-scoped below. Do not also set unique=True here,
    # otherwise two different schools cannot reuse an assessment number.
    assessment_number = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        db_index=True,
    )

    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    gender = models.CharField(max_length=10, choices=Gender.choices)
    date_of_birth = models.DateField()

    classroom = models.ForeignKey(
        ClassRoom,
        on_delete=models.PROTECT,
        related_name="students",
    )

    parent = models.ForeignKey(
        ParentProfile,
        on_delete=models.PROTECT,
        related_name="children",
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    guardian_phone = models.CharField(max_length=20, blank=True)
    photo = models.ImageField(upload_to="students/", blank=True, null=True)
    date_admitted = models.DateField(auto_now_add=True)
    date_left = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["admission_number", "first_name", "last_name"]
        verbose_name = "Student"
        verbose_name_plural = "Students"
        constraints = [
            models.UniqueConstraint(
                fields=["school", "admission_number"],
                name="unique_school_admission_number",
            ),
            models.UniqueConstraint(
                fields=["school", "assessment_number"],
                name="unique_school_assessment_number",
            ),
        ]

    def clean(self):
        errors = {}

        classroom_school_id = (
            self.classroom.school_id if self.classroom_id else None
        )
        if not classroom_school_id:
            errors["classroom"] = "The classroom must be assigned to a school."
        elif self.school_id and self.school_id != classroom_school_id:
            errors["classroom"] = "Student and classroom must belong to the same school."
        else:
            # Classroom is the authoritative tenant for the student record.
            self.school_id = classroom_school_id

        if self.user_id:
            if self.user.role != CustomUser.Role.STUDENT:
                errors["user"] = "Only a student login account can be linked."
            if classroom_school_id and self.user.school_id != classroom_school_id:
                errors["user"] = "The student login account must belong to the same school."

        if self.parent_id:
            parent_user = self.parent.user
            parent_school_id = getattr(self.parent, "school_id", None) or parent_user.school_id
            if classroom_school_id and parent_school_id and parent_school_id != classroom_school_id:
                errors["parent"] = "Parent and student must belong to the same school."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Enforce tenant boundaries even when a record is saved outside DRF.
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.admission_number})"


class StudentTransfer(models.Model):
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="transfers",
    )
    from_classroom = models.ForeignKey(
        ClassRoom,
        on_delete=models.PROTECT,
        related_name="transfers_from",
    )
    to_classroom = models.ForeignKey(
        ClassRoom,
        on_delete=models.PROTECT,
        related_name="transfers_to",
    )
    transferred_by = models.ForeignKey(
        CustomUser,
        on_delete=models.PROTECT,
        related_name="student_transfers",
    )
    reason = models.TextField(blank=True)
    transfer_date = models.DateField(auto_now_add=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-transfer_date"]
        verbose_name = "Student Transfer"
        verbose_name_plural = "Student Transfers"

    def clean(self):
        errors = {}
        if self.from_classroom_id and self.to_classroom_id:
            if self.from_classroom_id == self.to_classroom_id:
                errors["to_classroom"] = "Student cannot be transferred to the same classroom."
            school_id = self.student.school_id if self.student_id else None
            if (
                not school_id
                or self.from_classroom.school_id != school_id
                or self.to_classroom.school_id != school_id
            ):
                errors["to_classroom"] = "The student and both classrooms must belong to the same school."
            if self.student_id and self.from_classroom_id != self.student.classroom_id:
                errors["from_classroom"] = "The selected from_classroom is not the student's current classroom."

        if self.transferred_by_id and self.student_id:
            actor = self.transferred_by
            if actor.role != CustomUser.Role.SUPER_ADMIN:
                if not actor.school_id or actor.school_id != self.student.school_id:
                    errors["transferred_by"] = "The person performing the transfer must belong to the student's school."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.student} : {self.from_classroom} → {self.to_classroom}"
