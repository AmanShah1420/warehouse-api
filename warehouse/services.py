"""Stock operations and reporting. All state changes go through here."""
from datetime import datetime, time, timedelta
from functools import wraps
from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from time import sleep

from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import Count, Q
from django.utils import timezone

from .errors import Conflict, WarehouseBusy
from .models import (
    TRANSFER_POINT,
    Location,
    Movement,
    MovementType,
    Pallet,
    PalletStatus,
)
from rest_framework.exceptions import ValidationError

STORAGE_CAPACITY = 24


def retry_sqlite_write(operation):
    """Retry the entire atomic operation after SQLite rolls back a busy/locked write.

    Retrying only the failed statement would reuse a stale read snapshot. Other
    database errors must still surface rather than being disguised as contention.
    """
    @wraps(operation)
    def run(*args, **kwargs):
        for attempt in range(4):
            try:
                return operation(*args, **kwargs)
            except OperationalError as exc:
                cause = exc.__cause__
                code = getattr(cause, "sqlite_errorcode", 0) & 0xFF
                locked = code in (SQLITE_BUSY, SQLITE_LOCKED) or str(exc) in (
                    "database is locked", "database table is locked",
                )
                if connection.vendor != "sqlite" or not locked:
                    raise
                if attempt == 3:
                    raise WarehouseBusy() from exc
                sleep(0.025 * (2 ** attempt))
    return run


@retry_sqlite_write
def load_pallet(*, user, pallet_number, barcode, product_name, quantity, location_code) -> Pallet:
    """Palletise at A1 and shuttle to `location_code`. Atomic; the DB constraints are the last line of defence."""
    errors = {}
    if location_code == TRANSFER_POINT:
        raise ValidationError({"location": ["A1 is the transfer point and cannot store a pallet."]})
    try:
        with transaction.atomic():
            location = Location.objects.select_for_update().filter(code=location_code).first()
            if location is None:
                raise ValidationError({"location": [f"Unknown location {location_code}."]})
            occupant = Pallet.objects.filter(location=location, status=PalletStatus.IN_STOCK).first()
            if occupant:
                errors["location"] = [f"{location_code} is already occupied by pallet {occupant.pallet_number}."]
            for field, value in (("pallet_number", pallet_number), ("barcode", barcode)):
                clash = Pallet.objects.filter(status=PalletStatus.IN_STOCK, **{field: value}).first()
                if clash:
                    label = "Pallet number" if field == "pallet_number" else "Barcode"
                    errors[field] = [f"{label} {value} is already in stock at {clash.location_id}."]
            if errors:
                first = next(iter(errors.values()))[0]
                raise Conflict(first, fields=errors)
            now = timezone.now()
            pallet = Pallet.objects.create(
                pallet_number=pallet_number,
                barcode=barcode,
                product_name=product_name,
                quantity=quantity,
                location=location,
                last_location_code=location.code,
                status=PalletStatus.IN_STOCK,
                loaded_at=now,
                loaded_by=user,
            )
            Movement.objects.create(type=MovementType.LOAD, pallet=pallet, location_code=location.code, user=user, at=now)
            return pallet
    except IntegrityError:
        # Lost a race against another session between our checks and the insert.
        raise Conflict("Another operation changed this location or pallet at the same time. Refresh and try again.")


@retry_sqlite_write
def unload_pallet(*, user, location_code, pallet_id) -> Pallet:
    """Return the pallet at `location_code` to A1; it leaves stock. `pallet_id` guards against stale UIs."""
    if location_code == TRANSFER_POINT:
        raise ValidationError({"detail": "A1 is the transfer point; there is nothing to unload from it."})
    with transaction.atomic():
        location = Location.objects.select_for_update().filter(code=location_code).first()
        if location is None:
            raise ValidationError({"detail": f"Unknown location {location_code}."})
        pallet = Pallet.objects.select_for_update().filter(location=location, status=PalletStatus.IN_STOCK).first()
        if pallet is None:
            raise Conflict(f"{location_code} is already empty. The map may be out of date.")
        if pallet.id != pallet_id:
            raise Conflict(f"The pallet at {location_code} changed since you opened it. Review the current pallet and retry.")
        now = timezone.now()
        pallet.status = PalletStatus.UNLOADED
        pallet.location = None
        pallet.unloaded_at = now
        pallet.unloaded_by = user
        pallet.save(update_fields=["status", "location", "unloaded_at", "unloaded_by"])
        Movement.objects.create(type=MovementType.UNLOAD, pallet=pallet, location_code=location_code, user=user, at=now)
        return pallet


def occupancy_history(days: int = 7, now=None):
    """Occupied/free storage count at the END of each local calendar day (23:59:59.999999, TIME_ZONE).

    Derived from pallet intervals: occupied at T  <=>  loaded_at <= T and (unloaded_at is null or unloaded_at > T).
    Today's point is evaluated at `now` (live, "so far"), never in the future.
    """
    now = now or timezone.now()
    tz = timezone.get_current_timezone()
    today = timezone.localtime(now, tz).date()
    points = []
    for offset in range(days - 1, -1, -1):
        day = today - timedelta(days=offset)
        eod = datetime.combine(day, time.max, tzinfo=tz)
        points.append((day, min(eod, now)))
    aggregates = {
        f"d{i}": Count("id", filter=Q(loaded_at__lte=t) & (Q(unloaded_at__isnull=True) | Q(unloaded_at__gt=t)))
        for i, (_, t) in enumerate(points)
    }
    counts = Pallet.objects.aggregate(**aggregates)
    return [
        {
            "date": day.isoformat(),
            "occupied": counts[f"d{i}"],
            "free": STORAGE_CAPACITY - counts[f"d{i}"],
            "is_today": day == today,
        }
        for i, (day, _) in enumerate(points)
    ]
