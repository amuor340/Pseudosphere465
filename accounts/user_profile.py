from django.shortcuts import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.media import media_url, student_photo_url
from accounts.models import CustomUser

VIEWER_ROLES = {"SUPER_ADMIN", "SCHOOL_ADMIN", "ACADEMIC_COORDINATOR"}


class UserProfileDetailView(APIView):
    """
    GET accounts/users/<id>/profile/ — a full profile page for one person at the viewer's school.
    Only the school's administrators/coordinators may open it, and only for users of that school.
    Passwords, tokens and other security data are never part of the payload.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        viewer = request.user
        if viewer.role not in VIEWER_ROLES:
            return Response({"detail": "You do not have permission to view user profiles."}, status=403)

        qs = CustomUser.objects.select_related("school")
        if viewer.role != "SUPER_ADMIN":
            qs = qs.filter(school_id=viewer.school_id) if viewer.school_id else qs.none()
        user = get_object_or_404(qs, pk=pk)

        data = {
            "id": user.id,
            "username": user.username,
            "full_name": user.get_full_name() or user.username,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "email": user.email,
            "phone_number": user.phone_number,
            "role": user.role,
            "is_active": user.is_active,
            "date_joined": user.date_joined,
            "profile_picture": media_url(request, user.profile_picture),
            "school_name": user.school.name if user.school else None,
            "staff": None,
            "classes": [],
            "subjects": [],
            "students": [],
            "children": [],
        }

        teacher = getattr(user, "teacher_profile", None)
        if teacher:
            data["staff"] = {
                "employee_number": teacher.employee_number,
                "qualification": teacher.qualification,
                "gender": teacher.gender,
                "employment_date": teacher.employment_date,
            }
            rows = teacher.assignments.select_related("classroom", "subject")
            classes, subjects, class_ids = {}, {}, set()
            for row in rows:
                classes[row.classroom_id] = {"id": row.classroom_id, "name": str(row.classroom), "is_class_teacher": bool(getattr(row, "is_class_teacher", False))}
                subjects[row.subject_id] = {"id": row.subject_id, "name": row.subject.name}
                class_ids.add(row.classroom_id)
            data["classes"] = list(classes.values())
            data["subjects"] = list(subjects.values())
            from students.models import Student
            data["students"] = [
                {"id": s.id, "name": f"{s.first_name} {s.last_name}", "admission_number": s.admission_number,
                 "classroom": str(s.classroom) if s.classroom else "", "photo": student_photo_url(request, s)}
                for s in Student.objects.filter(classroom_id__in=class_ids, school_id=user.school_id).select_related("classroom", "user")[:100]
            ]

        for attr in ("accountant_profile", "academic_coordinator_profile"):
            profile = getattr(user, attr, None)
            if profile:
                data["staff"] = {"employee_number": getattr(profile, "employee_number", ""), "employment_date": getattr(profile, "employment_date", None)}

        parent = getattr(user, "parent_profile", None)
        if parent:
            data["parent"] = {"occupation": parent.occupation, "address": parent.address}
            data["children"] = [
                {"id": s.id, "name": f"{s.first_name} {s.last_name}", "admission_number": s.admission_number,
                 "classroom": str(s.classroom) if s.classroom else "", "photo": student_photo_url(request, s)}
                for s in parent.children.select_related("classroom", "user")
            ]

        student = getattr(user, "student_record", None)
        if student:
            data["student"] = {"id": student.id, "admission_number": student.admission_number,
                               "classroom": str(student.classroom) if student.classroom else ""}
        return Response(data)
