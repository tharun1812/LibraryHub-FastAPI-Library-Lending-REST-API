"""Pure business rules: no database, no clock, so every rule is trivially unit-testable."""

from __future__ import annotations

import math
from datetime import datetime, timedelta

LOAN_PERIOD = timedelta(days=14)
RENEWAL_PERIOD = timedelta(days=14)
MAX_RENEWALS = 2
MAX_OPEN_LOANS = 5
FINE_PER_DAY_CENTS = 25
FINE_CAP_CENTS = 1000
FINE_BLOCK_CENTS = 500
HOLD_READY_PERIOD = timedelta(days=3)


def due_date(borrowed_at: datetime) -> datetime:
    return borrowed_at + LOAN_PERIOD


def renewed_due_date(due_at: datetime) -> datetime:
    """Renewal extends from the current due date, so renewing early never loses days."""
    return due_at + RENEWAL_PERIOD


def is_overdue(due_at: datetime, now: datetime) -> bool:
    return now > due_at


def days_overdue(due_at: datetime, returned_at: datetime) -> int:
    """Count every started day after the due moment: one second late is one day late."""
    late = returned_at - due_at
    if late <= timedelta(0):
        return 0
    return math.ceil(late / timedelta(days=1))


def fine_cents(days: int) -> int:
    return min(days * FINE_PER_DAY_CENTS, FINE_CAP_CENTS) if days > 0 else 0


def borrow_refusal(
    *, open_loans: int, has_overdue: bool, unpaid_fines_cents: int, has_same_book: bool
) -> str | None:
    """Return why a member may not borrow, or None. Order matters: the most actionable reason first."""
    if has_overdue:
        return "you have an overdue loan; return it before borrowing"
    if unpaid_fines_cents >= FINE_BLOCK_CENTS:
        return f"unpaid fines of {unpaid_fines_cents} cents block borrowing (limit {FINE_BLOCK_CENTS})"
    if has_same_book:
        return "you already have a copy of this book on loan"
    if open_loans >= MAX_OPEN_LOANS:
        return f"you already have the maximum of {MAX_OPEN_LOANS} open loans"
    return None


def renewal_refusal(*, overdue: bool, renewals: int, others_waiting: bool) -> str | None:
    if overdue:
        return "overdue loans cannot be renewed"
    if renewals >= MAX_RENEWALS:
        return f"renewal limit of {MAX_RENEWALS} reached"
    if others_waiting:
        return "other members are waiting for this book"
    return None


def _digits(raw: str) -> str:
    return raw.replace("-", "").replace(" ", "").upper()


def isbn13_check_digit(first12: str) -> str:
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(first12))
    return str((10 - total % 10) % 10)


def is_valid_isbn10(raw: str) -> bool:
    s = _digits(raw)
    if len(s) != 10 or not s[:9].isdigit() or not (s[9].isdigit() or s[9] == "X"):
        return False
    values = [int(c) for c in s[:9]] + [10 if s[9] == "X" else int(s[9])]
    return sum((10 - i) * v for i, v in enumerate(values)) % 11 == 0


def is_valid_isbn13(raw: str) -> bool:
    s = _digits(raw)
    return len(s) == 13 and s.isdigit() and isbn13_check_digit(s[:12]) == s[12]


def normalize_isbn(raw: str) -> str:
    """Accept ISBN-10 or ISBN-13 (hyphens/spaces allowed) and return the ISBN-13 form.

    Storing one canonical form makes the unique constraint meaningful: the same book
    entered as ISBN-10 and as ISBN-13 is detected as a duplicate.
    """
    s = _digits(raw)
    if len(s) == 13:
        if not is_valid_isbn13(s):
            raise ValueError("invalid ISBN-13 checksum or characters")
        return s
    if len(s) == 10:
        if not is_valid_isbn10(s):
            raise ValueError("invalid ISBN-10 checksum or characters")
        first12 = "978" + s[:9]
        return first12 + isbn13_check_digit(first12)
    raise ValueError("ISBN must have 10 or 13 digits")
