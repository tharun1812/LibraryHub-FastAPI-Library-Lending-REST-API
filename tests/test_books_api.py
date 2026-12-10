"""Catalogue CRUD, search, paging and copies."""

from __future__ import annotations

from tests.helpers import isbn13


def _titles(r) -> list[str]:
    return [b["title"] for b in r.json()["items"]]


def test_staff_creates_book_and_isbn10_is_stored_as_isbn13(api, staff):
    r = api.client.post("/books", headers=staff, json={
        "isbn": "0-306-40615-2", "title": "Signal Processing", "author": "A. Author",
        "category": "Science", "published_year": 1999})
    assert r.status_code == 201
    assert r.json()["isbn"] == "9780306406157"
    assert r.json()["copies_total"] == 0 and r.json()["copies_available"] == 0


def test_member_cannot_create_books(api, member):
    r = api.client.post("/books", headers=member, json={
        "isbn": isbn13(1), "title": "T", "author": "A", "category": "C", "published_year": 2000})
    assert r.status_code == 403


def test_same_book_as_isbn10_and_isbn13_is_a_duplicate(api, staff):
    api.book(staff, isbn="9780306406157")
    r = api.client.post("/books", headers=staff, json={
        "isbn": "0306406152", "title": "Dup", "author": "A", "category": "C", "published_year": 2000})
    assert r.status_code == 409


def test_invalid_isbn_and_year_are_validation_errors(api, staff):
    r = api.client.post("/books", headers=staff, json={
        "isbn": "978-0-306-40615-8", "title": "T", "author": "A", "category": "C", "published_year": 1200})
    fields = {e["field"]: e["message"] for e in r.json()["errors"]}
    assert r.status_code == 422
    assert "checksum" in fields["body.isbn"] and "body.published_year" in fields


def test_get_update_and_missing_book(api, staff, member):
    book = api.book(staff, copies=2)
    r = api.client.get(f"/books/{book['id']}", headers=member)
    assert r.json()["copies_total"] == 2 and r.json()["copies_available"] == 2
    new = {"isbn": book["isbn"], "title": "Renamed", "author": "B", "category": "History", "published_year": 1990}
    r = api.client.put(f"/books/{book['id']}", headers=staff, json=new)
    assert r.status_code == 200 and r.json()["title"] == "Renamed" and r.json()["copies_total"] == 2
    assert api.client.get("/books/999", headers=member).json() == {"detail": "book not found"}


def test_books_require_authentication(api):
    assert api.client.get("/books").status_code == 401


def test_delete_never_lent_book(api, staff, member):
    book = api.book(staff, copies=1)
    assert api.client.delete(f"/books/{book['id']}", headers=staff).status_code == 204
    assert api.client.get(f"/books/{book['id']}", headers=member).status_code == 404


def test_delete_refused_once_the_book_was_lent(api, staff, member):
    book = api.book(staff, copies=1)
    loan = api.borrow(member, book["id"]).json()
    api.client.post(f"/loans/{loan['id']}/return", headers=member)
    r = api.client.delete(f"/books/{book['id']}", headers=staff)
    assert r.status_code == 409 and "lent" in r.json()["detail"]


def test_search_matches_title_author_and_hyphenated_isbn(api, staff, member):
    api.book(staff, title="Dune", author="Frank Herbert", isbn="978-0-306-40615-7")
    api.book(staff, title="Emma", author="Jane Austen")
    assert _titles(api.client.get("/books", params={"q": "dUnE"}, headers=member)) == ["Dune"]
    assert _titles(api.client.get("/books", params={"q": "austen"}, headers=member)) == ["Emma"]
    assert _titles(api.client.get("/books", params={"q": "0-306-40615"}, headers=member)) == ["Dune"]


def test_like_wildcards_in_search_are_literal(api, staff, member):
    api.book(staff, title="100% Pure")
    api.book(staff, title="1000 Days")
    api.book(staff, title="snake_case")
    api.book(staff, title="snakeXcase")
    assert _titles(api.client.get("/books", params={"q": "0%"}, headers=member)) == ["100% Pure"]
    assert _titles(api.client.get("/books", params={"q": "e_c"}, headers=member)) == ["snake_case"]
    assert api.client.get("/books", params={"q": "%"}, headers=member).json()["total"] == 1


def test_filters_category_author_and_available_only(api, staff, member):
    api.book(staff, title="A", category="History", author="Mary Beard", copies=1)
    api.book(staff, title="B", category="history", author="Tom Holland", copies=0)
    api.book(staff, title="C", category="Fiction", author="Mary Shelley", copies=1)
    assert _titles(api.client.get("/books", params={"category": "HISTORY"}, headers=member)) == ["A", "B"]
    assert _titles(api.client.get("/books", params={"author": "mary"}, headers=member)) == ["A", "C"]
    r = api.client.get("/books", params={"category": "history", "available_only": True}, headers=member)
    assert _titles(r) == ["A"]


def test_sorting_and_paging_envelope(api, staff, member):
    for title, year in [("Beta", 1990), ("alpha", 2010), ("Gamma", 1950)]:
        api.book(staff, title=title, published_year=year)
        api.clock.advance(minutes=1)
    def get(**params):
        return api.client.get("/books", params=params, headers=member)

    assert _titles(get()) == ["alpha", "Beta", "Gamma"]
    assert _titles(get(sort="year")) == ["Gamma", "Beta", "alpha"]
    assert _titles(get(sort="year", order="desc")) == ["alpha", "Beta", "Gamma"]
    assert _titles(get(sort="newest")) == ["Gamma", "alpha", "Beta"]
    page = get(limit=2, offset=2).json()
    assert page == page | {"total": 3, "limit": 2, "offset": 2} and len(page["items"]) == 1
    assert get(limit=101).status_code == 422
    assert get(sort="price").status_code == 422


def test_copies_get_sequential_barcodes(api, staff, member):
    book = api.book(staff, copies=2)
    copies = api.client.get(f"/books/{book['id']}/copies", headers=staff).json()
    assert [c["barcode"] for c in copies] == [f"LH-{book['id']:05d}-001", f"LH-{book['id']:05d}-002"]
    assert api.client.get(f"/books/{book['id']}/copies", headers=member).status_code == 403
    assert api.client.post("/books/999/copies", headers=staff).status_code == 404


def test_copy_status_changes(api, staff, member):
    book = api.book(staff, copies=2)
    first, second = api.client.get(f"/books/{book['id']}/copies", headers=staff).json()
    r = api.client.patch(f"/copies/{first['id']}", json={"status": "maintenance"}, headers=staff)
    assert r.status_code == 200 and r.json()["status"] == "maintenance"
    api.borrow(member, book["id"])  # takes the second copy
    r = api.client.patch(f"/copies/{second['id']}", json={"status": "lost"}, headers=staff)
    assert r.status_code == 409 and "on_loan" in r.json()["detail"]
    r = api.client.patch(f"/copies/{first['id']}", json={"status": "on_loan"}, headers=staff)
    assert r.status_code == 422
    assert api.client.patch("/copies/999", json={"status": "lost"}, headers=staff).status_code == 404
