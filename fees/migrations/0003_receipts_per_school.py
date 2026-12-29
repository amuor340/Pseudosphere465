from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def backfill(apps, schema_editor):
    FeePayment = apps.get_model("fees", "FeePayment")
    for payment in FeePayment.objects.select_related("student_fee__student").iterator():
        update = {}
        school_id = payment.student_fee.student.school_id
        if school_id:
            update["school_id"] = school_id
        # Placeholder numbers given to unfinished payments are not receipts.
        if payment.payment_status != "Success" and (payment.receipt_number or "").startswith("PENDING-"):
            update["receipt_number"] = None
        if update:
            FeePayment.objects.filter(pk=payment.pk).update(**update)


class Migration(migrations.Migration):

    dependencies = [
        ("fees", "0002_feepayment_notes"),
        ("schools", "0003_school_education_systems"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="feepayment",
            name="receipt_number",
            field=models.CharField(blank=True, max_length=50, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="feepayment",
            name="school",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="fee_payments", to="schools.school"),
        ),
        migrations.AddField(
            model_name="feepayment",
            name="receipt_sequence",
            field=models.PositiveIntegerField(blank=True, null=True, help_text="Running receipt number inside the school."),
        ),
        migrations.AddField(
            model_name="feepayment",
            name="receipt_issued_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="feepayment",
            constraint=models.UniqueConstraint(fields=("school", "receipt_sequence"), name="unique_receipt_sequence_per_school"),
        ),
        migrations.CreateModel(
            name="ReceiptDelivery",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("recipient_email", models.EmailField(blank=True, max_length=254)),
                ("channel", models.CharField(choices=[("in_app", "In-app notification"), ("email", "Email")], max_length=10)),
                ("result", models.CharField(choices=[("sent", "Sent"), ("failed", "Failed"), ("skipped", "Skipped")], max_length=10)),
                ("detail", models.CharField(blank=True, max_length=255)),
                ("is_resend", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("payment", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="deliveries", to="fees.feepayment")),
                ("recipient", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("sent_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL, help_text="Empty for the automatic delivery after payment.")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
