"""Loans, renewals, returns and fines through the HTTP API."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_borrow_lends_a_copy_for_fourteen_days(api, staff, member):
    book = api.book(staff, copies=1)
    r = api.borrow(member, book["id"])
    assert r.status_code == 201
    loan = r.json()
    assert _ts(loan["due_at"]) - _ts(loan["borrowed_at"]) == timedelta(days=14)
    assert loan["renewals_left"] == 2 and not loan["is_overdue"]
    assert api.client.get(f"/books/{book['id']}", headers=member).json()["copies_available"] == 0


def test_staff_accounts_do_not_borrow(api, staff):
    book = api.book(staff, copies=1)
    assert api.borrow(staff, book["id"]).status_code == 403


def test_borrow_refused_when_no_copy_or_unknown_book(api, staff, member, member2):
    book = api.book(staff, copies=1)
    api.borrow(member, book["id"])
    r = api.borrow(member2, book["id"])
    assert r.status_code == 409 and "place a hold" in r.json()["detail"]
    assert api.borrow(member2, 999).status_code == 404
    assert api.client.post("/loans", json={"book_id": 0}, headers=member2).status_code == 422


def test_cannot_borrow_the_same_book_twice(api, staff, member):
    book = api.book(staff, copies=2)
    api.borrow(member, book["id"])
    r = api.borrow(member, book["id"])
    assert r.status_code == 409 and "already" in r.json()["detail"]


def test_maximum_five_open_loans(api, staff, member):
    books = [api.book(staff, copies=1) for _ in range(6)]
    for book in books[:5]:
        assert api.borrow(member, book["id"]).status_code == 201
    r = api.borrow(member, books[5]["id"])
    assert r.status_code == 409 and "maximum of 5" in r.json()["detail"]


def test_overdue_loan_blocks_borrowing(api, staff, member):
    first, second = api.book(staff), api.book(staff)
    api.borrow(member, first["id"])
    api.clock.advance(days=14, seconds=1)
    r = api.borrow(member, second["id"])
    assert r.status_code == 409 and "overdue" in r.json()["detail"]


@pytest.mark.parametrize(("days_late", "blocked"), [(19, False), (20, True)])
def test_unpaid_fines_of_five_dollars_block_borrowing(api, staff, member, days_late, blocked):
    first, second = api.book(staff), api.book(staff)
    loan = api.borrow(member, first["id"]).json()
    api.clock.advance(days=14 + days_late)
    fine = api.client.post(f"/loans/{loan['id']}/return", headers=member).json()["fine"]
    assert fine["amount_cents"] == days_late * 25
    r = api.borrow(member, second["id"])
    assert (r.status_code == 409) is blocked
    if blocked:
        assert "unpaid fines" in r.json()["detail"]
        api.client.post(f"/fines/{fine['id']}/pay", headers=member)
        assert api.borrow(member, second["id"]).status_code == 201


def test_renewal_adds_fourteen_days_twice_then_stops(api, staff, member):
    book = api.book(staff)
    loan = api.borrow(member, book["id"]).json()
    due = _ts(loan["due_at"])
    for n in (1, 2):
        r = api.client.post(f"/loans/{loan['id']}/renew", headers=member)
        assert r.status_code == 200 and _ts(r.json()["due_at"]) == due + timedelta(days=14 * n)
    r = api.client.post(f"/loans/{loan['id']}/renew", headers=member)
    assert r.status_code == 409 and "limit" in r.json()["detail"]


def test_overdue_loan_cannot_be_renewed(api, staff, member):
    loan = api.borrow(member, api.book(staff)["id"]).json()
    api.clock.advance(days=15)
    r = api.client.post(f"/loans/{loan['id']}/renew", headers=member)
    assert r.status_code == 409 and "overdue" in r.json()["detail"]


def test_waiting_hold_blocks_renewal(api, staff, member, member2):
    book = api.book(staff)
    loan = api.borrow(member, book["id"]).json()
    assert api.hold(member2, book["id"]).status_code == 201
    r = api.client.post(f"/loans/{loan['id']}/renew", headers=member)
    assert r.status_code == 409 and "waiting" in r.json()["detail"]


def test_on_time_return_has_no_fine(api, staff, member):
    book = api.book(staff)
    loan = api.borrow(member, book["id"]).json()
    api.clock.advance(days=14)
    r = api.client.post(f"/loans/{loan['id']}/return", headers=member)
    assert r.status_code == 200 and r.json()["fine"] is None
    assert r.json()["loan"]["returned_at"] is not None
    assert api.client.get(f"/books/{book['id']}", headers=member).json()["copies_available"] == 1


def test_one_second_late_is_one_day_fine(api, staff, member):
    loan = api.borrow(member, api.book(staff)["id"]).json()
    api.clock.advance(days=14, seconds=1)
    fine = api.client.post(f"/loans/{loan['id']}/return", headers=member).json()["fine"]
    assert fine["days_overdue"] == 1 and fine["amount_cents"] == 25 and fine["status"] == "unpaid"


def test_fine_is_capped_and_charged_to_borrower_when_staff_checks_in(api, staff, member):
    loan = api.borrow(member, api.book(staff)["id"]).json()
    api.clock.advance(days=114)
    r = api.client.post(f"/loans/{loan['id']}/return", headers=staff)
    fine = r.json()["fine"]
    assert fine["days_overdue"] == 100 and fine["amount_cents"] == 1000
    assert fine["user_id"] == api.user_id(member)
    assert api.client.get("/fines", headers=member).json()["total"] == 1


def test_return_twice_is_refused(api, staff, member):
    loan = api.borrow(member, api.book(staff)["id"]).json()
    api.client.post(f"/loans/{loan['id']}/return", headers=member)
    r = api.client.post(f"/loans/{loan['id']}/return", headers=member)
    assert r.status_code == 409 and "already been returned" in r.json()["detail"]


def test_other_members_loans_are_invisible(api, staff, member, member2):
    loan = api.borrow(member, api.book(staff)["id"]).json()
    for call in (
        lambda: api.client.get(f"/loans/{loan['id']}", headers=member2),
        lambda: api.client.post(f"/loans/{loan['id']}/renew", headers=member2),
        lambda: api.client.post(f"/loans/{loan['id']}/return", headers=member2),
    ):
        r = call()
        assert r.status_code == 404 and r.json() == {"detail": "loan not found"}
    assert api.client.get(f"/loans/{loan['id']}", headers=staff).status_code == 200


def test_loan_list_filters(api, staff, member, member2):
    a, b, c = api.book(staff), api.book(staff), api.book(staff)
    returned = api.borrow(member, a["id"]).json()
    api.client.post(f"/loans/{returned['id']}/return", headers=member)
    api.borrow(member, b["id"])
    api.clock.advance(days=10)
    api.borrow(member2, c["id"])
    api.clock.advance(days=5)  # member's loan of b is now overdue, member2's is not

    def ids(headers, **params):
        return [x["book_id"] for x in api.client.get("/loans", params=params, headers=headers).json()["items"]]

    assert sorted(ids(member)) == [a["id"], b["id"]]
    assert ids(member, status="returned") == [a["id"]]
    assert ids(member, status="overdue") == [b["id"]]
    assert sorted(ids(staff, status="active")) == [b["id"], c["id"]]
    assert ids(staff, user_id=api.user_id(member2)) == [c["id"]]
    assert ids(member, user_id=api.user_id(member2)) == ids(member)  # members cannot widen the filter


def test_fines_pay_waive_and_visibility(api, staff, member, member2):
    first, second = api.book(staff), api.book(staff)
    for book in (first, second):
        loan = api.borrow(member, book["id"]).json()
        api.clock.advance(days=16)
        api.client.post(f"/loans/{loan['id']}/return", headers=member)
    fines = api.client.get("/fines", headers=member).json()["items"]
    to_pay, to_waive = fines
    assert api.client.post(f"/fines/{to_pay['id']}/pay", headers=member2).status_code == 404
    r = api.client.post(f"/fines/{to_pay['id']}/pay", headers=member)
    assert r.status_code == 200 and r.json()["status"] == "paid"
    assert api.client.post(f"/fines/{to_pay['id']}/pay", headers=member).status_code == 409
    assert api.client.post(f"/fines/{to_waive['id']}/waive", headers=member).status_code == 403
    r = api.client.post(f"/fines/{to_waive['id']}/waive", headers=staff)
    assert r.status_code == 200 and r.json()["status"] == "waived"
    assert api.client.get("/fines", params={"status": "unpaid"}, headers=member).json()["total"] == 0
    assert api.client.get("/fines", params={"status": "paid"}, headers=staff).json()["total"] == 1
    assert api.client.get("/fines", headers=member2).json()["total"] == 0
