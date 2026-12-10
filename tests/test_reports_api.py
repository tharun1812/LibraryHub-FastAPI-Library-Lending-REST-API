"""Reports, health check, error format and OpenAPI metadata."""

from __future__ import annotations


def test_summary_counts(api, staff, member, member2):
    a, b = api.book(staff, copies=2), api.book(staff, copies=1)
    late = api.borrow(member, a["id"]).json()
    api.borrow(member2, b["id"])
    api.hold(member, b["id"])
    api.clock.advance(days=15)
    api.client.post(f"/loans/{late['id']}/return", headers=member)
    s = api.client.get("/reports/summary", headers=staff).json()
    assert s["books"] == 2
    assert s["copies"] == {"available": 2, "on_loan": 1, "held": 0, "maintenance": 0, "lost": 0}
    assert s["users"] == {"member": 2, "librarian": 1, "admin": 0}
    assert (s["loans_total"], s["loans_active"], s["loans_overdue"]) == (2, 1, 1)
    assert (s["holds_waiting"], s["fines_unpaid_cents"]) == (1, 25)


def test_reports_are_staff_only(api, member):
    assert api.client.get("/reports/summary", headers=member).status_code == 403
    assert api.client.get("/reports/popular", headers=member).status_code == 403


def test_popular_ranks_recent_loans(api, staff, member, member2):
    old, hot, warm = api.book(staff, title="Old"), api.book(staff, title="Hot", copies=2), api.book(staff, title="Warm")
    loan = api.borrow(member, old["id"]).json()
    api.client.post(f"/loans/{loan['id']}/return", headers=member)
    api.clock.advance(days=40)  # the "Old" loan falls outside a 30-day window
    api.borrow(member, hot["id"])
    api.borrow(member2, hot["id"])
    api.borrow(member2, warm["id"])
    r = api.client.get("/reports/popular", params={"days": 30}, headers=staff).json()
    assert r["days"] == 30
    assert [(i["title"], i["loans"]) for i in r["items"]] == [("Hot", 2), ("Warm", 1)]
    r = api.client.get("/reports/popular", params={"days": 60, "limit": 1}, headers=staff).json()
    assert [i["title"] for i in r["items"]] == ["Hot"]
    assert api.client.get("/reports/popular", params={"days": 0}, headers=staff).status_code == 422


def test_health_needs_no_auth(api):
    assert api.client.get("/health").json() == {"status": "ok", "database": "ok"}


def test_errors_are_consistent(api, member):
    assert api.client.get("/books/12345", headers=member).json() == {"detail": "book not found"}
    r = api.client.get("/books", params={"limit": "lots"}, headers=member)
    assert r.json()["detail"] == "invalid request"
    assert r.json()["errors"][0]["field"] == "query.limit"
    r = api.client.post("/auth/login", data={"username": "x@test.example"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "body.password"


def test_openapi_documents_every_operation(api):
    spec = api.client.get("/openapi.json").json()
    assert spec["info"]["title"] == "LibraryHub" and spec["info"]["description"]
    operations = [op for path in spec["paths"].values() for op in path.values()]
    assert len(operations) >= 25
    assert all(op.get("summary") and op.get("tags") for op in operations)
