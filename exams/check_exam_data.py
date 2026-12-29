
from exams.models import Exam
from accounts.models import (
    CustomUser,
    AcademicCoordinatorProfile,
)


def run_diagnostics():

    print("\n" + "=" * 60)
    print("PSEUDOSPHERE ACADEMY - EXAM DIAGNOSTICS")
    print("=" * 60)

    # --------------------------------------------------
    # 1. ALL EXAMS
    # --------------------------------------------------
    print("\n1. TOTAL EXAMS")

    total_exams = Exam.objects.count()
    print("Total exams:", total_exams)

    print("\n2. EXAM RECORDS")

    for exam in Exam.objects.select_related(
        "classroom",
        "subject",
        "created_by",
    ):
        print({
            "exam_id": exam.id,
            "exam_type": exam.exam_type,
            "term": exam.term,
            "academic_year": exam.academic_year,
            "classroom": str(exam.classroom),
            "classroom_id": exam.classroom_id,
            "classroom_school_id": exam.classroom.school_id,
            "subject": exam.subject.name,
            "subject_id": exam.subject_id,
            "subject_school_id": exam.subject.school_id,
            "created_by_id": exam.created_by_id,
        })

    # --------------------------------------------------
    # 2. COORDINATOR ACCOUNTS
    # --------------------------------------------------
    print("\n3. ACADEMIC COORDINATOR ACCOUNTS")

    coordinators = CustomUser.objects.filter(
        role=CustomUser.Role.ACADEMIC_COORDINATOR
    )

    print("Total coordinators:", coordinators.count())

    for user in coordinators:

        print({
            "user_id": user.id,
            "username": user.username,
            "user_school_id": user.school_id,
        })

    # --------------------------------------------------
    # 3. COORDINATOR PROFILES
    # --------------------------------------------------
    print("\n4. ACADEMIC COORDINATOR PROFILES")

    profiles = AcademicCoordinatorProfile.objects.select_related(
        "user",
        "school",
    )

    for profile in profiles:

        print({
            "profile_id": profile.id,
            "user_id": profile.user_id,
            "username": profile.user.username,
            "profile_school_id": profile.school_id,
            "user_school_id": profile.user.school_id,
        })

    # --------------------------------------------------
    # 4. SCHOOL MATCHING
    # --------------------------------------------------
    print("\n5. EXAM SCHOOL MATCHING")

    for user in coordinators:

        try:
            profile_school_id = (
                user.academic_coordinator_profile.school_id
            )
        except AcademicCoordinatorProfile.DoesNotExist:
            profile_school_id = None

        school_id = profile_school_id or user.school_id

        print("\nCoordinator:", user.username)
        print("User school:", user.school_id)
        print("Profile school:", profile_school_id)
        print("Effective school:", school_id)

        if school_id:

            classroom_matches = Exam.objects.filter(
                classroom__school_id=school_id
            ).count()

            subject_matches = Exam.objects.filter(
                subject__school_id=school_id
            ).count()

            both_match = Exam.objects.filter(
                classroom__school_id=school_id,
                subject__school_id=school_id,
            ).count()

            print("Classroom matches:", classroom_matches)
            print("Subject matches:", subject_matches)
            print("Both match:", both_match)

        else:
            print("WARNING: Coordinator has no assigned school.")

    print("\n" + "=" * 60)
    print("DIAGNOSTICS COMPLETED")
    print("=" * 60)


run_diagnostics()
