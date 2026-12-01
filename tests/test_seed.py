import pytest
from django.core.management import call_command

from warehouse.models import Location, Movement, Pallet, User
from warehouse.services import occupancy_history

pytestmark = pytest.mark.django_db


@pytest.fixture
def env(monkeypatch):
    for r in ("ADMIN", "AUDITOR", "TECHNICIAN"):
        monkeypatch.setenv(f"EVAL_{r}_PASSWORD", f"Secret-{r}-12345")


def test_seed_is_idempotent_and_consistent(env):
    call_command("seed_demo")
    snapshot = (User.objects.count(), Pallet.objects.count(), Movement.objects.count(), Location.objects.count())
    call_command("seed_demo")
    assert snapshot == (User.objects.count(), Pallet.objects.count(), Movement.objects.count(), Location.objects.count())
    assert snapshot[0] == 3 and snapshot[3] == 25
    live = Pallet.objects.filter(status="in_stock").count()
    assert occupancy_history(7)[-1]["occupied"] == live      # chart's last point == current map
    assert User.objects.get(username="demo_admin").check_password("Secret-ADMIN-12345")


def test_seed_updates_password_without_touching_other_users(env, monkeypatch):
    other = User.objects.create_user("someone", password="x-Pass-12345", role="auditor")
    call_command("seed_demo")
    monkeypatch.setenv("EVAL_ADMIN_PASSWORD", "Changed-Admin-9999")
    call_command("seed_demo")
    assert User.objects.get(username="demo_admin").check_password("Changed-Admin-9999")
    assert User.objects.get(pk=other.pk).check_password("x-Pass-12345")


def test_seed_skips_accounts_without_password(monkeypatch):
    for r in ("ADMIN", "AUDITOR", "TECHNICIAN"):
        monkeypatch.delenv(f"EVAL_{r}_PASSWORD", raising=False)
    call_command("seed_demo")
    assert User.objects.count() == 0  # never invents a default password
