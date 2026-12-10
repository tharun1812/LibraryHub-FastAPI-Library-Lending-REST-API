"""Randomized stress test: hundreds of random operations through the service layer.

After every single operation the database invariants are checked, so any rule
combination that corrupts state is caught at the step that caused it.
"""

from __future__ import annotations

import random
from datetime import timedelta

import pytest
from sqlalchemy import select

from libraryhub import services
from libraryhub.database import make_sessionmaker
from libraryhub.errors import ServiceError
from libraryhub.models import Copy, Fine, Hold, Loan, User
from tests.helpers import FAST_SCRYPT_N, T0, check_invariants, fresh_engine, isbn13

STEPS = 400
SEEDS = (1, 2, 3, 4, 5)


def _setup(db, rng: random.Random):
    librarian = User(email="lib@test.example", full_name="L", password_hash="x", role="librarian",
                     created_at=T0)
    db.add(librarian)
    members = [services.register_user(db, email=f"m{i}@test.example", full_name=f"M{i}", password="password1",
                                      now=T0, scrypt_n=FAST_SCRYPT_N) for i in range(6)]
    books = []
    for i in range(6):
        book = services.create_book(db, data={"isbn": isbn13(i), "title": f"B{i}",
                                              "author": "A", "category": "C", "published_year": 2000}, now=T0)
        for _ in range(rng.choice((0, 1, 1, 2))):
            services.add_copy(db, book_id=book.id, now=T0)
        books.append(book)
    db.commit()
    return librarian, members, books


def _pick(rng: random.Random, items):
    return rng.choice(items) if items else None


@pytest.mark.parametrize("seed", SEEDS)
def test_random_operations_preserve_invariants(seed):
    rng = random.Random(seed)
    engine = fresh_engine()
    db = make_sessionmaker(engine)()
    librarian, members, books = _setup(db, rng)
    now = T0
    done: dict[str, int] = {}

    def open_loans():
        return list(db.scalars(select(Loan).where(Loan.returned_at.is_(None)).order_by(Loan.id)))

    def live_holds():
        return list(db.scalars(select(Hold).where(Hold.status.in_(("waiting", "ready"))).order_by(Hold.id)))

    def unpaid_fines():
        return list(db.scalars(select(Fine).where(Fine.paid_at.is_(None), Fine.waived_at.is_(None))))

    ops = {
        "borrow": lambda: services.borrow(db, user=rng.choice(members), book_id=rng.choice(books).id, now=now),
        "hold": lambda: services.place_hold(db, user=rng.choice(members), book_id=rng.choice(books).id, now=now),
        "return": lambda: (loan := _pick(rng, open_loans())) and services.return_loan(
            db, actor=librarian, loan_id=loan.id, now=now),
        "renew": lambda: (loan := _pick(rng, open_loans())) and services.renew(
            db, actor=librarian, loan_id=loan.id, now=now),
        "cancel": lambda: (hold := _pick(rng, live_holds())) and services.cancel_hold(
            db, actor=db.get(User, hold.user_id), hold_id=hold.id, now=now),
        "pay": lambda: (fine := _pick(rng, unpaid_fines())) and services.pay_fine(
            db, actor=db.get(User, fine.user_id), fine_id=fine.id, now=now),
        "waive": lambda: (fine := _pick(rng, unpaid_fines())) and services.waive_fine(
            db, actor=librarian, fine_id=fine.id, now=now),
        "add_copy": lambda: services.add_copy(db, book_id=rng.choice(books).id, now=now),
        "copy_status": lambda: (copy := _pick(rng, list(db.scalars(select(Copy).order_by(Copy.id))))) and (
            services.set_copy_status(db, copy_id=copy.id, status=rng.choice(("available", "maintenance", "lost")),
                                     now=now)),
        "expire": lambda: services.process_expired_holds(db, now),
    }
    names = list(ops)
    weights = [30, 15, 18, 6, 4, 5, 2, 2, 5, 3]

    for _ in range(STEPS):
        now += timedelta(hours=rng.choice((0, 1, 6, 24, 24, 72)), minutes=rng.randrange(60))
        name = rng.choices(names, weights)[0]
        try:
            ops[name]()
            done[name] = done.get(name, 0) + 1
        except ServiceError:
            db.rollback()
        check_invariants(db)

    # The run must actually exercise the interesting paths, not just refuse everything.
    assert done.get("borrow", 0) > 20 and done.get("return", 0) > 20 and done.get("hold", 0) > 3
    assert db.scalar(select(Fine.id).limit(1)) is not None
    db.close()
    engine.dispose()
