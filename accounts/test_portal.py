"""Portal switching tests (run with: python manage.py test accounts)."""
from rest_framework.test import APITestCase

from schools.models import School
from .models import CustomUser


class PortalSwitchTests(APITestCase):
    def setUp(self):
        self.school = School.objects.create(name="S", email="s@x.test", status="APPROVED", country="Kenya")
        self.teacher = CustomUser.objects.create_user(username="t", password="Strong-pass-2024-x", role="TEACHER", school=self.school)
        self.plain = CustomUser.objects.create_user(username="p", password="Strong-pass-2024-x", role="TEACHER", school=self.school)

    def test_no_children_means_no_switch(self):
        self.client.force_authenticate(self.plain)
        self.assertEqual(self.client.post("/api/accounts/switch-portal/", {"portal": "PARENT"}, format="json").status_code, 403)
