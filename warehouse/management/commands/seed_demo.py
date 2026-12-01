"""Idempotent demo setup: locations, shuttle, 3 demo accounts from EVAL_* env vars, 7-day sample history.

Safe to run repeatedly. Never deletes non-demo data. Demo pallets are marked by the DEMO- pallet-number prefix.
"""
import os
import random
from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from warehouse.models import (
    Location, Movement, MovementType, Pallet, PalletStatus, Role, Shuttle, User,
)

SEED = 20261129  # fixed => same operation sequence on every fresh database
DEMO_PREFIX = "DEMO-"
PRODUCTS = [
    "Steel bolts M8", "Copper wire 2mm", "LED panel 40W", "Packaging film", "Ceramic tiles",
    "Lithium cells 18650", "Cotton fabric roll", "Hydraulic oil 20L", "PVC pipe 50mm", "Safety gloves",
]
ACCOUNTS = [  # (env prefix, default username, role)
    ("ADMIN", "demo_admin", Role.ADMIN),
    ("AUDITOR", "demo_auditor", Role.AUDITOR),
    ("TECHNICIAN", "demo_technician", Role.TECHNICIAN),
]


def ensure_locations():
    for row in range(1, 6):
        for col in "ABCDE":
            Location.objects.get_or_create(
                code=f"{col}{row}", defaults={"column": col, "row": row, "is_transfer_point": col == "A" and row == 1}
            )


def ensure_accounts(stdout, style):
    users = {}
    for prefix, default_name, role in ACCOUNTS:
        username = os.environ.get(f"EVAL_{prefix}_USERNAME") or default_name
        password = os.environ.get(f"EVAL_{prefix}_PASSWORD")
        if not password:
            stdout.write(style.WARNING(f"EVAL_{prefix}_PASSWORD not set: skipping account '{username}'."))
            continue
        user, created = User.objects.get_or_create(username=username, defaults={"role": role})
        changed = created
        if user.role != role or not user.is_active:
            user.role, user.is_active, changed = role, True, True
        if not user.check_password(password):
            user.set_password(password)
            changed = True
        if changed:
            user.save()
        users[role] = user
        stdout.write(f"{'created' if created else 'ok'}: {username} ({role})")
    return users


def seed_history(actor, rng, now):
    """Replay ~8 days of loads/unloads in order so history and the current map are one consistent story."""
    tz = timezone.get_current_timezone()
    today = timezone.localtime(now, tz).date()
    storage = [c.code for c in Location.objects.filter(is_transfer_point=False).order_by("row", "column")]
    free = set(storage)
    live = {}  # code -> Pallet
    n = 0
    for offset in range(7, -1, -1):  # day -7 builds the starting stock
        day = today - timedelta(days=offset)
        start = datetime.combine(day, time(8, 0), tzinfo=tz)
        end = datetime.combine(day, time(18, 0), tzinfo=tz)
        if day == today:
            start, end = datetime.combine(day, time.min, tzinfo=tz) + timedelta(minutes=1), now - timedelta(minutes=1)
        if end <= start:
            continue
        loads = rng.randint(5, 7) if offset == 7 else rng.randint(2, 4)
        unloads = 0 if offset == 7 else rng.randint(0, 3)
        ops = ["L"] * loads + ["U"] * unloads
        rng.shuffle(ops)
        times = sorted(start + (end - start) * rng.random() for _ in ops)
        for op, at in zip(ops, times):
            if op == "L" and free:
                code = rng.choice(sorted(free))
                free.remove(code)
                n += 1
                p = Pallet.objects.create(
                    pallet_number=f"{DEMO_PREFIX}{n:04d}", barcode=f"890100{n:06d}", product_name=rng.choice(PRODUCTS),
                    quantity=rng.randint(10, 500), location_id=code, last_location_code=code,
                    status=PalletStatus.IN_STOCK, loaded_at=at, loaded_by=actor,
                )
                Movement.objects.create(type=MovementType.LOAD, pallet=p, location_code=code, user=actor, at=at)
                live[code] = p
            elif op == "U" and len(live) > 3:
                code = rng.choice(sorted(live))
                p = live.pop(code)
                free.add(code)
                p.status, p.location, p.unloaded_at, p.unloaded_by = PalletStatus.UNLOADED, None, at, actor
                p.save(update_fields=["status", "location", "unloaded_at", "unloaded_by"])
                Movement.objects.create(type=MovementType.UNLOAD, pallet=p, location_code=code, user=actor, at=at)
    return n


class Command(BaseCommand):
    help = "Create/refresh demo accounts and (once) deterministic sample warehouse history."

    def handle(self, *args, **opts):
        ensure_locations()
        Shuttle.objects.get_or_create(identifier="SHUTTLE-01", defaults={"status": "idle", "battery_percent": 87})
        users = ensure_accounts(self.stdout, self.style)
        if Pallet.objects.filter(pallet_number__startswith=DEMO_PREFIX).exists():
            self.stdout.write("Demo warehouse history already present: left untouched.")
            return
        if Pallet.objects.filter(status=PalletStatus.IN_STOCK).exists():
            self.stdout.write("Warehouse already has non-demo stock: not adding sample history.")
            return
        actor = users.get(Role.TECHNICIAN) or users.get(Role.ADMIN)
        with transaction.atomic():
            count = seed_history(actor, random.Random(SEED), timezone.now())
        self.stdout.write(self.style.SUCCESS(f"Seeded {count} demo pallets with 8 days of history."))
