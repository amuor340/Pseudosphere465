"""Pure-Python checks (no database) for report-card access rules and photo URLs."""
from types import SimpleNamespace as NS
from unittest import TestCase

from accounts.media import media_url, student_photo_url
from results.utils import can_view_student


def user(role, pk=1, school_id=1):
    return NS(role=role, id=pk, school_id=school_id)


def student(school_id=1, parent_user_id=10, user_id=20):
    return NS(school_id=school_id, parent=NS(user_id=parent_user_id), user_id=user_id)


class ReportCardAccessTests(TestCase):
    def test_parent_sees_only_own_child(self):
        self.assertTrue(can_view_student(user("PARENT", 10), student(parent_user_id=10)))
        self.assertFalse(can_view_student(user("PARENT", 11), student(parent_user_id=10)))

    def test_student_sees_only_self(self):
        self.assertTrue(can_view_student(user("STUDENT", 20), student(user_id=20)))
        self.assertFalse(can_view_student(user("STUDENT", 21), student(user_id=20)))

    def test_staff_limited_to_their_school(self):
        for role in ("TEACHER", "ACADEMIC_COORDINATOR", "SCHOOL_ADMIN", "ACCOUNTANT"):
            self.assertTrue(can_view_student(user(role, school_id=1), student(school_id=1)))
            self.assertFalse(can_view_student(user(role, school_id=2), student(school_id=1)))

    def test_staff_without_school_denied(self):
        self.assertFalse(can_view_student(user("TEACHER", school_id=None), student(school_id=1)))


class PhotoUrlTests(TestCase):
    def test_missing_photo_gives_none(self):
        self.assertIsNone(media_url(None, None))
        self.assertIsNone(media_url(None, ""))
        self.assertIsNone(student_photo_url(None, NS(photo=None, user=None)))

    def test_file_object_gives_absolute_url(self):
        request = NS(build_absolute_uri=lambda path: f"http://testserver{path}")
        photo = NS(url="/media/students/a.jpg")
        self.assertEqual(media_url(request, photo), "http://testserver/media/students/a.jpg")

    def test_falls_back_to_user_profile_picture(self):
        student_obj = NS(photo=None, user=NS(profile_picture=NS(url="/media/profile/u.png")))
        self.assertEqual(student_photo_url(None, student_obj), "/media/profile/u.png")
