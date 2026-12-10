"""SQLAlchemy models.

Key invariants are enforced by the database itself (check constraints and partial
unique indexes), so a bug in the service layer or a race between two requests
cannot produce, for example, two open loans on one copy.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from libraryhub.database import Base, UTCDateTime

ROLES = ("member", "librarian", "admin")
STAFF_ROLES = ("librarian", "admin")
COPY_STATUSES = ("available", "on_loan", "held", "maintenance", "lost")
HOLD_STATUSES = ("waiting", "ready", "fulfilled", "cancelled", "expired")
LIVE_HOLD_STATUSES = ("waiting", "ready")


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
        CheckConstraint(_one_of("role", ROLES), name="ck_users_role"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    full_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="member")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())

    @property
    def is_staff(self) -> bool:
        return self.role in STAFF_ROLES


class Book(Base):
    __tablename__ = "books"
    __table_args__ = (
        CheckConstraint("length(isbn) = 13", name="ck_books_isbn13"),
        CheckConstraint("published_year BETWEEN 1450 AND 2100", name="ck_books_year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    isbn: Mapped[str] = mapped_column(String(13), unique=True)
    title: Mapped[str] = mapped_column(String(300), index=True)
    author: Mapped[str] = mapped_column(String(200), index=True)
    category: Mapped[str] = mapped_column(String(60), index=True)
    published_year: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())

    copies: Mapped[list[Copy]] = relationship(back_populates="book", order_by="Copy.id")


class Copy(Base):
    __tablename__ = "copies"
    __table_args__ = (CheckConstraint(_one_of("status", COPY_STATUSES), name="ck_copies_status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    barcode: Mapped[str] = mapped_column(String(16), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="available")

    book: Mapped[Book] = relationship(back_populates="copies")


class Loan(Base):
    __tablename__ = "loans"
    __table_args__ = (
        CheckConstraint("renewals BETWEEN 0 AND 2", name="ck_loans_renewals"),
        CheckConstraint("due_at > borrowed_at", name="ck_loans_due_after_borrow"),
        CheckConstraint(
            "returned_at IS NULL OR returned_at >= borrowed_at", name="ck_loans_return_after_borrow"
        ),
        # A copy can be out to only one borrower at a time.
        Index(
            "uq_loans_one_open_per_copy",
            "copy_id",
            unique=True,
            sqlite_where=text("returned_at IS NULL"),
            postgresql_where=text("returned_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    copy_id: Mapped[int] = mapped_column(ForeignKey("copies.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    borrowed_at: Mapped[datetime] = mapped_column(UTCDateTime())
    due_at: Mapped[datetime] = mapped_column(UTCDateTime())
    returned_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    renewals: Mapped[int] = mapped_column(Integer, default=0)

    copy: Mapped[Copy] = relationship()
    user: Mapped[User] = relationship()


class Fine(Base):
    __tablename__ = "fines"
    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="ck_fines_amount_positive"),
        CheckConstraint("days_overdue > 0", name="ck_fines_days_positive"),
        CheckConstraint("paid_at IS NULL OR waived_at IS NULL", name="ck_fines_paid_xor_waived"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    loan_id: Mapped[int] = mapped_column(ForeignKey("loans.id"), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    days_overdue: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    waived_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    loan: Mapped[Loan] = relationship()

    @property
    def status(self) -> str:
        if self.paid_at is not None:
            return "paid"
        if self.waived_at is not None:
            return "waived"
        return "unpaid"


class Hold(Base):
    __tablename__ = "holds"
    __table_args__ = (
        CheckConstraint(_one_of("status", HOLD_STATUSES), name="ck_holds_status"),
        CheckConstraint(
            "status <> 'ready' OR (copy_id IS NOT NULL AND ready_at IS NOT NULL AND expires_at IS NOT NULL)",
            name="ck_holds_ready_has_copy",
        ),
        CheckConstraint("status <> 'waiting' OR copy_id IS NULL", name="ck_holds_waiting_no_copy"),
        # One live hold per member per book.
        Index(
            "uq_holds_one_live_per_member_book",
            "user_id",
            "book_id",
            unique=True,
            sqlite_where=text("status IN ('waiting', 'ready')"),
            postgresql_where=text("status IN ('waiting', 'ready')"),
        ),
        # A held copy is reserved for exactly one member.
        Index(
            "uq_holds_one_ready_per_copy",
            "copy_id",
            unique=True,
            sqlite_where=text("status = 'ready'"),
            postgresql_where=text("status = 'ready'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="waiting")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    ready_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    copy_id: Mapped[int | None] = mapped_column(ForeignKey("copies.id"), nullable=True)

    book: Mapped[Book] = relationship()
    copy: Mapped[Copy | None] = relationship()
