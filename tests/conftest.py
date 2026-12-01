import pytest
from rest_framework.test import APIClient

from warehouse.models import Role, Shuttle, User


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    from django.core.cache import cache
    cache.clear()


@pytest.fixture
def users(db):
    mk = lambda name, role: User.objects.create_user(name, password="Str0ng-pass-123", role=role)
    Shuttle.objects.create(identifier="S-1", status="idle", battery_percent=50)
    return {r: mk(r, r) for r in (Role.ADMIN, Role.AUDITOR, Role.TECHNICIAN)}


@pytest.fixture
def client_for(users):
    def make(role):
        c = APIClient()
        r = c.post("/api/auth/login/", {"username": role, "password": "Str0ng-pass-123"}, format="json")
        assert r.status_code == 200, r.content
        c.credentials(HTTP_AUTHORIZATION=f"Token {r.data['token']}")
        return c
    return make


LOAD = {"pallet_number": "P-1", "barcode": "BC-0001", "product_name": "Bolts", "quantity": 10, "location": "B2"}
