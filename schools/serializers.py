from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from . import education, locations
from .models import School

User = get_user_model()


def validate_education_systems(value, current=None):
    """
    A school follows exactly ONE education system (a country curriculum).
    Kenya and South Sudan can never be mixed, and the former 8-4-4 structure cannot be chosen
    by new schools. A school keeps whatever it already has until it deliberately switches.
    """
    if not isinstance(value, (list, tuple)) or not value:
        raise serializers.ValidationError("Choose your education system.")
    cleaned = []
    for item in value:
        if not education.is_valid_system(item):
            raise serializers.ValidationError(f"Unknown education system: {item}.")
        if item not in cleaned:
            cleaned.append(item)
    if current is not None and set(cleaned) == set(current):
        return cleaned  # unchanged: never force an existing school to migrate
    family = education.family_for_systems(cleaned)
    if family is None:
        raise serializers.ValidationError("A school must follow one education system; Kenya and South Sudan cannot be combined.")
    if education.FAMILIES[family]["legacy"]:
        raise serializers.ValidationError("The former 8-4-4 structure is no longer available for new selections.")
    return cleaned


class SchoolRegistrationSerializer(serializers.Serializer):
    school_name = serializers.CharField(max_length=180)
    school_email = serializers.EmailField()
    school_phone = serializers.CharField(max_length=40)
    category = serializers.ChoiceField(choices=School.Category.choices, required=False, default="")

    # Location (all required). The region must be a real administrative region of the country;
    # the country is checked against it so e.g. "Kirinyaga" can only be a school in Kenya.
    country = serializers.CharField(max_length=60, required=False, default="Kenya")
    region = serializers.CharField(max_length=100, required=False, default="")
    town = serializers.CharField(max_length=100, required=False, default="")
    address = serializers.CharField(required=False, default="", allow_blank=True)

    admin_first_name = serializers.CharField(max_length=150)
    admin_last_name = serializers.CharField(max_length=150)
    admin_email = serializers.EmailField()
    admin_username = serializers.RegexField(r"^[\w.@+-]+$", max_length=150)
    admin_password = serializers.CharField(write_only=True, min_length=8, trim_whitespace=False)

    # ONE education system, chosen by family key (KENYA_CBE, SOUTH_SUDAN).
    education_system = serializers.ChoiceField(choices=[(k, f["label"]) for k, f in education.FAMILIES.items() if not f["legacy"]], required=False, default="KENYA_CBE")

    def validate(self, attrs):
        country = attrs["country"].strip()
        if country not in locations.COUNTRIES:
            raise serializers.ValidationError({"country": f"Pseudosphere does not support {country} yet. Supported: {', '.join(locations.COUNTRIES)}."})
        region_input = attrs.get("region", "")
        if region_input.strip():
            region = locations.canonical_region(country, region_input)
            if region is None:
                detected = locations.detect_country(region_input)
                if detected:
                    raise serializers.ValidationError({"region": f"{region_input.strip()} is in {detected}, not {country}. Please confirm the country."})
                label = locations.COUNTRIES[country]["region_label"].lower()
                raise serializers.ValidationError({"region": f"Choose a valid {label} in {country}."})
        else:
            region = ""
        family = attrs["education_system"]
        if locations.COUNTRIES[country]["family"] != family:
            raise serializers.ValidationError({"education_system": f"A school in {country} must follow the {education.FAMILIES[locations.COUNTRIES[country]['family']]['label']} system."})
        attrs["country"] = country
        attrs["region"] = region
        attrs["education_systems"] = list(education.FAMILIES[family]["systems"])
        return attrs

    def validate_admin_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value

    def validate_admin_username(self, value):
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("This username is already taken.")
        return value

    def validate_admin_password(self, value):
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))
        return value


class SchoolSerializer(serializers.ModelSerializer):
    reviewed_by_name = serializers.SerializerMethodField()
    subscription = serializers.SerializerMethodField()
    education_system = serializers.SerializerMethodField()

    class Meta:
        model = School
        fields = [
            "id", "name", "slug", "registration_number", "email", "phone", "address",
            "country", "region", "town", "category", "logo", "photo",
            "education_systems", "education_system", "status", "rejection_reason",
            "approved_at", "reviewed_by_name", "reviewed_at", "created_at", "subscription",
        ]
        # The registration number and every status field belong to the platform, never to the school.
        read_only_fields = fields

    def get_reviewed_by_name(self, obj):
        user = obj.reviewed_by
        return (user.get_full_name() or user.username) if user else None

    def get_education_system(self, obj):
        return education.family_for_systems(obj.education_systems)

    def get_subscription(self, obj):
        from .subscription import access_state
        state = access_state(obj)
        return {k: state[k] for k in ("code", "message", "expires_on", "days_left", "read_only", "blocked")}


class SchoolSettingsSerializer(serializers.ModelSerializer):
    """What a School Admin may change. The registration number is NOT here: only the platform assigns it."""
    # Explicit list field so it works for both JSON and multipart (logo upload) requests.
    education_systems = serializers.ListField(child=serializers.CharField(), required=False)

    class Meta:
        model = School
        fields = ["name", "email", "phone", "address", "town", "logo", "photo", "education_systems"]

    def validate_education_systems(self, value):
        current = self.instance.education_systems if self.instance else None
        cleaned = validate_education_systems(value, current)
        if self.instance and self.instance.country and set(cleaned) != set(current or []):
            family = education.family_for_systems(cleaned)
            expected = locations.COUNTRIES.get(self.instance.country, {}).get("family")
            if expected and family != expected:
                raise serializers.ValidationError(f"A school in {self.instance.country} must follow its national education system.")
        return cleaned

    def _check_image(self, value, label):
        if value and value.size > 5 * 1024 * 1024:
            raise serializers.ValidationError(f"{label} must be 5 MB or smaller.")
        return value

    def validate_logo(self, value):
        return self._check_image(value, "School logos")

    def validate_photo(self, value):
        return self._check_image(value, "School photographs")
