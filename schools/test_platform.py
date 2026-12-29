"""System Admin workflow tests (run with: python manage.py test schools)."""
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from notifiations.models import Notification
from .models import School, SchoolSubscription

User = get_user_model()

REGISTRATION = {
    "school_name": "Sunrise Academy", "school_email": "info@sunrise.test", "school_phone": "0700000000",
    "category": "PRIMARY", "country": "Kenya", "region": "Nairobi", "town": "Westlands", "address": "1 Test Road",
    "admin_first_name": "Ada", "admin_last_name": "Admin", "admin_email": "ada@sunrise.test",
    "admin_username": "ada", "admin_password": "A-strong-test-password-2024", "education_system": "KENYA_CBE",
}


class RegistrationAndApprovalTests(APITestCase):
    def setUp(self):
        self.root = User.objects.create_user(username="root", email="root@x.test", password="x-Strong-pass-2024", role="SUPER_ADMIN")

    def register(self, **over):
        return self.client.post("/api/schools/register/", {**REGISTRATION, **over}, format="json")

    def test_registration_ignores_registration_number_and_notifies_platform_admin(self):
        response = self.register(registration_number="HACK-1")
        self.assertEqual(response.status_code, 201, response.data)
        school = School.objects.get(name="Sunrise Academy")
        self.assertEqual(school.registration_number, "")
        self.assertTrue(Notification.objects.filter(recipient=self.root, title="New school registration").exists())

    def test_region_must_belong_to_country(self):
        response = self.register(country="South Sudan", education_system="SOUTH_SUDAN", region="Nairobi")
        self.assertEqual(response.status_code, 400)

    def test_education_system_must_match_country(self):
        self.assertEqual(self.register(education_system="SOUTH_SUDAN").status_code, 400)

    def test_approval_assigns_unique_number_activates_admin_and_starts_trial(self):
        self.register()
        self.register(school_name="Second", school_email="b@x.test", admin_username="bob", admin_email="bob@x.test")
        self.client.force_authenticate(self.root)
        numbers = []
        for school in School.objects.order_by("created_at"):
            response = self.client.post(f"/api/schools/{school.id}/approve/", {}, format="json")
            self.assertEqual(response.status_code, 200, response.data)
            numbers.append(response.data["registration_number"])
        self.assertEqual(len(set(numbers)), 2)
        self.assertTrue(User.objects.get(username="ada").is_active)
        self.assertTrue(SchoolSubscription.objects.filter(school__name="Sunrise Academy").exists())

    def test_reject_requires_reason_and_keeps_admin_inactive(self):
        self.register()
        school = School.objects.get()
        self.client.force_authenticate(self.root)
        self.assertEqual(self.client.post(f"/api/schools/{school.id}/reject/", {}, format="json").status_code, 400)
        self.assertEqual(self.client.post(f"/api/schools/{school.id}/reject/", {"reason": "Incomplete"}, format="json").status_code, 200)
        self.assertFalse(User.objects.get(username="ada").is_active)

    def test_school_admin_cannot_use_platform_endpoints(self):
        self.register()
        school = School.objects.get()
        self.client.force_authenticate(self.root)
        self.client.post(f"/api/schools/{school.id}/approve/", {}, format="json")
        self.client.force_authenticate(User.objects.get(username="ada"))
        self.assertEqual(self.client.post(f"/api/schools/{school.id}/approve/", {}, format="json").status_code, 403)
        self.assertEqual(self.client.get("/api/schools/platform-dashboard/").status_code, 403)
