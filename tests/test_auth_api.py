"""Registration, login, tokens and role-based access."""

from __future__ import annotations

from libraryhub import services
from tests.helpers import PASSWORD, Api


def _register(api, email="New.Reader@Test.example", **extra):
    body = {"email": email, "full_name": "New Reader", "password": PASSWORD} | extra
    return api.client.post("/auth/register", json=body)


def test_register_creates_lowercased_member(api):
    r = _register(api)
    assert r.status_code == 201
    assert r.json()["email"] == "new.reader@test.example" and r.json()["role"] == "member"
    assert "password_hash" not in r.json()


def test_register_duplicate_email_is_case_insensitive(api):
    _register(api)
    r = _register(api, email="NEW.READER@test.example")
    assert r.status_code == 409 and "already exists" in r.json()["detail"]


def test_register_cannot_choose_a_role(api):
    r = _register(api, role="admin")
    assert r.status_code == 422
    assert {"field": "body.role", "message": "Extra inputs are not permitted"} in r.json()["errors"]


def test_validation_errors_use_the_documented_format(api):
    r = api.client.post("/auth/register", json={"email": "not-an-email", "full_name": "", "password": "short"})
    body = r.json()
    assert r.status_code == 422 and body["detail"] == "invalid request"
    assert {e["field"] for e in body["errors"]} == {"body.email", "body.full_name", "body.password"}
    assert all(set(e) == {"field", "message"} for e in body["errors"])


def test_login_returns_bearer_token(api):
    _register(api)
    r = api.client.post("/auth/login", data={"username": "new.reader@test.example", "password": PASSWORD})
    assert r.status_code == 200
    assert r.json()["token_type"] == "bearer"
    assert r.json()["expires_in"] == api.app.state.settings.token_minutes * 60
    me = api.client.get("/users/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.json()["email"] == "new.reader@test.example"


def test_login_email_is_case_insensitive(api):
    _register(api)
    r = api.client.post("/auth/login", data={"username": "NEW.reader@TEST.example", "password": PASSWORD})
    assert r.status_code == 200


def test_unknown_email_and_wrong_password_get_identical_401(api):
    _register(api)
    wrong = api.client.post("/auth/login", data={"username": "new.reader@test.example", "password": "nope-nope"})
    unknown = api.client.post("/auth/login", data={"username": "ghost@test.example", "password": "nope-nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "incorrect email or password"}


def test_unknown_email_still_runs_a_password_verification(api, monkeypatch):
    calls = []
    real = services.verify_password
    monkeypatch.setattr(services, "verify_password", lambda pw, stored: calls.append(stored) or real(pw, stored))
    api.client.post("/auth/login", data={"username": "ghost@test.example", "password": "whatever1"})
    assert calls == [api.app.state.dummy_hash]


def test_missing_garbage_and_expired_tokens_get_401():
    api = Api(token_minutes=60)
    member = api.user("member@test.example")
    assert api.client.get("/users/me").json() == {"detail": "not authenticated"}
    r = api.client.get("/users/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    assert api.client.get("/users/me", headers=member).status_code == 200
    api.clock.advance(minutes=60)
    r = api.client.get("/users/me", headers=member)
    assert r.status_code == 401 and r.json()["detail"] == "invalid or expired token"
    api.app.state.engine.dispose()


def test_member_cannot_list_users(api, member):
    assert api.client.get("/users", headers=member).status_code == 403


def test_staff_can_search_and_page_users(api, staff, member, member2):
    r = api.client.get("/users", params={"q": "member", "limit": 1}, headers=staff)
    assert r.status_code == 200
    assert r.json()["total"] == 2 and len(r.json()["items"]) == 1 and r.json()["limit"] == 1
    r = api.client.get("/users", params={"role": "librarian"}, headers=staff)
    assert [u["email"] for u in r.json()["items"]] == ["librarian@test.example"]


def test_librarian_cannot_change_roles(api, staff, member):
    r = api.client.patch(f"/users/{api.user_id(member)}", json={"role": "admin"}, headers=staff)
    assert r.status_code == 403


def test_admin_role_change_takes_effect_immediately(api, admin, member):
    assert api.client.get("/users", headers=member).status_code == 403
    r = api.client.patch(f"/users/{api.user_id(member)}", json={"role": "librarian"}, headers=admin)
    assert r.status_code == 200 and r.json()["role"] == "librarian"
    assert api.client.get("/users", headers=member).status_code == 200  # same token, new role


def test_admin_cannot_change_own_account(api, admin):
    r = api.client.patch(f"/users/{api.user_id(admin)}", json={"is_active": False}, headers=admin)
    assert r.status_code == 409


def test_deactivated_user_is_locked_out(api, admin, member):
    api.client.patch(f"/users/{api.user_id(member)}", json={"is_active": False}, headers=admin)
    assert api.client.get("/users/me", headers=member).status_code == 401
    r = api.client.post("/auth/login", data={"username": "member@test.example", "password": PASSWORD})
    assert r.status_code == 401 and r.json()["detail"] == "incorrect email or password"


def test_user_update_needs_a_field_and_a_known_user(api, admin):
    assert api.client.patch("/users/999", json={}, headers=admin).status_code == 422
    assert api.client.patch("/users/999", json={"role": "member"}, headers=admin).status_code == 404
