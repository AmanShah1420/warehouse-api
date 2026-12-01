from datetime import datetime, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from tests.conftest import LOAD
from warehouse import services
from warehouse.models import Location, Movement, Pallet, PalletStatus, Role, User

pytestmark = pytest.mark.django_db


# ---------- permission matrix ----------
@pytest.mark.parametrize("method,url,allowed", [
    ("get", "/api/locations/", {"admin", "auditor", "technician"}),
    ("get", "/api/pallets/", {"admin", "auditor", "technician"}),
    ("get", "/api/shuttle/", {"admin", "auditor", "technician"}),
    ("get", "/api/dashboard/summary/", {"admin", "auditor"}),
    ("get", "/api/dashboard/history/", {"admin", "auditor"}),
    ("get", "/api/movements/", {"admin", "auditor"}),
    ("get", "/api/users/", {"admin"}),
    ("post", "/api/pallets/load/", {"admin", "technician"}),
    ("post", "/api/locations/B2/unload/", {"admin", "technician"}),
])
def test_role_matrix(client_for, method, url, allowed):
    for role in ("admin", "auditor", "technician"):
        resp = getattr(client_for(role), method)(url, LOAD if method == "post" else None, format="json")
        if role in allowed:
            assert resp.status_code != 403, (role, url, resp.content)
        else:
            assert resp.status_code == 403, (role, url, resp.status_code)


def test_unauthenticated_rejected(users):
    c = APIClient()
    for url in ("/api/locations/", "/api/shuttle/", "/api/dashboard/summary/", "/api/users/"):
        assert c.get(url).status_code == 401
    assert c.get("/health/").status_code == 200


# ---------- auth ----------
def test_login_bad_credentials_and_inactive(users):
    c = APIClient()
    assert c.post("/api/auth/login/", {"username": "admin", "password": "nope"}, format="json").status_code == 401
    users["auditor"].is_active = False
    users["auditor"].save()
    assert c.post("/api/auth/login/", {"username": "auditor", "password": "Str0ng-pass-123"}, format="json").status_code == 401


def test_successful_login_updates_last_login_but_failed_login_does_not(users):
    client = APIClient()
    user = users["technician"]
    assert user.last_login is None
    response = client.post("/api/auth/login/", {"username": user.username, "password": "Str0ng-pass-123"}, format="json")
    user.refresh_from_db()
    assert response.status_code == 200 and user.last_login is not None
    assert response.data["user"]["last_login"] is not None
    last_login = user.last_login
    assert client.post("/api/auth/login/", {"username": user.username, "password": "wrong"}, format="json").status_code == 401
    user.refresh_from_db()
    assert user.last_login == last_login


def test_login_rejects_non_object_json(users):
    assert APIClient().post("/api/auth/login/", [], format="json").status_code == 400


def test_logout_revokes_token(client_for):
    c = client_for("technician")
    assert c.get("/api/auth/me/").status_code == 200
    assert c.post("/api/auth/logout/").status_code == 204
    assert c.get("/api/auth/me/").status_code == 401


def test_sessions_are_independent_and_tokens_hashed(users):
    def login():
        c = APIClient()
        t = c.post("/api/auth/login/", {"username": "technician", "password": "Str0ng-pass-123"}, format="json").data["token"]
        c.credentials(HTTP_AUTHORIZATION=f"Token {t}")
        return c, t
    (a, ta), (b, _) = login(), login()
    assert a.post("/api/auth/logout/").status_code == 204
    assert a.get("/api/auth/me/").status_code == 401
    assert b.get("/api/auth/me/").status_code == 200      # other session unaffected
    from warehouse.models import AuthToken
    assert not AuthToken.objects.filter(key_hash=ta).exists()  # raw token never stored


def test_expired_token_rejected(client_for):
    from warehouse.models import AuthToken
    c = client_for("auditor")
    AuthToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert c.get("/api/auth/me/").status_code == 401


# ---------- map ----------
def test_map_has_25_cells_with_states(client_for):
    t = client_for("technician")
    t.post("/api/pallets/load/", LOAD, format="json")
    data = t.get("/api/locations/").data
    cells = {c["code"]: c for c in data["locations"]}
    assert len(cells) == 25 and cells["A1"]["state"] == "transfer" and cells["A1"]["is_transfer_point"]
    assert cells["B2"]["state"] == "occupied" and cells["B2"]["pallet"]["pallet_number"] == "P-1"
    assert cells["C3"]["state"] == "free"
    assert (data["occupied"], data["free"]) == (1, 23)


# ---------- load ----------
def test_load_success_creates_movement(client_for):
    r = client_for("technician").post("/api/pallets/load/", LOAD, format="json")
    assert r.status_code == 201 and r.data["location"] == "B2"
    assert Movement.objects.filter(type="load", location_code="B2").count() == 1


def test_load_normalises_input(client_for):
    r = client_for("admin").post("/api/pallets/load/", {**LOAD, "pallet_number": " p-9 ", "location": "b3", "product_name": "  Steel   bolts "}, format="json")
    assert r.status_code == 201
    assert (r.data["pallet_number"], r.data["location"], r.data["product_name"]) == ("P-9", "B3", "Steel bolts")


@pytest.mark.parametrize("patch,field", [
    ({"quantity": 0}, "quantity"), ({"quantity": -5}, "quantity"), ({"quantity": "abc"}, "quantity"),
    ({"quantity": 1000000}, "quantity"), ({"pallet_number": ""}, "pallet_number"),
    ({"pallet_number": "bad pallet!"}, "pallet_number"), ({"barcode": "x"}, "barcode"),
    ({"product_name": "  "}, "product_name"), ({"location": "Z9"}, "location"), ({"location": "A6"}, "location"),
])
def test_load_validation(client_for, patch, field):
    r = client_for("technician").post("/api/pallets/load/", {**LOAD, **patch}, format="json")
    assert r.status_code == 400 and field in r.data["fields"], r.data
    assert Pallet.objects.count() == 0


def test_load_into_transfer_point_rejected(client_for):
    r = client_for("technician").post("/api/pallets/load/", {**LOAD, "location": "A1"}, format="json")
    assert r.status_code == 400 and "location" in r.data["fields"]


def test_load_occupied_location_conflict(client_for):
    t = client_for("technician")
    t.post("/api/pallets/load/", LOAD, format="json")
    r = t.post("/api/pallets/load/", {**LOAD, "pallet_number": "P-2", "barcode": "BC-0002"}, format="json")
    assert r.status_code == 409 and "location" in r.data["fields"]
    assert Pallet.objects.count() == 1


def test_duplicate_pallet_number_and_barcode_in_stock(client_for):
    t = client_for("technician")
    t.post("/api/pallets/load/", LOAD, format="json")
    r = t.post("/api/pallets/load/", {**LOAD, "location": "C1"}, format="json")
    assert r.status_code == 409 and {"pallet_number", "barcode"} <= set(r.data["fields"])
    r = t.post("/api/pallets/load/", {**LOAD, "location": "C1", "pallet_number": "p-1", "barcode": "bc-9"}, format="json")
    assert r.status_code == 409 and "pallet_number" in r.data["fields"]  # case-insensitive


def test_pallet_number_reusable_after_unload(client_for):
    t = client_for("technician")
    pid = t.post("/api/pallets/load/", LOAD, format="json").data["id"]
    assert t.post("/api/locations/B2/unload/", {"pallet_id": pid}, format="json").status_code == 200
    assert t.post("/api/pallets/load/", LOAD, format="json").status_code == 201


# ---------- unload ----------
def test_unload_frees_location_and_keeps_audit(client_for):
    t = client_for("technician")
    pid = t.post("/api/pallets/load/", LOAD, format="json").data["id"]
    r = t.post("/api/locations/B2/unload/", {"pallet_id": pid}, format="json")
    assert r.status_code == 200 and r.data["status"] == "unloaded"
    cells = {c["code"]: c for c in t.get("/api/locations/").data["locations"]}
    assert cells["B2"]["state"] == "free"
    assert Movement.objects.filter(type="unload").count() == 1
    assert Pallet.objects.get(pk=pid).unloaded_by.username == "technician"


def test_unload_empty_and_transfer_and_stale(client_for):
    t = client_for("technician")
    assert t.post("/api/locations/B2/unload/", {"pallet_id": 1}, format="json").status_code == 409
    assert t.post("/api/locations/A1/unload/", {"pallet_id": 1}, format="json").status_code == 400
    assert t.post("/api/locations/B2/unload/", {}, format="json").status_code == 400
    pid = t.post("/api/pallets/load/", LOAD, format="json").data["id"]
    r = t.post("/api/locations/B2/unload/", {"pallet_id": pid + 99}, format="json")
    assert r.status_code == 409 and Pallet.objects.get(pk=pid).status == PalletStatus.IN_STOCK
    assert t.post("/api/locations/B2/unload/", {"pallet_id": pid}, format="json").status_code == 200
    assert t.post("/api/locations/B2/unload/", {"pallet_id": pid}, format="json").status_code == 409  # double-submit


def test_auditor_cannot_change_stock(client_for):
    a = client_for("auditor")
    assert a.post("/api/pallets/load/", LOAD, format="json").status_code == 403
    assert Pallet.objects.count() == 0


# ---------- DB invariants (defence in depth) ----------
def test_db_rejects_two_in_stock_pallets_in_one_location(users):
    from django.db import IntegrityError, transaction
    loc = Location.objects.get(code="C3")
    now = timezone.now()
    mk = lambda n: Pallet(pallet_number=n, barcode="B" + n, product_name="x", quantity=1, location=loc,
                          last_location_code="C3", loaded_at=now)
    mk("1").save()
    with pytest.raises(IntegrityError), transaction.atomic():
        mk("2").save()


# ---------- history ----------
def test_history_end_of_day_semantics(users):
    tz = timezone.get_current_timezone()
    now = timezone.now()
    today = timezone.localtime(now, tz).date()
    yday = today - timedelta(days=1)
    at = lambda d, h, m=0: datetime(d.year, d.month, d.day, h, m, tzinfo=tz)
    L = lambda c: Location.objects.get(code=c)

    def mk(n, code, loaded, unloaded=None):
        return Pallet.objects.create(
            pallet_number=n, barcode="B" + n, product_name="x", quantity=1, last_location_code=code,
            location=None if unloaded else L(code), status="unloaded" if unloaded else "in_stock",
            loaded_at=loaded, unloaded_at=unloaded)
    mk("A", "B1", at(yday, 10))                        # loaded yesterday, still there
    mk("B", "B2", at(yday, 11), at(today, 0, 1))        # unloaded just after yesterday's EOD
    mk("C", "B3", at(yday, 9), at(yday, 12))            # in and out same day => never counted at EOD
    # one more, loaded two days ago
    mk("D", "B4", at(today - timedelta(days=2), 9))
    h = {p["date"]: p for p in services.occupancy_history(3, now=now)}
    assert h[(today - timedelta(days=2)).isoformat()]["occupied"] == 1      # D
    assert h[yday.isoformat()]["occupied"] == 3                             # A, B, D
    assert h[today.isoformat()]["occupied"] == 2 and h[today.isoformat()]["is_today"]  # A, D (B left)
    assert all(p["occupied"] + p["free"] == 24 for p in h.values())


def test_history_endpoint_returns_7_days_and_validates(client_for):
    c = client_for("auditor")
    assert len(c.get("/api/dashboard/history/").data["days"]) == 7
    assert c.get("/api/dashboard/history/?days=0").status_code == 400
    assert c.get("/api/dashboard/history/?days=x").status_code == 400


def test_history_today_matches_live_count(client_for):
    t, a = client_for("technician"), client_for("auditor")
    t.post("/api/pallets/load/", LOAD, format="json")
    today_point = a.get("/api/dashboard/history/").data["days"][-1]
    assert today_point["occupied"] == a.get("/api/dashboard/summary/").data["occupied"] == 1


# ---------- user admin ----------
def test_admin_creates_user_who_can_login_then_deactivates(client_for, users):
    adm = client_for("admin")
    r = adm.post("/api/users/", {"username": "newtech", "password": "Another-Str0ng-1", "role": "technician"}, format="json")
    assert r.status_code == 201
    c = APIClient()
    tok = c.post("/api/auth/login/", {"username": "newtech", "password": "Another-Str0ng-1"}, format="json").data["token"]
    c.credentials(HTTP_AUTHORIZATION=f"Token {tok}")
    assert c.get("/api/locations/").status_code == 200
    assert adm.patch(f"/api/users/{r.data['id']}/", {"is_active": False}, format="json").status_code == 200
    assert c.get("/api/locations/").status_code == 401      # existing token revoked immediately
    assert APIClient().post("/api/auth/login/", {"username": "newtech", "password": "Another-Str0ng-1"}, format="json").status_code == 401


def test_admin_cannot_create_admin_or_weak_password_or_duplicate(client_for):
    adm = client_for("admin")
    assert adm.post("/api/users/", {"username": "x1x", "password": "Another-Str0ng-1", "role": "admin"}, format="json").status_code == 400
    assert adm.post("/api/users/", {"username": "x2x", "password": "123", "role": "auditor"}, format="json").status_code == 400
    assert adm.post("/api/users/", {"username": "AUDITOR", "password": "Another-Str0ng-1", "role": "auditor"}, format="json").status_code == 400


def test_admin_accounts_protected_and_role_change(client_for, users):
    adm = client_for("admin")
    assert adm.patch(f"/api/users/{users['admin'].id}/", {"is_active": False}, format="json").status_code == 409
    assert adm.patch(f"/api/users/{users['admin'].id}/", {"role": "auditor"}, format="json").status_code == 409
    assert User.objects.get(pk=users["admin"].pk).is_active
    r = adm.patch(f"/api/users/{users['auditor'].id}/", {"role": "technician"}, format="json")
    assert r.status_code == 200 and r.data["role"] == "technician"


def test_password_reset_revokes_tokens_and_non_admins_forbidden(client_for, users):
    adm, tech = client_for("admin"), client_for("technician")
    assert tech.post(f"/api/users/{users['auditor'].id}/reset-password/", {"password": "Another-Str0ng-1"}, format="json").status_code == 403
    aud = client_for("auditor")
    assert adm.post(f"/api/users/{users['auditor'].id}/reset-password/", {"password": "Another-Str0ng-1"}, format="json").status_code == 204
    assert aud.get("/api/auth/me/").status_code == 401
    assert APIClient().post("/api/auth/login/", {"username": "auditor", "password": "Another-Str0ng-1"}, format="json").status_code == 200


def test_shuttle_endpoint(client_for):
    r = client_for("auditor").get("/api/shuttle/")
    assert r.status_code == 200 and (r.data["identifier"], r.data["battery_percent"]) == ("S-1", 50)
