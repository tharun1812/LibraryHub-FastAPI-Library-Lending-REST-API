"""Database-level constraints hold even if the service layer is bypassed."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from libraryhub.database import make_sessionmaker
from libraryhub.models import Book, Copy, Fine, Hold, Loan, User
from tests.helpers import T0, fresh_engine, isbn13


@pytest.fixture
def db():
    engine = fresh_engine()
    with make_sessionmaker(engine)() as session:
        user = User(email="u@test.example", full_name="U", password_hash="x", role="member", created_at=T0)
        book = Book(isbn=isbn13(1), title="T", author="A", category="C", published_year=2000, created_at=T0)
        session.add_all([user, book])
        session.flush()
        session.add(Copy(book_id=book.id, barcode="LH-00001-001", status="available"))
        session.commit()
        yield session
    engine.dispose()


def _loan(**overrides) -> Loan:
    fields = dict(copy_id=1, user_id=1, borrowed_at=T0, due_at=T0 + timedelta(days=14), renewals=0)
    return Loan(**fields | overrides)


def test_only_one_open_loan_per_copy(db):
    db.add(_loan())
    db.commit()
    db.add(_loan())
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_returned_loans_do_not_block_a_new_open_loan(db):
    db.add(_loan(returned_at=T0 + timedelta(days=1)))
    db.add(_loan(borrowed_at=T0 + timedelta(days=2), due_at=T0 + timedelta(days=16)))
    db.commit()
    assert db.query(Loan).count() == 2


def test_one_live_hold_per_member_and_book(db):
    db.add(Hold(book_id=1, user_id=1, status="cancelled", created_at=T0))
    db.add(Hold(book_id=1, user_id=1, status="waiting", created_at=T0))
    db.commit()
    db.add(Hold(book_id=1, user_id=1, status="waiting", created_at=T0))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


@pytest.mark.parametrize(
    "bad",
    [
        lambda: Copy(book_id=1, barcode="LH-00001-002", status="borrowed"),
        lambda: User(email="Upper@test.example", full_name="X", password_hash="x", role="member", created_at=T0),
        lambda: User(email="r@test.example", full_name="X", password_hash="x", role="superuser", created_at=T0),
        lambda: Book(isbn="123", title="T", author="A", category="C", published_year=2000, created_at=T0),
        lambda: _loan(renewals=3),
        lambda: Hold(book_id=1, user_id=1, status="ready", created_at=T0),
    ],
    ids=["copy-status", "email-case", "role", "isbn-length", "renewals", "ready-without-copy"],
)
def test_check_constraints(db, bad):
    db.add(bad())
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_fine_amount_must_be_positive(db):
    db.add(_loan(returned_at=T0 + timedelta(days=20)))
    db.commit()
    db.add(Fine(loan_id=1, user_id=1, amount_cents=0, days_overdue=6, created_at=T0))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
