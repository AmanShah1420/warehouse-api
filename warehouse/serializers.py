import re

from django.contrib.auth import password_validation
from rest_framework import serializers

from .models import COLUMNS, ROWS, Location, Movement, Pallet, Role, Shuttle, User

CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]*$")
LOCATION_RE = re.compile(r"^[A-E][1-5]$")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class UserBriefSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username"]


class PalletSerializer(serializers.ModelSerializer):
    location = serializers.CharField(source="location_id", read_only=True)
    loaded_by = serializers.CharField(source="loaded_by.username", read_only=True, default=None)
    unloaded_by = serializers.CharField(source="unloaded_by.username", read_only=True, default=None)

    class Meta:
        model = Pallet
        fields = [
            "id", "pallet_number", "barcode", "product_name", "quantity", "status",
            "location", "last_location_code", "loaded_at", "loaded_by", "unloaded_at", "unloaded_by",
        ]


class LocationSerializer(serializers.ModelSerializer):
    pallet = serializers.SerializerMethodField()
    state = serializers.SerializerMethodField()

    class Meta:
        model = Location
        fields = ["code", "column", "row", "is_transfer_point", "state", "pallet"]

    def get_pallet(self, obj):
        stock = getattr(obj, "stock", None)
        return PalletSerializer(stock[0]).data if stock else None

    def get_state(self, obj):
        if obj.is_transfer_point:
            return "transfer"
        return "occupied" if getattr(obj, "stock", None) else "free"


class LoadSerializer(serializers.Serializer):
    pallet_number = serializers.CharField(max_length=40)
    barcode = serializers.CharField(max_length=64, min_length=3)
    product_name = serializers.CharField(max_length=120)
    quantity = serializers.IntegerField(min_value=1, max_value=100000)
    location = serializers.CharField(max_length=2)

    def validate_pallet_number(self, v):
        v = v.strip().upper()
        if not CODE_RE.match(v):
            raise serializers.ValidationError("Use letters, digits, '.', '_', '-' or '/' only.")
        return v

    def validate_barcode(self, v):
        v = v.strip().upper()
        if len(v) < 3 or not CODE_RE.match(v):
            raise serializers.ValidationError("Use 3+ letters, digits, '.', '_', '-' or '/' only.")
        return v

    def validate_product_name(self, v):
        v = " ".join(v.split())
        if not v or CONTROL_RE.search(v):
            raise serializers.ValidationError("Enter a product name.")
        return v

    def validate_location(self, v):
        v = v.strip().upper()
        if not LOCATION_RE.match(v):
            raise serializers.ValidationError(f"Location must be {COLUMNS[0]}-{COLUMNS[-1]} followed by {ROWS[0]}-{ROWS[-1]}.")
        return v


class UnloadSerializer(serializers.Serializer):
    pallet_id = serializers.IntegerField(min_value=1)


class ShuttleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shuttle
        fields = ["identifier", "status", "battery_percent", "updated_at"]


class MovementSerializer(serializers.ModelSerializer):
    user = serializers.CharField(source="user.username", default=None)
    pallet_number = serializers.CharField(source="pallet.pallet_number")
    product_name = serializers.CharField(source="pallet.product_name")
    quantity = serializers.IntegerField(source="pallet.quantity")

    class Meta:
        model = Movement
        fields = ["id", "type", "location_code", "at", "user", "pallet_number", "product_name", "quantity"]


ASSIGNABLE_ROLES = [Role.AUDITOR, Role.TECHNICIAN]


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username", "role", "is_active", "date_joined", "last_login"]
        read_only_fields = ["date_joined", "last_login"]


class UserCreateSerializer(serializers.Serializer):
    username = serializers.RegexField(r"^[\w.@+-]{3,150}$", max_length=150)
    password = serializers.CharField(write_only=True, max_length=128, trim_whitespace=False)
    role = serializers.ChoiceField(choices=ASSIGNABLE_ROLES)

    def validate_username(self, v):
        if User.objects.filter(username__iexact=v).exists():
            raise serializers.ValidationError("This username is taken.")
        return v

    def validate(self, attrs):
        password_validation.validate_password(attrs["password"], User(username=attrs["username"]))
        return attrs

    def create(self, validated):
        return User.objects.create_user(**validated)


class UserUpdateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=ASSIGNABLE_ROLES, required=False)
    is_active = serializers.BooleanField(required=False)


class PasswordSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, max_length=128, trim_whitespace=False)

    def validate_password(self, v):
        password_validation.validate_password(v, self.context.get("target"))
        return v
