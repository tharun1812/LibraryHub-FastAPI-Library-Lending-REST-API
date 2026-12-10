"""Shared test helpers (kept out of conftest.py so they can be imported normally)."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from libraryhub import rules
from libraryhub.config import Settings
from libraryhub.database import make_engine, reset_db
from libraryhub.main import create_app
from libraryhub.models import Copy, Fine, Hold, Loan, User
from libraryhub.security import hash_password

T0 = datetime(2026, 3, 2, 9, 0, tzinfo=timezone.utc)
PASSWORD = "test-password-1"
FAST_SCRYPT_N = 2**8  # cheap hashing keeps the suite fast; production uses 2**14
SECRET = "test-secret-that-is-long-enough-0123456789"  # 32+ bytes, as PyJWT recommends for HS256
# CI sets TEST_DATABASE_URL to run the whole suite against PostgreSQL.
# Tests jump days ahead on the fake clock; long-lived tokens keep fixtures valid across those jumps.
LONG_TOKEN_MINUTES = 60 * 24 * 365
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "sqlite://")


class FakeClock:
    """A controllable clock: the app reads time only through this callable."""

    def __init__(self, start: datetime = T0) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> datetime:
        self.now += timedelta(**kwargs)
        return self.now


def fresh_engine():
    engine = make_engine(DATABASE_URL)
    reset_db(engine)
    return engine


def isbn13(n: int) -> str:
    """A valid, deterministic ISBN-13 for test number n."""
    first12 = f"979{n:09d}"
    return first12 + rules.isbn13_check_digit(first12)


class Api:
    """A TestClient plus shortcuts for the setup most API tests need."""

    def __init__(self, clock: FakeClock | None = None, token_minutes: int = LONG_TOKEN_MINUTES) -> None:
        self.clock = clock or FakeClock()
        fresh_engine().dispose()
        settings = Settings(secret=SECRET, database_url=DATABASE_URL, scrypt_n=FAST_SCRYPT_N,
                            token_minutes=token_minutes)
        self.app = create_app(settings, self.clock)
        self.client = TestClient(self.app)
        self._books = 0

    def session(self) -> Session:
        return self.app.state.sessionmaker()

    def user(self, email: str, role: str = "member", full_name: str = "Test User") -> dict[str, str]:
        """Insert a user directly (staff cannot self-register) and return auth headers."""
        with self.session() as db:
            db.add(User(email=email, full_name=full_name, role=role, is_active=True,
                        password_hash=hash_password(PASSWORD, FAST_SCRYPT_N), created_at=self.clock()))
            db.commit()
        return self.login(email)

    def login(self, email: str, password: str = PASSWORD) -> dict[str, str]:
        r = self.client.post("/auth/login", data={"username": email, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def user_id(self, headers: dict[str, str]) -> int:
        return self.client.get("/users/me", headers=headers).json()["id"]

    def book(self, staff: dict[str, str], copies: int = 1, **fields) -> dict:
        self._books += 1
        body = {"isbn": isbn13(self._books), "title": f"Book {self._books}", "author": "Some Author",
                "category": "Fiction", "published_year": 2000} | fields
        r = self.client.post("/books", json=body, headers=staff)
        assert r.status_code == 201, r.text
        for _ in range(copies):
            assert self.client.post(f"/books/{r.json()['id']}/copies", headers=staff).status_code == 201
        return r.json()

    def borrow(self, headers: dict[str, str], book_id: int):
        return self.client.post("/loans", json={"book_id": book_id}, headers=headers)

    def hold(self, headers: dict[str, str], book_id: int):
        return self.client.post("/holds", json={"book_id": book_id}, headers=headers)


def check_invariants(db: Session) -> None:
    """Assert the cross-table invariants the lending rules are meant to guarantee."""
    open_loans = {}
    for copy_id, n in db.execute(select(Loan.copy_id, func.count()).where(Loan.returned_at.is_(None))
                                 .group_by(Loan.copy_id)):
        open_loans[copy_id] = n
    ready = {}
    for copy_id, n in db.execute(select(Hold.copy_id, func.count()).where(Hold.status == "ready")
                                 .group_by(Hold.copy_id)):
        ready[copy_id] = n

    for copy in db.scalars(select(Copy)):
        assert (copy.status == "on_loan") == (open_loans.get(copy.id, 0) == 1), f"copy {copy.id} loan mismatch"
        assert open_loans.get(copy.id, 0) <= 1
        assert (copy.status == "held") == (ready.get(copy.id, 0) == 1), f"copy {copy.id} hold mismatch"
        assert ready.get(copy.id, 0) <= 1

    for hold in db.scalars(select(Hold).where(Hold.status == "ready")):
        assert hold.copy is not None and hold.copy.book_id == hold.book_id

    waiting_books = set(db.scalars(select(Hold.book_id).where(Hold.status == "waiting")))
    available_books = set(db.scalars(select(Copy.book_id).where(Copy.status == "available")))
    assert not waiting_books & available_books, "a waiting hold coexists with an available copy"

    per_user = db.execute(select(Loan.user_id, func.count()).where(Loan.returned_at.is_(None))
                          .group_by(Loan.user_id)).all()
    assert all(n <= rules.MAX_OPEN_LOANS for _, n in per_user)

    for fine in db.scalars(select(Fine)):
        loan = fine.loan
        assert loan.returned_at is not None and fine.user_id == loan.user_id
        days = rules.days_overdue(loan.due_at, loan.returned_at)
        assert fine.days_overdue == days and fine.amount_cents == rules.fine_cents(days)
