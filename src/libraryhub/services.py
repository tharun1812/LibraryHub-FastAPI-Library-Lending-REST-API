"""Service layer: every state change goes through here.

Each function takes the current time as `now` instead of reading a clock, so the
seed script can replay weeks of history and tests can jump through time freely.
Mutating functions commit; on a refusal they raise before changing anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Select, delete, exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from libraryhub import rules
from libraryhub.errors import Conflict, NotFound
from libraryhub.models import COPY_STATUSES, LIVE_HOLD_STATUSES, ROLES, Book, Copy, Fine, Hold, Loan, User
from libraryhub.security import hash_password, verify_password

# ---------------------------------------------------------------- helpers


def escape_like(term: str) -> str:
    """Escape LIKE wildcards so a search for '50%' matches the literal text."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _contains(column, term: str):
    return column.ilike(f"%{escape_like(term)}%", escape="\\")


def _page(db: Session, stmt: Select, limit: int, offset: int) -> tuple[list, int]:
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    return list(db.scalars(stmt.limit(limit).offset(offset))), total


# ---------------------------------------------------------------- users


def register_user(db: Session, *, email: str, full_name: str, password: str, now: datetime, scrypt_n: int) -> User:
    email = email.strip().lower()
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise Conflict("an account with this email already exists")
    user = User(
        email=email,
        full_name=full_name.strip(),
        password_hash=hash_password(password, scrypt_n),
        role="member",
        is_active=True,
        created_at=now,
    )
    db.add(user)
    db.commit()
    return user


def authenticate(db: Session, *, email: str, password: str, dummy_hash: str) -> User | None:
    """Return the user for valid credentials, else None.

    An unknown email still runs one scrypt verification against a dummy hash so
    the response time does not reveal which emails are registered.
    """
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        verify_password(password, dummy_hash)
        return None
    if not verify_password(password, user.password_hash) or not user.is_active:
        return None
    return user


def list_users(db: Session, *, q: str | None, role: str | None, limit: int, offset: int) -> tuple[list[User], int]:
    stmt = select(User).order_by(User.id)
    if q:
        stmt = stmt.where(or_(_contains(User.email, q), _contains(User.full_name, q)))
    if role:
        stmt = stmt.where(User.role == role)
    return _page(db, stmt, limit, offset)


def update_user(
    db: Session, *, actor: User, user_id: int, role: str | None, is_active: bool | None, now: datetime
) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("user not found")
    if user.id == actor.id:
        raise Conflict("admins cannot change their own role or status")
    if role is not None:
        if role not in ROLES:
            raise Conflict(f"unknown role {role!r}")
        user.role = role
    if is_active is not None:
        user.is_active = is_active
    if not user.is_active or user.role != "member":
        # Only active members can borrow, so anyone else's reservations would block copies for nothing.
        live = select(Hold).where(Hold.user_id == user.id, Hold.status.in_(LIVE_HOLD_STATUSES)).order_by(Hold.id)
        for hold in db.scalars(live).all():
            _cancel(db, hold, now)
    db.commit()
    return user


# ---------------------------------------------------------------- books & copies


@dataclass(frozen=True)
class BookRow:
    book: Book
    copies_total: int
    copies_available: int


def _copy_counts():
    total = select(func.count(Copy.id)).where(Copy.book_id == Book.id).correlate(Book).scalar_subquery()
    available = (
        select(func.count(Copy.id))
        .where(Copy.book_id == Book.id, Copy.status == "available")
        .correlate(Book)
        .scalar_subquery()
    )
    return total, available


SORT_COLUMNS = {
    "title": lambda: func.lower(Book.title),
    "author": lambda: func.lower(Book.author),
    "year": lambda: Book.published_year,
    "newest": lambda: Book.created_at,
}


def list_books(
    db: Session,
    *,
    q: str | None = None,
    category: str | None = None,
    author: str | None = None,
    available_only: bool = False,
    sort: str = "title",
    order: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[BookRow], int]:
    total_sq, available_sq = _copy_counts()
    stmt = select(Book, total_sq, available_sq)
    if q:
        isbn_term = q.replace("-", "").replace(" ", "")
        stmt = stmt.where(
            or_(_contains(Book.title, q), _contains(Book.author, q), _contains(Book.isbn, isbn_term or q))
        )
    if category:
        stmt = stmt.where(func.lower(Book.category) == category.strip().lower())
    if author:
        stmt = stmt.where(_contains(Book.author, author))
    if available_only:
        stmt = stmt.where(available_sq > 0)
    # "newest" reads naturally as newest-first, the other sorts as A-Z / oldest-first.
    direction = order or ("desc" if sort == "newest" else "asc")
    column = SORT_COLUMNS[sort]()
    key = column.desc() if direction == "desc" else column.asc()
    tie = Book.id.desc() if direction == "desc" else Book.id.asc()
    stmt = stmt.order_by(key, tie)

    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = db.execute(stmt.limit(limit).offset(offset)).all()
    return [BookRow(book, t or 0, a or 0) for book, t, a in rows], total


def get_book_row(db: Session, book_id: int) -> BookRow:
    total_sq, available_sq = _copy_counts()
    row = db.execute(select(Book, total_sq, available_sq).where(Book.id == book_id)).first()
    if row is None:
        raise NotFound("book not found")
    return BookRow(row[0], row[1] or 0, row[2] or 0)


def _require_book(db: Session, book_id: int) -> Book:
    book = db.get(Book, book_id)
    if book is None:
        raise NotFound("book not found")
    return book


def _check_isbn_free(db: Session, isbn: str, book_id: int | None = None) -> None:
    stmt = select(Book.id).where(Book.isbn == isbn)
    if book_id is not None:
        stmt = stmt.where(Book.id != book_id)
    if db.scalar(stmt) is not None:
        raise Conflict("a book with this ISBN already exists")


def create_book(db: Session, *, data: dict, now: datetime) -> Book:
    _check_isbn_free(db, data["isbn"])
    book = Book(**data, created_at=now)
    db.add(book)
    db.commit()
    return book


def update_book(db: Session, *, book_id: int, data: dict) -> Book:
    book = _require_book(db, book_id)
    _check_isbn_free(db, data["isbn"], book_id)
    for key, value in data.items():
        setattr(book, key, value)
    db.commit()
    return book


def delete_book(db: Session, *, book_id: int) -> None:
    """Delete a book with its copies and holds, unless it has lending history worth keeping."""
    book = _require_book(db, book_id)
    copy_ids = select(Copy.id).where(Copy.book_id == book.id)
    if db.scalar(select(exists().where(Loan.copy_id.in_(copy_ids)))):
        raise Conflict("books that have been lent cannot be deleted; mark copies as lost instead")
    db.execute(delete(Hold).where(Hold.book_id == book.id))
    db.execute(delete(Copy).where(Copy.book_id == book.id))
    db.delete(book)
    db.commit()


def list_copies(db: Session, *, book_id: int) -> list[Copy]:
    _require_book(db, book_id)
    return list(db.scalars(select(Copy).where(Copy.book_id == book_id).order_by(Copy.id)))


def add_copy(db: Session, *, book_id: int, now: datetime) -> Copy:
    book = _require_book(db, book_id)
    number = (db.scalar(select(func.count(Copy.id)).where(Copy.book_id == book.id)) or 0) + 1
    if number > 999:
        raise Conflict("barcode space for this book is exhausted (999 copies)")
    copy = Copy(book_id=book.id, barcode=f"LH-{book.id:05d}-{number:03d}", status="available")
    db.add(copy)
    _assign_copy(db, copy, now)
    db.commit()
    return copy


def set_copy_status(db: Session, *, copy_id: int, status: str, now: datetime) -> Copy:
    copy = db.get(Copy, copy_id)
    if copy is None:
        raise NotFound("copy not found")
    if copy.status in ("on_loan", "held"):
        raise Conflict(f"a copy that is {copy.status} cannot be changed by hand")
    if status == copy.status:
        return copy
    if status == "available":
        # A repaired or found copy serves the hold queue before it reaches the shelf.
        _assign_copy(db, copy, now)
    else:
        copy.status = status
    db.commit()
    return copy


# ---------------------------------------------------------------- holds


def _first_waiting_hold(db: Session, book_id: int) -> Hold | None:
    return db.scalars(
        select(Hold).where(Hold.book_id == book_id, Hold.status == "waiting").order_by(Hold.created_at, Hold.id).limit(1)
    ).first()


def _assign_copy(db: Session, copy: Copy, at: datetime) -> None:
    """Give a copy that just became free to the first waiting member, or put it on the shelf."""
    db.flush()
    hold = _first_waiting_hold(db, copy.book_id)
    if hold is None:
        copy.status = "available"
        return
    ready_at = max(at, hold.created_at)
    hold.status = "ready"
    hold.ready_at = ready_at
    hold.expires_at = ready_at + rules.HOLD_READY_PERIOD
    hold.copy_id = copy.id
    copy.status = "held"


def process_expired_holds(db: Session, now: datetime) -> int:
    """Expire ready holds whose pickup window passed and pass their copies on.

    Expiry is lazy (no background worker), so the next member's pickup window is
    started at the moment the previous one expired, not at the moment we notice:
    the queue then behaves exactly as if expiry had been processed on time.
    """
    expired = 0
    while True:
        hold = db.scalars(
            select(Hold)
            .where(Hold.status == "ready", Hold.expires_at <= now)
            .order_by(Hold.expires_at, Hold.id)
            .limit(1)
        ).first()
        if hold is None:
            break
        hold.status = "expired"
        assert hold.copy is not None and hold.expires_at is not None
        _assign_copy(db, hold.copy, hold.expires_at)
        expired += 1
    if expired:
        db.commit()
    return expired


def hold_positions(db: Session, holds: list[Hold]) -> dict[int, int]:
    """Queue position (1 = next in line) for each waiting hold in `holds`."""
    book_ids = {h.book_id for h in holds if h.status == "waiting"}
    if not book_ids:
        return {}
    queue = db.scalars(
        select(Hold)
        .where(Hold.book_id.in_(book_ids), Hold.status == "waiting")
        .order_by(Hold.book_id, Hold.created_at, Hold.id)
    )
    positions: dict[int, int] = {}
    counters: dict[int, int] = {}
    for hold in queue:
        counters[hold.book_id] = counters.get(hold.book_id, 0) + 1
        positions[hold.id] = counters[hold.book_id]
    return positions


def place_hold(db: Session, *, user: User, book_id: int, now: datetime) -> Hold:
    process_expired_holds(db, now)
    book = _require_book(db, book_id)
    statuses = list(db.scalars(select(Copy.status).where(Copy.book_id == book.id)))
    if not [s for s in statuses if s != "lost"]:
        raise Conflict("this book has no copies that could be reserved")
    if "available" in statuses:
        raise Conflict("a copy is available now; borrow it instead of placing a hold")
    if _user_has_book(db, user.id, book.id):
        raise Conflict("you already have a copy of this book on loan")
    live = select(Hold.id).where(
        Hold.user_id == user.id, Hold.book_id == book.id, Hold.status.in_(LIVE_HOLD_STATUSES)
    )
    if db.scalar(live) is not None:
        raise Conflict("you already have an active hold on this book")
    hold = Hold(book_id=book.id, user_id=user.id, status="waiting", created_at=now)
    db.add(hold)
    db.commit()
    return hold


def get_hold(db: Session, *, actor: User, hold_id: int) -> Hold:
    hold = db.get(Hold, hold_id)
    if hold is None or (not actor.is_staff and hold.user_id != actor.id):
        raise NotFound("hold not found")
    return hold


def _cancel(db: Session, hold: Hold, now: datetime) -> None:
    was_ready = hold.status == "ready"
    hold.status = "cancelled"
    if was_ready:
        assert hold.copy is not None
        _assign_copy(db, hold.copy, now)


def cancel_hold(db: Session, *, actor: User, hold_id: int, now: datetime) -> Hold:
    process_expired_holds(db, now)
    hold = get_hold(db, actor=actor, hold_id=hold_id)
    if hold.status not in LIVE_HOLD_STATUSES:
        raise Conflict(f"hold is already {hold.status}")
    _cancel(db, hold, now)
    db.commit()
    return hold


def list_holds(
    db: Session,
    *,
    actor: User,
    now: datetime,
    status: str | None = None,
    user_id: int | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Hold], int]:
    process_expired_holds(db, now)
    stmt = select(Hold).options(selectinload(Hold.book), selectinload(Hold.copy)).order_by(Hold.id.desc())
    if not actor.is_staff:
        stmt = stmt.where(Hold.user_id == actor.id)
    elif user_id is not None:
        stmt = stmt.where(Hold.user_id == user_id)
    if status:
        stmt = stmt.where(Hold.status == status)
    return _page(db, stmt, limit, offset)


# ---------------------------------------------------------------- loans


def _user_has_book(db: Session, user_id: int, book_id: int) -> bool:
    stmt = (
        select(Loan.id)
        .join(Copy, Loan.copy_id == Copy.id)
        .where(Loan.user_id == user_id, Loan.returned_at.is_(None), Copy.book_id == book_id)
    )
    return db.scalar(stmt) is not None


def unpaid_fines_cents(db: Session, user_id: int) -> int:
    stmt = select(func.coalesce(func.sum(Fine.amount_cents), 0)).where(
        Fine.user_id == user_id, Fine.paid_at.is_(None), Fine.waived_at.is_(None)
    )
    return int(db.scalar(stmt) or 0)


def borrow(db: Session, *, user: User, book_id: int, now: datetime) -> Loan:
    """Lend a copy of a book: the member's reserved copy if they have one, else the first shelf copy."""
    process_expired_holds(db, now)
    book = _require_book(db, book_id)
    open_loans = list(db.scalars(select(Loan).where(Loan.user_id == user.id, Loan.returned_at.is_(None))))
    reason = rules.borrow_refusal(
        open_loans=len(open_loans),
        has_overdue=any(rules.is_overdue(loan.due_at, now) for loan in open_loans),
        unpaid_fines_cents=unpaid_fines_cents(db, user.id),
        has_same_book=any(loan.copy.book_id == book.id for loan in open_loans),
    )
    if reason:
        raise Conflict(reason)

    hold = db.scalars(
        select(Hold).where(Hold.user_id == user.id, Hold.book_id == book.id, Hold.status == "ready")
    ).first()
    if hold is not None:
        assert hold.copy is not None
        copy = hold.copy
        hold.status = "fulfilled"
    else:
        copy = db.scalars(
            select(Copy).where(Copy.book_id == book.id, Copy.status == "available").order_by(Copy.id).limit(1)
        ).first()
        if copy is None:
            raise Conflict("no copy of this book is available; you can place a hold")
    copy.status = "on_loan"
    loan = Loan(copy=copy, user_id=user.id, borrowed_at=now, due_at=rules.due_date(now), renewals=0)
    db.add(loan)
    db.commit()
    return loan


def get_loan(db: Session, *, actor: User, loan_id: int) -> Loan:
    """Members only see their own loans; someone else's loan is reported as missing, not forbidden."""
    loan = db.get(Loan, loan_id)
    if loan is None or (not actor.is_staff and loan.user_id != actor.id):
        raise NotFound("loan not found")
    return loan


def renew(db: Session, *, actor: User, loan_id: int, now: datetime) -> Loan:
    loan = get_loan(db, actor=actor, loan_id=loan_id)
    if loan.returned_at is not None:
        raise Conflict("this loan has already been returned")
    waiting = db.scalar(
        select(exists().where(Hold.book_id == loan.copy.book_id, Hold.status == "waiting"))
    )
    reason = rules.renewal_refusal(
        overdue=rules.is_overdue(loan.due_at, now), renewals=loan.renewals, others_waiting=bool(waiting)
    )
    if reason:
        raise Conflict(reason)
    loan.due_at = rules.renewed_due_date(loan.due_at)
    loan.renewals += 1
    db.commit()
    return loan


def return_loan(db: Session, *, actor: User, loan_id: int, now: datetime) -> tuple[Loan, Fine | None]:
    """Close a loan; a late return creates a fine for the borrower even when staff check it in."""
    loan = get_loan(db, actor=actor, loan_id=loan_id)
    if loan.returned_at is not None:
        raise Conflict("this loan has already been returned")
    loan.returned_at = now
    fine = None
    days = rules.days_overdue(loan.due_at, now)
    if days:
        fine = Fine(
            loan_id=loan.id,
            user_id=loan.user_id,
            amount_cents=rules.fine_cents(days),
            days_overdue=days,
            created_at=now,
        )
        db.add(fine)
    _assign_copy(db, loan.copy, now)
    db.commit()
    return loan, fine


LOAN_STATUSES = ("active", "overdue", "returned")


def list_loans(
    db: Session,
    *,
    actor: User,
    now: datetime,
    status: str | None = None,
    user_id: int | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Loan], int]:
    stmt = select(Loan).options(selectinload(Loan.copy).selectinload(Copy.book)).order_by(
        Loan.borrowed_at.desc(), Loan.id.desc()
    )
    if not actor.is_staff:
        stmt = stmt.where(Loan.user_id == actor.id)
    elif user_id is not None:
        stmt = stmt.where(Loan.user_id == user_id)
    if status == "active":
        stmt = stmt.where(Loan.returned_at.is_(None))
    elif status == "overdue":
        stmt = stmt.where(Loan.returned_at.is_(None), Loan.due_at < now)
    elif status == "returned":
        stmt = stmt.where(Loan.returned_at.is_not(None))
    return _page(db, stmt, limit, offset)


# ---------------------------------------------------------------- fines


def get_fine(db: Session, *, actor: User, fine_id: int) -> Fine:
    fine = db.get(Fine, fine_id)
    if fine is None or (not actor.is_staff and fine.user_id != actor.id):
        raise NotFound("fine not found")
    return fine


def _settle(fine: Fine) -> None:
    if fine.status != "unpaid":
        raise Conflict(f"fine is already {fine.status}")


def pay_fine(db: Session, *, actor: User, fine_id: int, now: datetime) -> Fine:
    fine = get_fine(db, actor=actor, fine_id=fine_id)
    _settle(fine)
    fine.paid_at = now
    db.commit()
    return fine


def waive_fine(db: Session, *, actor: User, fine_id: int, now: datetime) -> Fine:
    fine = get_fine(db, actor=actor, fine_id=fine_id)
    _settle(fine)
    fine.waived_at = now
    db.commit()
    return fine


FINE_STATUSES = ("unpaid", "paid", "waived")


def list_fines(
    db: Session,
    *,
    actor: User,
    status: str | None = None,
    user_id: int | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Fine], int]:
    stmt = select(Fine).order_by(Fine.id.desc())
    if not actor.is_staff:
        stmt = stmt.where(Fine.user_id == actor.id)
    elif user_id is not None:
        stmt = stmt.where(Fine.user_id == user_id)
    if status == "unpaid":
        stmt = stmt.where(Fine.paid_at.is_(None), Fine.waived_at.is_(None))
    elif status == "paid":
        stmt = stmt.where(Fine.paid_at.is_not(None))
    elif status == "waived":
        stmt = stmt.where(Fine.waived_at.is_not(None))
    return _page(db, stmt, limit, offset)


# ---------------------------------------------------------------- reports


def summary(db: Session, *, now: datetime) -> dict:
    def grouped(column, model) -> dict[str, int]:
        return {key: count for key, count in db.execute(select(column, func.count(model.id)).group_by(column))}

    def fine_sum(*conditions) -> int:
        return int(db.scalar(select(func.coalesce(func.sum(Fine.amount_cents), 0)).where(*conditions)) or 0)

    def count(model, *conditions) -> int:
        return int(db.scalar(select(func.count(model.id)).where(*conditions)) or 0)

    copies = grouped(Copy.status, Copy)
    users = grouped(User.role, User)
    return {
        "books": count(Book),
        "copies": {status: copies.get(status, 0) for status in COPY_STATUSES},
        "users": {role: users.get(role, 0) for role in ROLES},
        "loans_total": count(Loan),
        "loans_active": count(Loan, Loan.returned_at.is_(None)),
        "loans_overdue": count(Loan, Loan.returned_at.is_(None), Loan.due_at < now),
        "holds_waiting": count(Hold, Hold.status == "waiting"),
        "holds_ready": count(Hold, Hold.status == "ready"),
        "fines_unpaid_cents": fine_sum(Fine.paid_at.is_(None), Fine.waived_at.is_(None)),
        "fines_paid_cents": fine_sum(Fine.paid_at.is_not(None)),
        "fines_waived_cents": fine_sum(Fine.waived_at.is_not(None)),
    }


def popular(db: Session, *, now: datetime, days: int, limit: int) -> list[dict]:
    """Books ranked by loans started in the last `days` days (ties broken by title)."""
    since = now - timedelta(days=days)
    loans = func.count(Loan.id).label("loans")
    stmt = (
        select(Book.id, Book.title, Book.author, loans)
        .join(Copy, Copy.book_id == Book.id)
        .join(Loan, Loan.copy_id == Copy.id)
        .where(Loan.borrowed_at >= since, Loan.borrowed_at <= now)
        .group_by(Book.id, Book.title, Book.author)
        .order_by(loans.desc(), Book.title, Book.id)
        .limit(limit)
    )
    return [{"book_id": i, "title": t, "author": a, "loans": n} for i, t, a, n in db.execute(stmt)]
