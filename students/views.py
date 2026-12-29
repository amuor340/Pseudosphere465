from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import CustomUser, ParentProfile, TeacherProfile
from accounts.permissions import RolePermission
from accounts.serializers import UserSerializer
from students.models import Student, StudentTransfer
from students.serializers import (
    StudentSerializer,
    StudentListSerializer,
    StudentTransferSerializer,
)


class IsAdminOrCoordinatorForStudents(RolePermission):
    allowed_roles = (
        CustomUser.Role.SUPER_ADMIN,
        CustomUser.Role.SCHOOL_ADMIN,
        CustomUser.Role.ACADEMIC_COORDINATOR,
    )


def _school_students_queryset(user):
    queryset = Student.objects.select_related(
        "user", "parent__user", "classroom", "classroom__class_teacher__user"
    )
    if user.role == CustomUser.Role.SUPER_ADMIN:
        return queryset
    if not user.school_id:
        return queryset.none()
    return queryset.filter(school_id=user.school_id)


def _teacher_classroom_ids(user):
    from assignments.models import TeacherAssignment

    try:
        teacher_profile = user.teacher_profile
    except TeacherProfile.DoesNotExist:
        return []

    queryset = TeacherAssignment.objects.filter(
        teacher=teacher_profile,
        is_active=True,
        classroom__school_id=user.school_id,
    )
    return list(queryset.values_list("classroom_id", flat=True))


def _can_view_school_students(user):
    return user.role in (
        CustomUser.Role.SUPER_ADMIN,
        CustomUser.Role.SCHOOL_ADMIN,
        CustomUser.Role.ACADEMIC_COORDINATOR,
        CustomUser.Role.ACCOUNTANT,
    )


class StudentListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        students = _school_students_queryset(user)

        if _can_view_school_students(user):
            pass
        elif user.role == CustomUser.Role.TEACHER:
            students = students.filter(
                classroom_id__in=_teacher_classroom_ids(user)
            )
        elif user.role == CustomUser.Role.PARENT:
            parent = ParentProfile.objects.filter(user=user).first()
            students = students.filter(parent=parent) if parent else students.none()
        elif user.role == CustomUser.Role.STUDENT:
            students = students.filter(user=user)
        else:
            students = students.none()

        classroom_id = request.query_params.get("classroom")
        status_param = request.query_params.get("status")
        gender_param = request.query_params.get("gender")
        search = request.query_params.get("search")

        if classroom_id:
            students = students.filter(classroom_id=classroom_id)
        if status_param:
            students = students.filter(status=status_param)
        if gender_param:
            students = students.filter(gender=gender_param)
        if search:
            students = students.filter(
                Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
                | Q(admission_number__icontains=search)
                | Q(assessment_number__icontains=search)
            )

        serializer = StudentListSerializer(
            students.order_by("admission_number"),
            many=True,
            context={"request": request},
        )
        return Response(serializer.data)


class StudentDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        user = request.user
        student = get_object_or_404(_school_students_queryset(user), pk=pk)

        allowed = _can_view_school_students(user)
        if user.role == CustomUser.Role.TEACHER:
            allowed = student.classroom_id in _teacher_classroom_ids(user)
        elif user.role == CustomUser.Role.PARENT:
            parent = ParentProfile.objects.filter(user=user).first()
            allowed = bool(parent and student.parent_id == parent.pk)
        elif user.role == CustomUser.Role.STUDENT:
            allowed = student.user_id == user.pk

        if not allowed:
            return Response(
                {"error": "You do not have permission to view this student."},
                status=status.HTTP_403_FORBIDDEN,
            )

        return Response(
            StudentSerializer(student, context={"request": request}).data
        )


class StudentCreateView(APIView):
    permission_classes = [IsAdminOrCoordinatorForStudents]

    def post(self, request):
        serializer = StudentSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        student = serializer.save()
        return Response(
            StudentSerializer(student, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class StudentUpdateView(APIView):
    permission_classes = [IsAdminOrCoordinatorForStudents]

    def _update(self, request, pk, partial=False):
        student = get_object_or_404(_school_students_queryset(request.user), pk=pk)
        serializer = StudentSerializer(
            student,
            data=request.data,
            partial=partial,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        student = serializer.save()
        return Response(
            StudentSerializer(student, context={"request": request}).data
        )

    def put(self, request, pk):
        return self._update(request, pk, partial=False)

    def patch(self, request, pk):
        return self._update(request, pk, partial=True)


class StudentDeleteView(APIView):
    permission_classes = [IsAdminOrCoordinatorForStudents]

    def delete(self, request, pk):
        student = get_object_or_404(_school_students_queryset(request.user), pk=pk)
        student.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class StudentTransferView(APIView):
    permission_classes = [IsAdminOrCoordinatorForStudents]

    @transaction.atomic
    def post(self, request):
        serializer = StudentTransferSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)

        # Lock the student row so two simultaneous transfers cannot both
        # proceed from the same old classroom.
        student_id = serializer.validated_data["student"].pk
        student = get_object_or_404(
            Student.objects.select_for_update(),
            pk=student_id,
        )

        if request.user.role != CustomUser.Role.SUPER_ADMIN:
            if not request.user.school_id or student.school_id != request.user.school_id:
                return Response(
                    {"error": "You can only transfer students in your own school."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        if student.classroom_id != serializer.validated_data["from_classroom"].pk:
            return Response(
                {"from_classroom": "The student's classroom has changed. Refresh and try again."},
                status=status.HTTP_409_CONFLICT,
            )

        transfer = serializer.save(
            student=student,
            transferred_by=request.user,
        )

        student.classroom = transfer.to_classroom
        student.save(update_fields=["classroom", "updated_at"])

        return Response(
            StudentTransferSerializer(
                transfer, context={"request": request}
            ).data,
            status=status.HTTP_201_CREATED,
        )


class StudentTransferListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _can_view_school_students(request.user):
            return Response(
                {"error": "You do not have permission to view transfers."},
                status=status.HTTP_403_FORBIDDEN,
            )

        transfers = StudentTransfer.objects.select_related(
            "student", "from_classroom", "to_classroom", "transferred_by"
        )
        if request.user.role != CustomUser.Role.SUPER_ADMIN:
            if not request.user.school_id:
                transfers = transfers.none()
            else:
                transfers = transfers.filter(student__school_id=request.user.school_id)

        data = StudentTransferSerializer(
            transfers, many=True, context={"request": request}
        ).data
        return Response(data)


class StudentTransferDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not _can_view_school_students(request.user):
            return Response(
                {"error": "You do not have permission to view transfers."},
                status=status.HTTP_403_FORBIDDEN,
            )

        transfers = StudentTransfer.objects.select_related(
            "student", "from_classroom", "to_classroom", "transferred_by"
        )
        if request.user.role != CustomUser.Role.SUPER_ADMIN:
            if not request.user.school_id:
                transfers = transfers.none()
            else:
                transfers = transfers.filter(student__school_id=request.user.school_id)

        transfer = get_object_or_404(transfers, pk=pk)
        return Response(
            StudentTransferSerializer(
                transfer, context={"request": request}
            ).data
        )


class ParentChildrenView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role != CustomUser.Role.PARENT:
            return Response(
                {"error": "This endpoint is only for parent accounts."},
                status=status.HTTP_403_FORBIDDEN,
            )

        parent = ParentProfile.objects.filter(
            user=request.user,
            user__school_id=request.user.school_id,
        ).first()
        if not parent or not request.user.school_id:
            return Response(
                {
                    "children_count": 0,
                    "children": [],
                    "message": "Parent profile not found.",
                },
                status=status.HTTP_200_OK,
            )

        children = Student.objects.filter(
            parent=parent,
            school_id=request.user.school_id,
        ).select_related(
            "parent__user", "classroom", "classroom__class_teacher__user"
        ).order_by("first_name", "last_name")

        serializer = StudentListSerializer(
            children, many=True, context={"request": request}
        )
        return Response(
            {
                "parent_id": parent.pk,
                "children_count": children.count(),
                "children": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class MyStudentRecordView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        if user.role != CustomUser.Role.STUDENT:
            return Response(
                {"error": "This endpoint is only for student accounts."},
                status=status.HTTP_403_FORBIDDEN,
            )

        student_qs = Student.objects.select_related(
            "parent__user", "classroom", "classroom__class_teacher__user"
        ).filter(user=user)
        if user.school_id:
            student_qs = student_qs.filter(school_id=user.school_id)
        else:
            student_qs = student_qs.none()

        student = student_qs.first()
        if not student:
            return Response(
                {
                    "linked": False,
                    "message": (
                        "Your login account has not been linked to a student "
                        "record at your school. Please contact the academic coordinator."
                    ),
                },
                status=status.HTTP_200_OK,
            )

        data = StudentSerializer(
            student, context={"request": request}
        ).data
        data["linked"] = True
        return Response(data, status=status.HTTP_200_OK)


class UnlinkedStudentUsersView(APIView):
    permission_classes = [IsAdminOrCoordinatorForStudents]

    def get(self, request):
        users = CustomUser.objects.filter(
            role=CustomUser.Role.STUDENT,
            student_record__isnull=True,
            is_active=True,
        )
        if request.user.role != CustomUser.Role.SUPER_ADMIN:
            if not request.user.school_id:
                users = users.none()
            else:
                users = users.filter(school_id=request.user.school_id)

        users = users.order_by("first_name", "last_name", "username")
        serializer = UserSerializer(
            users, many=True, context={"request": request}
        )
        return Response(serializer.data)
