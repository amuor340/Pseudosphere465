import datetime

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import schools.crypto


def prepare_existing_schools(apps, schema_editor):
    """
    * Duplicate/legacy registration numbers typed in by schools are cleared except the first,
      so the new platform-wide uniqueness rule can be applied without losing any school.
    * Approved schools without a number receive one (PSA-<year>-<seq>).
    * Approved schools get a 60-day grace subscription so nobody is locked out on upgrade;
      the platform admin then sets each school's real subscription period.
    """
    School = apps.get_model("schools", "School")
    Subscription = apps.get_model("schools", "SchoolSubscription")
    today = datetime.date.today()

    seen = set()
    for school in School.objects.order_by("created_at"):
        number = (school.registration_number or "").strip()
        if number and number in seen:
            School.objects.filter(pk=school.pk).update(registration_number="")
        elif number:
            seen.add(number)

    prefix = f"PSA-{today.year}-"
    highest = 0
    for number in School.objects.filter(registration_number__startswith=prefix).values_list("registration_number", flat=True):
        tail = number.rsplit("-", 1)[-1]
        if tail.isdigit():
            highest = max(highest, int(tail))

    for school in School.objects.filter(status="APPROVED").order_by("approved_at", "created_at"):
        if not school.registration_number:
            highest += 1
            School.objects.filter(pk=school.pk).update(registration_number=f"{prefix}{highest:05d}")
        Subscription.objects.create(
            school=school, plan_name="Migration grace period", starts_on=today,
            expires_on=today + datetime.timedelta(days=60), notes="Created automatically when subscriptions were introduced.",
        )


class Migration(migrations.Migration):

    dependencies = [
        ("schools", "0003_school_education_systems"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(model_name="school", name="photo", field=models.ImageField(blank=True, null=True, upload_to="schools/photos/")),
        migrations.AddField(model_name="school", name="country", field=models.CharField(blank=True, db_index=True, max_length=60)),
        migrations.AddField(model_name="school", name="region", field=models.CharField(blank=True, help_text="County / state / administrative region", max_length=100)),
        migrations.AddField(model_name="school", name="town", field=models.CharField(blank=True, help_text="Town, district or local area", max_length=100)),
        migrations.AddField(
            model_name="school", name="category",
            field=models.CharField(blank=True, choices=[("PRE_PRIMARY", "Pre-primary / early childhood"), ("PRIMARY", "Primary"), ("JUNIOR", "Junior school"), ("SECONDARY", "Secondary / senior school"), ("COMPREHENSIVE", "Primary and secondary"), ("OTHER", "Other")], max_length=20),
        ),
        migrations.AddField(
            model_name="school", name="reviewed_by",
            field=models.ForeignKey(blank=True, help_text="Platform administrator who approved or rejected the application.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(model_name="school", name="reviewed_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.CreateModel(
            name="SchoolStatusLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(max_length=40)),
                ("note", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("performed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("school", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="status_logs", to="schools.school")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="SchoolPaymentConfig",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provider", models.CharField(choices=[("MPESA", "M-Pesa (Kenya)"), ("MANUAL", "Manual only (cash / bank / mobile money recorded by the accountant)")], default="MANUAL", max_length=10)),
                ("environment", models.CharField(default="sandbox", max_length=12)),
                ("shortcode", models.CharField(blank=True, max_length=20)),
                ("consumer_key", schools.crypto.EncryptedTextField(blank=True)),
                ("consumer_secret", schools.crypto.EncryptedTextField(blank=True)),
                ("passkey", schools.crypto.EncryptedTextField(blank=True)),
                ("is_active", models.BooleanField(default=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("school", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="payment_config", to="schools.school")),
            ],
        ),
        migrations.CreateModel(
            name="SchoolSubscription",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("plan_name", models.CharField(default="Standard", max_length=60)),
                ("starts_on", models.DateField()),
                ("expires_on", models.DateField()),
                ("status", models.CharField(choices=[("ACTIVE", "Active"), ("CANCELLED", "Cancelled")], default="ACTIVE", max_length=10)),
                ("notes", models.CharField(blank=True, max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("school", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="subscriptions", to="schools.school")),
            ],
            options={"ordering": ["-expires_on", "-id"]},
        ),
        migrations.CreateModel(
            name="SubscriptionPayment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("amount", models.DecimalField(decimal_places=2, max_digits=12)),
                ("currency", models.CharField(default="KES", max_length=3)),
                ("months", models.PositiveSmallIntegerField(default=12)),
                ("method", models.CharField(choices=[("MPESA", "M-Pesa"), ("BANK", "Bank transfer"), ("CASH", "Cash"), ("OTHER", "Other")], max_length=10)),
                ("reference", models.CharField(blank=True, max_length=100)),
                ("status", models.CharField(choices=[("PENDING", "Pending"), ("SUCCESS", "Successful"), ("FAILED", "Failed")], db_index=True, default="PENDING", max_length=10)),
                ("phone_number", models.CharField(blank=True, max_length=20)),
                ("merchant_request_id", models.CharField(blank=True, max_length=100)),
                ("checkout_request_id", models.CharField(blank=True, db_index=True, max_length=100)),
                ("result_description", models.CharField(blank=True, max_length=500)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("paid_at", models.DateTimeField(blank=True, null=True)),
                ("recorded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("school", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="subscription_payments", to="schools.school")),
                ("subscription", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="payment", to="schools.schoolsubscription")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.RunPython(prepare_existing_schools, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="school",
            constraint=models.UniqueConstraint(condition=models.Q(("registration_number", ""), _negated=True), fields=("registration_number",), name="unique_school_registration_number"),
        ),
    ]
