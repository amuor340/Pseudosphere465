from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import CustomUser, ParentProfile
from classes.models import ClassRoom
from fees.models import FeePayment, FeeStructure, StudentFee
from schools.models import School
from students.models import Student


class ReportTenantIsolationTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="School A", email="a@example.test")
        self.school_b = School.objects.create(name="School B", email="b@example.test")
        self.coordinator_a = CustomUser.objects.create_user(
            username="coordinator-a", password="test-password",
            role=CustomUser.Role.ACADEMIC_COORDINATOR, school=self.school_a,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.coordinator_a)

        self.student_a = self._add_student(self.school_a, "A-001", "Amina", "Female", "parent-a")
        self.student_b = self._add_student(self.school_b, "B-001", "Brian", "Male", "parent-b")

    def _add_student(self, school, admission_number, first_name, gender, username):
        parent_user = CustomUser.objects.create_user(
            username=username, password="test-password", role=CustomUser.Role.PARENT,
            school=school,
        )
        parent = ParentProfile.objects.create(user=parent_user, school=school)
        classroom = ClassRoom.objects.create(
            school=school, grade="Grade 1", stream="A", capacity=20
        )
        return Student.objects.create(
            school=school, classroom=classroom, parent=parent,
            admission_number=admission_number, first_name=first_name,
            last_name="Learner", gender=gender, date_of_birth="2015-01-01",
        )

    def test_student_summary_contains_only_the_coordinators_school(self):
        response = self.client.get("/api/reports/students/summary/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {
            "total_students": 1,
            "male_students": 0,
            "female_students": 1,
        })

    def test_student_list_report_does_not_return_other_school_class_counts(self):
        response = self.client.get("/api/reports/students/by-class/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, [{"classroom": "Grade 1 A", "total_students": 1}])

    def test_unassigned_coordinator_gets_empty_school_summary(self):
        unassigned = CustomUser.objects.create_user(
            username="unassigned-coordinator", password="test-password",
            role=CustomUser.Role.ACADEMIC_COORDINATOR,
        )
        self.client.force_authenticate(unassigned)

        response = self.client.get("/api/reports/school/summary/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {
            "total_students": 0,
            "total_teachers": 0,
            "total_classes": 0,
            "total_subjects": 0,
        })

    def test_fee_summary_contains_only_the_accountants_school(self):
        accountant = CustomUser.objects.create_user(
            username="accountant-a", password="test-password",
            role=CustomUser.Role.ACCOUNTANT, school=self.school_a,
        )
        structure_a = FeeStructure.objects.create(
            classroom=self.student_a.classroom, academic_year=2026,
            term=FeeStructure.Term.TERM_1, tuition_fee="100.00",
        )
        structure_b = FeeStructure.objects.create(
            classroom=self.student_b.classroom, academic_year=2026,
            term=FeeStructure.Term.TERM_1, tuition_fee="900.00",
        )
        fee_a = StudentFee.objects.create(
            student=self.student_a, fee_structure=structure_a,
            total_fee="100.00", amount_paid="25.00", balance="75.00",
        )
        fee_b = StudentFee.objects.create(
            student=self.student_b, fee_structure=structure_b,
            total_fee="900.00", amount_paid="0.00", balance="900.00",
        )
        FeePayment.objects.create(
            student_fee=fee_a, amount="25.00", payment_method=FeePayment.PaymentMethod.CASH,
        )
        FeePayment.objects.create(
            student_fee=fee_b, amount="300.00", payment_method=FeePayment.PaymentMethod.CASH,
        )
        self.client.force_authenticate(accountant)

        response = self.client.get("/api/reports/fees/summary/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {
            "total_fee": "100.00",
            "amount_paid": "25.00",
            "balance": "75.00",
        })

        params = "?date_from=2000-01-01&date_to=2100-01-01"
        financial = self.client.get(f"/api/reports/financial/generate/{params}")
        self.assertEqual(financial.status_code, 200)
        self.assertEqual(financial.data["total_income"], 25.0)
        self.assertEqual(len(financial.data["details"]), 1)
        self.assertEqual(financial.data["details"][0]["admission_number"], "A-001")

        exported = self.client.get(f"/api/reports/financial/export/{params}")
        self.assertEqual(exported.status_code, 200)
        self.assertIn("A-001", exported.content.decode("utf-8"))
        self.assertNotIn("B-001", exported.content.decode("utf-8"))
