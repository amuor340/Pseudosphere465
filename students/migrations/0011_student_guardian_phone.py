from django.db import migrations, models


def backfill(apps, schema_editor):
    Student = apps.get_model("students", "Student")
    for student in Student.objects.select_related("parent__user").exclude(parent__isnull=True).iterator():
        phone = student.parent.user.phone_number
        if phone:
            Student.objects.filter(pk=student.pk).update(guardian_phone=phone)


class Migration(migrations.Migration):

    dependencies = [("students", "0010_alter_student_assessment_number")]

    operations = [
        migrations.AddField(
            model_name="student",
            name="guardian_phone",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
