"""Create a read-only report of school-link inconsistencies for review."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db.models import F

from accounts.models import (
    AccountantProfile,
    AcademicCoordinatorProfile,
    ParentProfile,
    StudentProfile,
    TeacherProfile,
)
from assignments.models import TeacherAssignment
from classes.models import ClassRoom
from students.models import Student


class Command(BaseCommand):
    help = "Report school-link mismatches without changing any records."

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            help="Optional JSON output path. Without it, the report is printed to stdout.",
        )

    @staticmethod
    def _id(value):
        return str(value) if value is not None else None

    def handle(self, *args, **options):
        profile_mismatches = []
        for model in (
            ParentProfile,
            TeacherProfile,
            StudentProfile,
            AccountantProfile,
            AcademicCoordinatorProfile,
        ):
            for row in model.objects.exclude(school_id=F("user__school_id")).values(
                "id", "school_id", "user_id", "user__school_id"
            ):
                profile_mismatches.append({
                    "model": model.__name__,
                    "profile_id": self._id(row["id"]),
                    "profile_school_id": self._id(row["school_id"]),
                    "user_id": self._id(row["user_id"]),
                    "user_school_id": self._id(row["user__school_id"]),
                })

        student_class_mismatches = [
            {
                "student_id": self._id(row["id"]),
                "student_school_id": self._id(row["school_id"]),
                "classroom_id": self._id(row["classroom_id"]),
                "classroom_school_id": self._id(row["classroom__school_id"]),
            }
            for row in Student.objects.exclude(
                school_id=F("classroom__school_id")
            ).values("id", "school_id", "classroom_id", "classroom__school_id")
        ]

        class_teacher_assignments = list(
            TeacherAssignment.objects.filter(is_class_teacher=True).values_list(
                "classroom_id", "teacher_id", "is_active"
            )
        )
        active_by_class = {
            classroom_id: teacher_id
            for classroom_id, teacher_id, is_active in class_teacher_assignments
            if is_active
        }
        classrooms = {
            row["id"]: row
            for row in ClassRoom.objects.values("id", "school_id", "class_teacher_id")
        }
        class_teacher_mismatches = []
        for row in classrooms.values():
            if row["class_teacher_id"] is None:
                continue
            assigned_teacher_id = active_by_class.get(row["id"])
            if assigned_teacher_id != row["class_teacher_id"]:
                class_teacher_mismatches.append({
                    "classroom_id": self._id(row["id"]),
                    "school_id": self._id(row["school_id"]),
                    "class_teacher_profile_id": self._id(row["class_teacher_id"]),
                    "active_assignment_teacher_profile_id": self._id(assigned_teacher_id),
                })
        for classroom_id, teacher_id, is_active in class_teacher_assignments:
            if is_active:
                classroom = classrooms.get(classroom_id)
                if classroom and classroom["class_teacher_id"] != teacher_id:
                    item = {
                        "classroom_id": self._id(classroom_id),
                        "school_id": self._id(classroom["school_id"]),
                        "class_teacher_profile_id": self._id(classroom["class_teacher_id"]),
                        "active_assignment_teacher_profile_id": self._id(teacher_id),
                    }
                    if item not in class_teacher_mismatches:
                        class_teacher_mismatches.append(item)

        report = {
            "read_only": True,
            "profile_user_school_mismatches": profile_mismatches,
            "student_classroom_school_mismatches": student_class_mismatches,
            "class_teacher_source_mismatches": class_teacher_mismatches,
            "counts": {
                "profile_user_school_mismatches": len(profile_mismatches),
                "student_classroom_school_mismatches": len(student_class_mismatches),
                "class_teacher_source_mismatches": len(class_teacher_mismatches),
            },
        }
        rendered = json.dumps(report, indent=2, default=str)
        output = options.get("output")
        if output:
            path = Path(output).expanduser().resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(rendered + "\n", encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"Read-only link audit written to {path}"))
        else:
            self.stdout.write(rendered)
