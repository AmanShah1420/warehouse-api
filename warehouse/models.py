from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q

TRANSFER_POINT = "A1"
COLUMNS = "ABCDE"
ROWS = range(1, 6)


class Role(models.TextChoices):
    ADMIN = "admin", "Admin"
    AUDITOR = "auditor", "Auditor"
    TECHNICIAN = "technician", "Technician"


class User(AbstractUser):
    """Role lives on the user. `is_active=False` means access has been removed."""

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.AUDITOR)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(role__in=Role.values), name="user_role_valid")]


class Location(models.Model):
    code = models.CharField(max_length=2, primary_key=True)  # "A1".."E5"
    column = models.CharField(max_length=1)
    row = models.PositiveSmallIntegerField()
    is_transfer_point = models.BooleanField(default=False)

    class Meta:
        ordering = ["row", "column"]

    def __str__(self) -> str:
        return self.code


class PalletStatus(models.TextChoices):
    IN_STOCK = "in_stock", "In stock"
    UNLOADED = "unloaded", "Unloaded"


class Pallet(models.Model):
    """A pallet record. Unloaded pallets are kept (not deleted) so history and audit stay correct.

    Uniqueness rules apply only among IN_STOCK pallets, because physical pallet numbers/barcodes
    are recycled after a pallet leaves the warehouse.
    """

    pallet_number = models.CharField(max_length=40)
    barcode = models.CharField(max_length=64)
    product_name = models.CharField(max_length=120)
    quantity = models.PositiveIntegerField()
    location = models.ForeignKey(Location, null=True, blank=True, on_delete=models.PROTECT, related_name="pallets")
    status = models.CharField(max_length=10, choices=PalletStatus.choices, default=PalletStatus.IN_STOCK)
    loaded_at = models.DateTimeField()
    loaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    unloaded_at = models.DateTimeField(null=True, blank=True)
    unloaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Location the pallet last occupied; kept after unload for audit/history.
    last_location_code = models.CharField(max_length=2)

    class Meta:
        ordering = ["-loaded_at"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="pallet_quantity_positive"),
            models.CheckConstraint(
                condition=(Q(status="in_stock", location__isnull=False) | Q(status="unloaded", location__isnull=True)),
                name="pallet_status_location_consistent",
            ),
            models.CheckConstraint(condition=~Q(location=TRANSFER_POINT), name="pallet_not_at_transfer_point"),
            models.UniqueConstraint(
                fields=["location"], condition=Q(status="in_stock"), name="uniq_in_stock_pallet_per_location"
            ),
            models.UniqueConstraint(
                fields=["pallet_number"], condition=Q(status="in_stock"), name="uniq_in_stock_pallet_number"
            ),
            models.UniqueConstraint(
                fields=["barcode"], condition=Q(status="in_stock"), name="uniq_in_stock_barcode"
            ),
        ]
        indexes = [models.Index(fields=["loaded_at"]), models.Index(fields=["unloaded_at"])]


class MovementType(models.TextChoices):
    LOAD = "load", "Load"
    UNLOAD = "unload", "Unload"


class Movement(models.Model):
    """Append-only audit log of stock operations."""

    type = models.CharField(max_length=10, choices=MovementType.choices)
    pallet = models.ForeignKey(Pallet, on_delete=models.CASCADE, related_name="movements")
    location_code = models.CharField(max_length=2)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField()

    class Meta:
        ordering = ["-at", "-id"]


class ShuttleStatus(models.TextChoices):
    IDLE = "idle", "Idle"
    MOVING = "moving", "Moving"
    CHARGING = "charging", "Charging"
    FAULT = "fault", "Fault"


class Shuttle(models.Model):
    identifier = models.CharField(max_length=40, unique=True)
    status = models.CharField(max_length=10, choices=ShuttleStatus.choices, default=ShuttleStatus.IDLE)
    battery_percent = models.PositiveSmallIntegerField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(battery_percent__lte=100), name="shuttle_battery_max_100")]


class AuthToken(models.Model):
    """One row per login session. Only a SHA-256 of the token is stored, so a DB leak does not leak live sessions."""

    key_hash = models.CharField(max_length=64, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="auth_tokens")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
