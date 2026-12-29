import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("notifiations", "0004_internalmessage"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="EncryptionDevice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("device_id", models.UUIDField()),
                ("public_key", models.TextField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("last_seen", models.DateTimeField(auto_now=True)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="encryption_devices", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["device_id"]},
        ),
        migrations.AddConstraint(
            model_name="encryptiondevice",
            constraint=models.UniqueConstraint(fields=("user", "device_id"), name="unique_user_encryption_device"),
        ),
    ]
