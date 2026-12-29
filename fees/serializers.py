from rest_framework import serializers

from .models import (
    FeeStructure,
    StudentFee,
    FeePayment,
    MpesaCallbackLog,
)
from accounts.media import student_photo_url


# =====================================================
# FEE STRUCTURE
# =====================================================

class FeeStructureSerializer(serializers.ModelSerializer):

    total_fee = serializers.ReadOnlyField()

    class Meta:
        model = FeeStructure
        fields = "__all__"


# =====================================================
# STUDENT FEE
# =====================================================

class StudentFeeSerializer(serializers.ModelSerializer):

    student_name = serializers.SerializerMethodField()
    student_photo = serializers.SerializerMethodField()
    admission_number = serializers.CharField(source="student.admission_number", read_only=True)

    classroom = serializers.SerializerMethodField()

    term = serializers.CharField(
        source="fee_structure.term",
        read_only=True,
    )

    academic_year = serializers.IntegerField(
        source="fee_structure.academic_year",
        read_only=True,
    )

    class Meta:
        model = StudentFee

        fields = [
            "id",
            "student",
            "student_name",
            "student_photo",
            "admission_number",
            "classroom",
            "fee_structure",
            "academic_year",
            "term",
            "total_fee",
            "amount_paid",
            "balance",
        ]

        read_only_fields = [
            "amount_paid",
            "balance",
        ]

    def get_student_name(self, obj):
        return (
            f"{obj.student.first_name} "
            f"{obj.student.last_name}"
        )

    def get_student_photo(self, obj):
        request = self.context.get("request")
        return student_photo_url(request, obj.student) if request else None

    def get_classroom(self, obj):
        return str(obj.fee_structure.classroom)


# =====================================================
# FEE PAYMENT
# =====================================================
class FeePaymentSerializer(serializers.ModelSerializer):

    student_name = serializers.SerializerMethodField()

    # React sends transaction_ref; the model stores external_reference.
    transaction_ref = serializers.CharField(
        source="external_reference",
        required=False,
        allow_blank=True,
    )

    class Meta:
        model = FeePayment
        fields = "__all__"

        read_only_fields = [
            "receipt_number",
            "school",
            "receipt_sequence",
            "receipt_issued_at",
            "payment_status",
            "mpesa_receipt",
            "merchant_request_id",
            "checkout_request_id",
            "transaction_date",
            "result_code",
            "result_description",
            "is_reconciled",
            "created_at",
            "updated_at",
            "received_by",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")

        data["student_photo"] = (
            student_photo_url(request, instance.student_fee.student)
            if request else None
        )
        return data

    def get_student_name(self, obj):
        student = obj.student_fee.student
        return f"{student.first_name} {student.last_name}"

    def validate(self, data):
        student_fee = (
            data.get("student_fee")
            or getattr(self.instance, "student_fee", None)
        )

        amount = data.get(
            "amount",
            getattr(self.instance, "amount", None),
        )

        payment_method = data.get(
            "payment_method",
            getattr(self.instance, "payment_method", None),
        )

        # ---------------------------------------------
        # PAYMENT METHOD VALIDATION
        # ---------------------------------------------

        allowed_methods = {
            FeePayment.PaymentMethod.CASH,
            FeePayment.PaymentMethod.BANK,
            FeePayment.PaymentMethod.MPESA,
        }

        if payment_method not in allowed_methods:
            raise serializers.ValidationError({
                "payment_method": (
                    "Choose Cash, Bank, or M-Pesa."
                )
            })

        if student_fee:
            student = student_fee.student
            classroom = student_fee.fee_structure.classroom

            school = (
                getattr(student, "school", None)
                or getattr(classroom, "school", None)
            )

            country = (
                str(getattr(school, "country", "") or "")
                .strip()
                .lower()
            )

            # M-Pesa is only available to Kenyan schools.
            if payment_method == FeePayment.PaymentMethod.MPESA:
                if country not in ("kenya", "ke"):
                    raise serializers.ValidationError({
                        "payment_method": (
                            "M-Pesa is only available to schools "
                            "registered in Kenya. This school's "
                            "available payment method is Cash."
                        )
                    })

        # ---------------------------------------------
        # AMOUNT VALIDATION
        # ---------------------------------------------

        if amount is not None and amount <= 0:
            raise serializers.ValidationError({
                "amount": "Amount must be greater than zero."
            })

        if student_fee is not None and amount is not None:
            available_balance = student_fee.balance

            # Restore the previous amount when validating
            # an existing successful payment.
            if (
                self.instance is not None
                and self.instance.student_fee_id == student_fee.id
                and self.instance.payment_status
                == FeePayment.PaymentStatus.SUCCESS
            ):
                available_balance += self.instance.amount

            if amount > available_balance:
                raise serializers.ValidationError({
                    "amount": (
                        "Amount exceeds remaining balance "
                        f"({available_balance})."
                    )
                })

        return data


# =====================================================
# M-PESA CALLBACK LOG
# =====================================================

class MpesaCallbackLogSerializer(serializers.ModelSerializer):

    class Meta:
        model = MpesaCallbackLog
        fields = "__all__"


# =====================================================
# STK PUSH SERIALIZER
# =====================================================

class StkPushSerializer(serializers.Serializer):

    student_fee = serializers.PrimaryKeyRelatedField(
        queryset=StudentFee.objects.all()
    )

    phone_number = serializers.CharField(
        max_length=15
    )

    amount = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    def validate_phone_number(self, value):
        """
        Convert Kenyan phone numbers into
        2547XXXXXXXX format.
        """

        value = value.strip()

        if value.startswith("+254"):
            value = value.replace("+", "")

        elif value.startswith("07"):
            value = "254" + value[1:]

        elif value.startswith("7"):
            value = "254" + value

        if not value.startswith("254"):
            raise serializers.ValidationError(
                "Phone number must start with 254."
            )

        if len(value) != 12 or not value.isdigit():
            raise serializers.ValidationError(
                "Invalid phone number."
            )

        return value

    def validate(self, data):

        student_fee = data["student_fee"]
        amount = data["amount"]

        if amount <= 0:
            raise serializers.ValidationError(
                {
                    "amount": (
                        "Amount must be greater than zero."
                    )
                }
            )

        if amount > student_fee.balance:
            raise serializers.ValidationError(
                {
                    "amount": (
                        "Amount exceeds remaining "
                        f"balance ({student_fee.balance})."
                    )
                }
            )

        return data
