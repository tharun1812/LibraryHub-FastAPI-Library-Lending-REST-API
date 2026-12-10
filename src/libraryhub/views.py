"""Turn ORM objects into response models, adding values derived from `now`."""

from __future__ import annotations

from datetime import datetime

from libraryhub import rules
from libraryhub.models import Hold, Loan
from libraryhub.schemas import BookOut, HoldOut, LoanOut
from libraryhub.services import BookRow


def book_out(row: BookRow) -> BookOut:
    b = row.book
    return BookOut(
        id=b.id,
        isbn=b.isbn,
        title=b.title,
        author=b.author,
        category=b.category,
        published_year=b.published_year,
        description=b.description,
        created_at=b.created_at,
        copies_total=row.copies_total,
        copies_available=row.copies_available,
    )


def loan_out(loan: Loan, now: datetime) -> LoanOut:
    return LoanOut(
        id=loan.id,
        copy_id=loan.copy_id,
        barcode=loan.copy.barcode,
        book_id=loan.copy.book_id,
        book_title=loan.copy.book.title,
        user_id=loan.user_id,
        borrowed_at=loan.borrowed_at,
        due_at=loan.due_at,
        returned_at=loan.returned_at,
        renewals=loan.renewals,
        renewals_left=rules.MAX_RENEWALS - loan.renewals,
        is_overdue=loan.returned_at is None and rules.is_overdue(loan.due_at, now),
    )


def hold_out(hold: Hold, positions: dict[int, int]) -> HoldOut:
    return HoldOut(
        id=hold.id,
        book_id=hold.book_id,
        book_title=hold.book.title,
        user_id=hold.user_id,
        status=hold.status,
        position=positions.get(hold.id),
        created_at=hold.created_at,
        ready_at=hold.ready_at,
        expires_at=hold.expires_at,
        copy_id=hold.copy_id,
        barcode=hold.copy.barcode if hold.copy is not None else None,
    )
