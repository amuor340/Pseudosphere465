import csv
import io

from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import CustomUser, ParentProfile
from classes.models import ClassRoom
from schools.models import School
from schooltools.models import AuditEvent
from students.models import Student


class SchoolToolsTenantIsolationTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(
            name="School A", email="a@example.test", status=School.Status.APPROVED
        )
        self.school_b = School.objects.create(
            name="School B", email="b@example.test", status=School.Status.APPROVED
        )
        self.admin_a = CustomUser.objects.create_user(
            username="admin-a", password="test-password", role=CustomUser.Role.SCHOOL_ADMIN,
            school=self.school_a,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.admin_a)

    def test_audit_feed_only_returns_events_from_admin_school(self):
        AuditEvent.objects.create(school=self.school_a, actor=self.admin_a, method="POST", path="/api/a/")
        AuditEvent.objects.create(school=self.school_b, method="POST", path="/api/b/")

        response = self.client.get("/api/school-tools/audit-events/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["path"] for row in response.data["results"]], ["/api/a/"])

    def test_student_export_only_contains_admin_school_rows(self):
        classroom_a = ClassRoom.objects.create(
            school=self.school_a, grade="Grade 1", stream="A", capacity=20
        )
        classroom_b = ClassRoom.objects.create(
            school=self.school_b, grade="Grade 1", stream="A", capacity=20
        )
        parent_a = CustomUser.objects.create_user(
            username="parent-a", password="test-password", role=CustomUser.Role.PARENT,
            school=self.school_a,
        )
        parent_b = CustomUser.objects.create_user(
            username="parent-b", password="test-password", role=CustomUser.Role.PARENT,
            school=self.school_b,
        )
        profile_a = ParentProfile.objects.create(user=parent_a, school=self.school_a)
        profile_b = ParentProfile.objects.create(user=parent_b, school=self.school_b)
        legacy_student = Student.objects.create(
            school=self.school_a, classroom=classroom_a, parent=profile_a,
            admission_number="A-001", first_name="Amina", last_name="One",
            gender="Female", date_of_birth="2015-01-01",
        )
        # Simulate a legacy row whose school FK was never backfilled.
        Student.objects.filter(pk=legacy_student.pk).update(school=None)
        Student.objects.create(
            school=self.school_b, classroom=classroom_b, parent=profile_b,
            admission_number="B-001", first_name="Brian", last_name="Two",
            gender="Male", date_of_birth="2015-02-01",
        )

        response = self.client.get("/api/school-tools/exports/students.csv")

        self.assertEqual(response.status_code, 200)
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8"))))
        exported_names = {row[1] for row in rows[1:]}
        self.assertEqual(exported_names, {"Amina"})

    def test_school_admin_without_school_is_denied_sensitive_tools(self):
        unassigned = CustomUser.objects.create_user(
            username="unassigned-admin", password="test-password", role=CustomUser.Role.SCHOOL_ADMIN
        )
        self.client.force_authenticate(unassigned)

        audit_response = self.client.get("/api/school-tools/audit-events/")
        export_response = self.client.get("/api/school-tools/exports/students.csv")

        self.assertEqual(audit_response.status_code, 403)
        self.assertEqual(export_response.status_code, 403)
