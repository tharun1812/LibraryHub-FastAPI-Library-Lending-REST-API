"""Pure business rules: dates, fines, refusals and ISBN handling."""

from __future__ import annotations

import random
from datetime import timedelta

import pytest

from libraryhub import rules
from tests.helpers import T0


def test_due_date_is_fourteen_days_after_borrowing():
    assert rules.due_date(T0) == T0 + timedelta(days=14)


def test_renewal_extends_from_current_due_date():
    due = T0 + timedelta(days=14)
    assert rules.renewed_due_date(due) == T0 + timedelta(days=28)


@pytest.mark.parametrize(
    ("late", "expected"),
    [
        (timedelta(days=-3), 0),
        (timedelta(0), 0),
        (timedelta(seconds=1), 1),
        (timedelta(days=1), 1),
        (timedelta(days=1, seconds=1), 2),
        (timedelta(days=6, hours=23), 7),
    ],
)
def test_days_overdue_counts_every_started_day(late, expected):
    due = T0 + timedelta(days=14)
    assert rules.days_overdue(due, due + late) == expected


def test_is_overdue_only_after_the_due_moment():
    assert not rules.is_overdue(T0, T0)
    assert rules.is_overdue(T0, T0 + timedelta(microseconds=1))


@pytest.mark.parametrize(("days", "cents"), [(0, 0), (1, 25), (19, 475), (20, 500), (39, 975), (40, 1000), (400, 1000)])
def test_fine_is_25_cents_per_day_capped_at_ten_dollars(days, cents):
    assert rules.fine_cents(days) == cents


def test_borrow_refusal_reasons_in_priority_order():
    ok = dict(open_loans=0, has_overdue=False, unpaid_fines_cents=0, has_same_book=False)
    assert rules.borrow_refusal(**ok) is None
    assert "overdue" in rules.borrow_refusal(**ok | {"has_overdue": True, "unpaid_fines_cents": 999})
    assert "fines" in rules.borrow_refusal(**ok | {"unpaid_fines_cents": 500})
    assert rules.borrow_refusal(**ok | {"unpaid_fines_cents": 499}) is None
    assert "already" in rules.borrow_refusal(**ok | {"has_same_book": True})
    assert "maximum" in rules.borrow_refusal(**ok | {"open_loans": 5})
    assert rules.borrow_refusal(**ok | {"open_loans": 4}) is None


def test_renewal_refusal_reasons():
    assert rules.renewal_refusal(overdue=False, renewals=0, others_waiting=False) is None
    assert "overdue" in rules.renewal_refusal(overdue=True, renewals=0, others_waiting=False)
    assert "limit" in rules.renewal_refusal(overdue=False, renewals=2, others_waiting=False)
    assert "waiting" in rules.renewal_refusal(overdue=False, renewals=1, others_waiting=True)


@pytest.mark.parametrize(
    ("raw", "isbn13"),
    [
        ("0-306-40615-2", "9780306406157"),
        ("0306406152", "9780306406157"),
        ("0-8044-2957-X", "9780804429573"),
        ("0-8044-2957-x", "9780804429573"),
        ("978-0-306-40615-7", "9780306406157"),
        ("978 0 306 40615 7", "9780306406157"),
    ],
)
def test_normalize_isbn_accepts_10_and_13_forms(raw, isbn13):
    assert rules.normalize_isbn(raw) == isbn13


@pytest.mark.parametrize("raw", ["0-306-40615-3", "978-0-306-40615-8", "12345", "97803064061X7", "abcdefghij", ""])
def test_normalize_isbn_rejects_bad_input(raw):
    with pytest.raises(ValueError):
        rules.normalize_isbn(raw)


def _random_isbn13(rng: random.Random) -> str:
    first12 = "978" + "".join(str(rng.randrange(10)) for _ in range(9))
    return first12 + rules.isbn13_check_digit(first12)


def _random_isbn10(rng: random.Random) -> str:
    first9 = [rng.randrange(10) for _ in range(9)]
    check = (11 - sum((10 - i) * d for i, d in enumerate(first9)) % 11) % 11
    return "".join(map(str, first9)) + ("X" if check == 10 else str(check))


def test_property_any_single_digit_change_breaks_isbn13_checksum():
    rng = random.Random(13)
    for _ in range(200):
        isbn = _random_isbn13(rng)
        assert rules.is_valid_isbn13(isbn)
        for pos in range(13):
            for digit in "0123456789":
                if digit != isbn[pos]:
                    assert not rules.is_valid_isbn13(isbn[:pos] + digit + isbn[pos + 1:])


def test_property_any_single_digit_change_breaks_isbn10_checksum():
    rng = random.Random(10)
    for _ in range(200):
        isbn = _random_isbn10(rng)
        assert rules.is_valid_isbn10(isbn)
        for pos in range(10):
            for digit in "0123456789X" if pos == 9 else "0123456789":
                if digit != isbn[pos]:
                    assert not rules.is_valid_isbn10(isbn[:pos] + digit + isbn[pos + 1:])
