"""Real overlapping writes on separate DB connections, plus lock failure recovery."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import OperationalError, close_old_connections
from rest_framework.test import APIClient

from tests.conftest import LOAD
from warehouse import services
from warehouse.management.commands.seed_demo import ensure_locations
from warehouse.models import Movement, Pallet, User

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def actor():
    ensure_locations()  # Transactional test teardown flushes data migrations too.
    return User.objects.create_user("operator", password="Test-Only-2468", role="technician")


def simultaneous(actor, requests):
    barrier = Barrier(len(requests))

    def send(request):
        close_old_connections()
        try:
            client = APIClient()
            client.force_authenticate(actor)
            url, body = request
            barrier.wait(timeout=5)
            response = client.post(url, body, format="json")
            return response.status_code, response.data
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=len(requests)) as pool:
        return list(pool.map(send, requests))


@pytest.mark.parametrize("clash", ["location", "barcode"])
def test_simultaneous_load_has_one_winner_and_one_conflict(actor, clash):
    second = {**LOAD, "pallet_number": "P-2", "barcode": "BC-0002"}
    if clash == "barcode":
        second.update(location="C3", barcode=LOAD["barcode"])
    results = simultaneous(actor, [("/api/pallets/load/", body) for body in (LOAD, second)])
    assert sorted(status for status, _ in results) == [201, 409]
    assert Pallet.objects.filter(status="in_stock").count() == 1
    assert Movement.objects.filter(type="load").count() == 1


def test_simultaneous_loads_in_different_cells_both_succeed(actor):
    second = {**LOAD, "location": "C3", "pallet_number": "P-2", "barcode": "BC-0002"}
    results = simultaneous(actor, [("/api/pallets/load/", body) for body in (LOAD, second)])
    assert [status for status, _ in results] == [201, 201]
    assert Pallet.objects.filter(status="in_stock").count() == 2
    assert Movement.objects.filter(type="load").count() == 2


def test_simultaneous_unload_records_one_movement(actor):
    client = APIClient()
    client.force_authenticate(actor)
    pallet = client.post("/api/pallets/load/", LOAD, format="json").data
    request = ("/api/locations/B2/unload/", {"pallet_id": pallet["id"]})
    results = simultaneous(actor, [request, request])
    assert sorted(status for status, _ in results) == [200, 409]
    assert Pallet.objects.filter(status="in_stock").count() == 0
    assert Movement.objects.filter(type="unload").count() == 1


def test_retry_rolls_back_partial_load_before_starting_again(actor, monkeypatch):
    original = Movement.objects.create
    attempts = []

    def flaky_movement(**kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise OperationalError("database is locked")
        return original(**kwargs)

    monkeypatch.setattr(Movement.objects, "create", flaky_movement)
    client = APIClient()
    client.force_authenticate(actor)
    assert client.post("/api/pallets/load/", LOAD, format="json").status_code == 201
    assert len(attempts) == 2
    assert Pallet.objects.count() == Movement.objects.count() == 1


@pytest.mark.parametrize("operation", ["load", "unload"])
def test_exhausted_lock_retries_return_503_without_changing_stock(actor, monkeypatch, operation):
    client = APIClient()
    client.force_authenticate(actor)
    if operation == "unload":
        pallet = client.post("/api/pallets/load/", LOAD, format="json").data
        url, body = "/api/locations/B2/unload/", {"pallet_id": pallet["id"]}
    else:
        url, body = "/api/pallets/load/", LOAD
    before = (Pallet.objects.count(), Movement.objects.count(), Pallet.objects.filter(status="in_stock").count())
    attempts = []

    def locked(**kwargs):
        attempts.append(1)
        raise OperationalError("database is locked")

    monkeypatch.setattr(Movement.objects, "create", locked)
    monkeypatch.setattr(services, "sleep", lambda _: None)
    response = client.post(url, body, format="json")
    assert response.status_code == 503
    assert response.data["code"] == "warehouse_busy"
    assert response["Retry-After"] == "1"
    assert len(attempts) == 4
    assert before == (Pallet.objects.count(), Movement.objects.count(), Pallet.objects.filter(status="in_stock").count())


def test_unrelated_database_errors_are_not_retried(actor, monkeypatch):
    def broken(**kwargs):
        raise OperationalError("no such table: broken")

    monkeypatch.setattr(Movement.objects, "create", broken)
    client = APIClient()
    client.force_authenticate(actor)
    with pytest.raises(OperationalError, match="no such table"):
        client.post("/api/pallets/load/", LOAD, format="json")
    assert Pallet.objects.count() == Movement.objects.count() == 0
