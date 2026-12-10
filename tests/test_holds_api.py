"""The FIFO hold queue: placement, positions, pickup, expiry, cancellation and new or repaired copies."""

from __future__ import annotations

from datetime import datetime, timedelta


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _holds(api, headers, **params) -> list[dict]:
    return api.client.get("/holds", params=params, headers=headers).json()["items"]


def _lent_out_book(api, staff, borrower) -> tuple[dict, dict]:
    """A book with one copy, currently on loan to `borrower`."""
    book = api.book(staff, copies=1)
    loan = api.borrow(borrower, book["id"]).json()
    return book, loan


def test_hold_refused_while_a_copy_is_available(api, staff, member):
    book = api.book(staff, copies=1)
    r = api.hold(member, book["id"])
    assert r.status_code == 409 and "borrow it instead" in r.json()["detail"]


def test_hold_refused_without_copies_or_with_only_lost_copies(api, staff, member):
    empty = api.book(staff, copies=0)
    assert api.hold(member, empty["id"]).status_code == 409
    lost = api.book(staff, copies=1)
    copy = api.client.get(f"/books/{lost['id']}/copies", headers=staff).json()[0]
    api.client.patch(f"/copies/{copy['id']}", json={"status": "lost"}, headers=staff)
    r = api.hold(member, lost["id"])
    assert r.status_code == 409 and "no copies" in r.json()["detail"]


def test_hold_refused_for_own_loan_duplicates_and_staff(api, staff, member, member2):
    book, _ = _lent_out_book(api, staff, member)
    assert "on loan" in api.hold(member, book["id"]).json()["detail"]
    assert api.hold(member2, book["id"]).status_code == 201
    assert "active hold" in api.hold(member2, book["id"]).json()["detail"]
    assert api.hold(staff, book["id"]).status_code == 403


def test_queue_positions_are_first_come_first_served(api, staff, member, member2, member3):
    book, _ = _lent_out_book(api, staff, member)
    fourth = api.user("member4@test.example")
    for headers in (member2, member3, fourth):
        api.clock.advance(minutes=1)
        api.hold(headers, book["id"])
    assert [h["position"] for h in _holds(api, staff)] == [3, 2, 1]  # newest first
    assert _holds(api, fourth)[0]["position"] == 3


def test_returned_copy_goes_to_first_hold_and_only_that_member_can_borrow(api, staff, member, member2, member3):
    book, loan = _lent_out_book(api, staff, member)
    api.hold(member2, book["id"])
    api.clock.advance(minutes=1)
    api.hold(member3, book["id"])
    api.clock.advance(days=2)
    api.client.post(f"/loans/{loan['id']}/return", headers=member)

    ready = _holds(api, member2)[0]
    assert ready["status"] == "ready" and ready["position"] is None and ready["barcode"].startswith("LH-")
    assert _ts(ready["expires_at"]) - _ts(ready["ready_at"]) == timedelta(days=3)
    assert _holds(api, member3)[0]["position"] == 1
    assert api.client.get(f"/books/{book['id']}", headers=member).json()["copies_available"] == 0
    assert api.borrow(member3, book["id"]).status_code == 409

    r = api.borrow(member2, book["id"])
    assert r.status_code == 201 and r.json()["copy_id"] == ready["copy_id"]
    assert _holds(api, member2)[0]["status"] == "fulfilled"


def test_expired_hold_passes_copy_to_next_member_as_if_on_time(api, staff, member, member2, member3):
    book, loan = _lent_out_book(api, staff, member)
    api.hold(member2, book["id"])
    api.clock.advance(minutes=1)
    api.hold(member3, book["id"])
    api.client.post(f"/loans/{loan['id']}/return", headers=member)
    first_expiry = _ts(_holds(api, member2)[0]["expires_at"])

    api.clock.advance(days=4)  # past member2's window, inside member3's
    assert _holds(api, member2)[0]["status"] == "expired"
    nxt = _holds(api, member3)[0]
    assert nxt["status"] == "ready" and _ts(nxt["ready_at"]) == first_expiry
    assert api.borrow(member2, book["id"]).status_code == 409


def test_whole_queue_expiring_returns_copy_to_shelf(api, staff, member, member2, member3):
    book, loan = _lent_out_book(api, staff, member)
    api.hold(member2, book["id"])
    api.hold(member3, book["id"])
    api.client.post(f"/loans/{loan['id']}/return", headers=member)
    api.clock.advance(days=7)
    statuses = {h["user_id"]: h["status"] for h in _holds(api, staff)}
    assert set(statuses.values()) == {"expired"}
    assert api.client.get(f"/books/{book['id']}", headers=member).json()["copies_available"] == 1
    assert api.borrow(member, book["id"]).status_code == 201


def test_cancel_waiting_hold_moves_queue_up(api, staff, member, member2, member3):
    book, _ = _lent_out_book(api, staff, member)
    first = api.hold(member2, book["id"]).json()
    api.clock.advance(minutes=1)
    api.hold(member3, book["id"])
    r = api.client.delete(f"/holds/{first['id']}", headers=member2)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert _holds(api, member3)[0]["position"] == 1
    assert api.client.delete(f"/holds/{first['id']}", headers=member2).status_code == 409


def test_cancel_ready_hold_hands_copy_to_next(api, staff, member, member2, member3):
    book, loan = _lent_out_book(api, staff, member)
    first = api.hold(member2, book["id"]).json()
    api.clock.advance(minutes=1)
    api.hold(member3, book["id"])
    api.client.post(f"/loans/{loan['id']}/return", headers=member)
    assert api.client.delete(f"/holds/{first['id']}", headers=member3).status_code == 404
    api.client.delete(f"/holds/{first['id']}", headers=member2)
    assert _holds(api, member3)[0]["status"] == "ready"


def test_new_copy_serves_the_queue_before_the_shelf(api, staff, member, member2):
    book, _ = _lent_out_book(api, staff, member)
    api.hold(member2, book["id"])
    r = api.client.post(f"/books/{book['id']}/copies", headers=staff)
    assert r.json()["status"] == "held"
    assert _holds(api, member2)[0]["copy_id"] == r.json()["id"]


def test_repaired_copy_serves_the_queue(api, staff, member, member2):
    book = api.book(staff, copies=2)
    first, _ = api.client.get(f"/books/{book['id']}/copies", headers=staff).json()
    api.client.patch(f"/copies/{first['id']}", json={"status": "maintenance"}, headers=staff)
    api.borrow(member, book["id"])
    api.hold(member2, book["id"])
    r = api.client.patch(f"/copies/{first['id']}", json={"status": "available"}, headers=staff)
    assert r.json()["status"] == "held"
    assert _holds(api, member2)[0]["status"] == "ready"
    r = api.client.patch(f"/copies/{first['id']}", json={"status": "lost"}, headers=staff)
    assert r.status_code == 409


def test_deactivating_a_member_releases_their_ready_hold(api, staff, admin, member, member2, member3):
    book, loan = _lent_out_book(api, staff, member)
    api.hold(member2, book["id"])
    api.clock.advance(minutes=1)
    api.hold(member3, book["id"])
    api.client.post(f"/loans/{loan['id']}/return", headers=member)
    member2_id = api.user_id(member2)
    api.client.patch(f"/users/{member2_id}", json={"is_active": False}, headers=admin)
    assert [h["status"] for h in _holds(api, staff, user_id=member2_id)] == ["cancelled"]
    assert _holds(api, member3)[0]["status"] == "ready"


def test_promoting_a_member_to_staff_releases_their_ready_hold(api, staff, admin, member, member2, member3):
    book, loan = _lent_out_book(api, staff, member)
    api.hold(member2, book["id"])
    api.clock.advance(minutes=1)
    api.hold(member3, book["id"])
    api.client.post(f"/loans/{loan['id']}/return", headers=member)
    member2_id = api.user_id(member2)
    api.client.patch(f"/users/{member2_id}", json={"role": "librarian"}, headers=admin)
    assert [h["status"] for h in _holds(api, staff, user_id=member2_id)] == ["cancelled"]
    assert _holds(api, member3)[0]["status"] == "ready"


def test_staff_filters_holds_by_status(api, staff, member, member2):
    book, loan = _lent_out_book(api, staff, member)
    api.hold(member2, book["id"])
    assert len(_holds(api, staff, status="waiting")) == 1
    api.client.post(f"/loans/{loan['id']}/return", headers=staff)
    assert len(_holds(api, staff, status="waiting")) == 0
    assert len(_holds(api, staff, status="ready")) == 1
