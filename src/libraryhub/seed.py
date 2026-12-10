"""Build a demo database and replay 45 days of simulated lending through the real services.

The catalogue uses real, well-known book titles, but every ISBN is randomly
generated (valid checksum, NOT the book's real ISBN) and all users and activity
are synthetic. Usage:

    python -m libraryhub.seed --database-url sqlite:///./libraryhub.db --reset

The simulation only depends on times relative to the end moment, so the facts
it writes (counts, totals) are identical on every run with the same --seed.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from libraryhub import rules, services
from libraryhub.config import DEFAULT_SCRYPT_N
from libraryhub.database import make_engine, make_sessionmaker, reset_db
from libraryhub.errors import ServiceError
from libraryhub.models import Book, Copy, Fine, Hold, Loan, User
from libraryhub.security import hash_password

SIMULATED_DAYS = 45
DEFAULT_SEED = 7
DEMO_PASSWORD = "libraryhub-demo"

# (title, author, published_year, category): real titles, generated ISBNs.
CATALOGUE = [
    ("Pride and Prejudice", "Jane Austen", 1813, "Fiction"),
    ("Nineteen Eighty-Four", "George Orwell", 1949, "Fiction"),
    ("To Kill a Mockingbird", "Harper Lee", 1960, "Fiction"),
    ("The Great Gatsby", "F. Scott Fitzgerald", 1925, "Fiction"),
    ("Moby-Dick", "Herman Melville", 1851, "Fiction"),
    ("Jane Eyre", "Charlotte Bronte", 1847, "Fiction"),
    ("Wuthering Heights", "Emily Bronte", 1847, "Fiction"),
    ("Brave New World", "Aldous Huxley", 1932, "Fiction"),
    ("The Hobbit", "J. R. R. Tolkien", 1937, "Fiction"),
    ("Frankenstein", "Mary Shelley", 1818, "Fiction"),
    ("Dracula", "Bram Stoker", 1897, "Fiction"),
    ("Crime and Punishment", "Fyodor Dostoevsky", 1866, "Fiction"),
    ("Anna Karenina", "Leo Tolstoy", 1878, "Fiction"),
    ("The Catcher in the Rye", "J. D. Salinger", 1951, "Fiction"),
    ("Of Mice and Men", "John Steinbeck", 1937, "Fiction"),
    ("The Grapes of Wrath", "John Steinbeck", 1939, "Fiction"),
    ("Beloved", "Toni Morrison", 1987, "Fiction"),
    ("One Hundred Years of Solitude", "Gabriel Garcia Marquez", 1967, "Fiction"),
    ("Things Fall Apart", "Chinua Achebe", 1958, "Fiction"),
    ("The Road", "Cormac McCarthy", 2006, "Fiction"),
    ("A Brief History of Time", "Stephen Hawking", 1988, "Science"),
    ("The Selfish Gene", "Richard Dawkins", 1976, "Science"),
    ("Cosmos", "Carl Sagan", 1980, "Science"),
    ("The Double Helix", "James D. Watson", 1968, "Science"),
    ("Silent Spring", "Rachel Carson", 1962, "Science"),
    ("On the Origin of Species", "Charles Darwin", 1859, "Science"),
    ("The Art of Computer Programming", "Donald E. Knuth", 1968, "Computing"),
    ("Structure and Interpretation of Computer Programs", "Harold Abelson and Gerald Jay Sussman", 1985, "Computing"),
    ("The Pragmatic Programmer", "Andrew Hunt and David Thomas", 1999, "Computing"),
    ("Introduction to Algorithms", "Thomas H. Cormen et al.", 1990, "Computing"),
    ("The Elements of Statistical Learning", "Trevor Hastie, Robert Tibshirani and Jerome Friedman", 2001, "Computing"),
    ("Thinking, Fast and Slow", "Daniel Kahneman", 2011, "Psychology"),
    ("Sapiens", "Yuval Noah Harari", 2011, "History"),
    ("Guns, Germs, and Steel", "Jared Diamond", 1997, "History"),
    ("The Wealth of Nations", "Adam Smith", 1776, "Economics"),
]

# Fictional people; emails use the reserved example.org domain.
STAFF = [
    ("admin@libraryhub.example.org", "Avery Admin", "admin"),
    ("librarian1@libraryhub.example.org", "Lee Librarian", "librarian"),
    ("librarian2@libraryhub.example.org", "Sam Shelver", "librarian"),
]
MEMBERS = ["Mira Patel", "Jonas Berg", "Aiko Tanaka", "Omar Haddad", "Lucia Romero",
           "Kwame Mensah", "Ingrid Larsen", "Ravi Kumar", "Nora Quinn"]


def generated_isbn(rng: random.Random) -> str:
    """A random ISBN-13 with a valid checksum, in the 979-8 range used by self-publishers."""
    first12 = "9798" + "".join(str(rng.randrange(10)) for _ in range(8))
    return first12 + rules.isbn13_check_digit(first12)


@dataclass
class SimStats:
    actions: Counter = field(default_factory=Counter)
    refusals: Counter = field(default_factory=Counter)

    def attempt(self, name: str, fn) -> object | None:
        try:
            result = fn()
        except ServiceError as exc:
            # Numbers vary (e.g. the fine total), so group refusals by their wording only.
            self.refusals[re.sub(r"\d+", "N", exc.detail.split(";")[0])] += 1
            return None
        self.actions[name] += 1
        return result


def _create_catalogue(db: Session, rng: random.Random, start: datetime) -> list[Book]:
    books = []
    for title, author, year, category in CATALOGUE:
        data = {"isbn": generated_isbn(rng), "title": title, "author": author, "published_year": year,
                "category": category, "description": f"Sample catalogue record for {title}."}
        book = services.create_book(db, data=data, now=start)
        for _ in range(rng.choice((1, 1, 2, 2, 3))):
            services.add_copy(db, book_id=book.id, now=start)
        books.append(book)
    return books


def _create_users(db: Session, start: datetime, password: str, scrypt_n: int) -> tuple[list[User], list[User]]:
    staff = []
    for email, name, role in STAFF:
        user = User(email=email, full_name=name, role=role, is_active=True,
                    password_hash=hash_password(password, scrypt_n), created_at=start)
        db.add(user)
        staff.append(user)
    members = []
    for i, name in enumerate(MEMBERS, start=1):
        members.append(services.register_user(
            db, email=f"member{i:02d}@libraryhub.example.org", full_name=name,
            password=password, now=start, scrypt_n=scrypt_n))
    db.commit()
    return staff, members


def simulate(db: Session, *, end: datetime, seed: int = DEFAULT_SEED, password: str = DEMO_PASSWORD,
             scrypt_n: int = DEFAULT_SCRYPT_N) -> SimStats:
    """Replay SIMULATED_DAYS of library life ending at `end`, using only the service layer."""
    rng = random.Random(seed)
    start = end - timedelta(days=SIMULATED_DAYS)
    stats = SimStats()
    books = _create_catalogue(db, rng, start)
    staff, members = _create_users(db, start, password, scrypt_n)
    librarian = staff[1]
    # A skewed popularity curve so a few titles are in demand and the hold queue gets used.
    order = books[:]
    rng.shuffle(order)
    weights = [1 / (rank + 1) ** 0.9 for rank in range(len(order))]
    repairs: list[tuple[int, int]] = []  # (day to return to the shelf, copy id)

    for day in range(SIMULATED_DAYS):
        base = start + timedelta(days=day)

        # 09:00 returns: each open loan comes back with a fixed daily probability, so some run late.
        at = base + timedelta(hours=9)
        for loan in db.scalars(select(Loan).where(Loan.returned_at.is_(None)).order_by(Loan.id)).all():
            if rng.random() < 0.075:
                stats.attempt("return", lambda: services.return_loan(db, actor=librarian, loan_id=loan.id, now=at))

        # 10:00-15:00 member visits: borrow a title, or join its queue if every copy is out.
        for i, member in enumerate(members):
            at = base + timedelta(hours=10, minutes=30 * i)
            if rng.random() < 0.30:
                book = rng.choices(order, weights)[0]
                loan = stats.attempt("borrow", lambda: services.borrow(db, user=member, book_id=book.id, now=at))
                if loan is None and rng.random() < 0.7:
                    stats.attempt("hold", lambda: services.place_hold(db, user=member, book_id=book.id, now=at))
            for loan in db.scalars(select(Loan).where(Loan.user_id == member.id, Loan.returned_at.is_(None))):
                if timedelta(0) < loan.due_at - at < timedelta(days=2) and rng.random() < 0.5:
                    stats.attempt("renew", lambda: services.renew(db, actor=member, loan_id=loan.id, now=at))

        # 16:00 pickups: members with a ready hold collect it most of the time; the rest expire.
        at = base + timedelta(hours=16)
        services.process_expired_holds(db, at)
        for hold in db.scalars(select(Hold).where(Hold.status == "ready").order_by(Hold.id)).all():
            if rng.random() < 0.45:
                member = db.get(User, hold.user_id)
                stats.attempt("pickup", lambda: services.borrow(db, user=member, book_id=hold.book_id, now=at))

        # 17:00 fines: members pay sometimes; a librarian occasionally waives one.
        at = base + timedelta(hours=17)
        for fine in db.scalars(select(Fine).where(Fine.paid_at.is_(None), Fine.waived_at.is_(None))
                               .order_by(Fine.id)).all():
            roll = rng.random()
            if roll < 0.15:
                member = db.get(User, fine.user_id)
                stats.attempt("pay_fine", lambda: services.pay_fine(db, actor=member, fine_id=fine.id, now=at))
            elif roll < 0.18:
                stats.attempt("waive_fine", lambda: services.waive_fine(db, actor=librarian, fine_id=fine.id, now=at))

        # 18:00 staff: buy a copy of the most-queued book every 10 days; repair a copy now and then.
        at = base + timedelta(hours=18)
        if day % 10 == 9:
            busiest = db.execute(select(Hold.book_id, func.count(Hold.id)).where(Hold.status == "waiting")
                                 .group_by(Hold.book_id).order_by(func.count(Hold.id).desc(), Hold.book_id)).first()
            if busiest is not None:
                stats.attempt("add_copy", lambda: services.add_copy(db, book_id=busiest[0], now=at))
        if day % 15 == 4:
            shelf = list(db.scalars(select(Copy.id).where(Copy.status == "available").order_by(Copy.id)))
            if shelf:
                copy_id = rng.choice(shelf)
                stats.attempt("to_maintenance", lambda: services.set_copy_status(
                    db, copy_id=copy_id, status="maintenance", now=at))
                repairs.append((day + 4, copy_id))
        for copy_id in [c for due_day, c in repairs if due_day == day]:
            stats.attempt("repaired", lambda: services.set_copy_status(db, copy_id=copy_id, status="available", now=at))
    return stats


def build_facts(db: Session, stats: SimStats, end: datetime) -> dict:
    """Everything the README quotes about the sample data, computed from the database."""
    fines = list(db.scalars(select(Fine)))
    loans = list(db.scalars(select(Loan)))
    returned = [x for x in loans if x.returned_at is not None]
    late = [x for x in returned if rules.days_overdue(x.due_at, x.returned_at) > 0]
    hold_status = Counter(db.scalars(select(Hold.status)))
    return {
        "simulated_days": SIMULATED_DAYS,
        "books": len(CATALOGUE),
        "users": len(STAFF) + len(MEMBERS),
        "members": len(MEMBERS),
        "actions": dict(sorted(stats.actions.items())),
        "refusals": dict(sorted(stats.refusals.items(), key=lambda kv: (-kv[1], kv[0]))),
        "loans_total": len(loans),
        "loans_returned": len(returned),
        "loans_returned_late": len(late),
        "late_return_share": round(len(late) / len(returned), 3) if returned else 0.0,
        "fines_issued": len(fines),
        "fines_total_cents": sum(f.amount_cents for f in fines),
        "fines_capped": sum(1 for f in fines if f.amount_cents == rules.FINE_CAP_CENTS),
        "holds_by_status": dict(sorted(hold_status.items())),
        "summary_at_end": services.summary(db, now=end),
        "popular_last_30_days": services.popular(db, now=end, days=30, limit=5),
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", "sqlite:///./libraryhub.db"))
    parser.add_argument("--reset", action="store_true", help="drop and recreate all tables first")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--password", default=DEMO_PASSWORD, help="password for every seeded account")
    parser.add_argument("--facts", type=Path, help="write simulation facts as JSON to this path")
    args = parser.parse_args(argv)

    engine = make_engine(args.database_url)
    if not args.reset and inspect(engine).has_table("users"):
        with make_sessionmaker(engine)() as db:
            if db.scalar(select(func.count(User.id))):
                parser.error("database already has users; pass --reset to replace it")
    reset_db(engine)

    # End at today's midnight UTC: the demo server (on the real clock) sees fresh history, and the
    # simulated 09:00-18:00 events fall on real clock hours.
    end = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    with make_sessionmaker(engine)() as db:
        stats = simulate(db, end=end, seed=args.seed, password=args.password)
        facts = build_facts(db, stats, end)
    if args.facts:
        args.facts.parent.mkdir(parents=True, exist_ok=True)
        tmp = args.facts.with_suffix(".tmp")
        tmp.write_text(json.dumps(facts, indent=2) + "\n", encoding="utf-8", newline="\n")
        tmp.replace(args.facts)
    print(f"seeded {facts['books']} books, {facts['users']} users, {facts['loans_total']} loans "
          f"over {SIMULATED_DAYS} days into {args.database_url}")


if __name__ == "__main__":
    main()
