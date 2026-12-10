"""Request and response models.

Input models forbid unknown fields, so a client cannot, for example, smuggle a
`role` into the registration body.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from libraryhub.rules import normalize_isbn

T = TypeVar("T")
Role = Literal["member", "librarian", "admin"]
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------- auth & users


class RegisterIn(StrictInput):
    email: str = Field(max_length=254, examples=["reader@example.com"])
    full_name: str = Field(min_length=1, max_length=100, examples=["Ada Reader"])
    password: str = Field(min_length=8, max_length=128, examples=["correct horse battery"])

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        if not _EMAIL.match(value):
            raise ValueError("not a valid email address")
        return value.lower()


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Token lifetime in seconds")


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    role: Role
    is_active: bool
    created_at: datetime


class UserUpdate(StrictInput):
    role: Role | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> "UserUpdate":
        if self.role is None and self.is_active is None:
            raise ValueError("provide role and/or is_active")
        return self


# ---------------------------------------------------------------- books & copies


class BookIn(StrictInput):
    isbn: str = Field(description="ISBN-10 or ISBN-13, hyphens allowed; stored as ISBN-13",
                      examples=["0-306-40615-2"])
    title: str = Field(min_length=1, max_length=300)
    author: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=60)
    published_year: int = Field(ge=1450, le=2100)
    description: str = Field(default="", max_length=2000)

    @field_validator("isbn")
    @classmethod
    def _isbn(cls, value: str) -> str:
        return normalize_isbn(value)


class BookOut(BaseModel):
    id: int
    isbn: str
    title: str
    author: str
    category: str
    published_year: int
    description: str
    created_at: datetime
    copies_total: int
    copies_available: int


class CopyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    book_id: int
    barcode: str
    status: Literal["available", "on_loan", "held", "maintenance", "lost"]


class CopyStatusIn(StrictInput):
    status: Literal["available", "maintenance", "lost"] = Field(
        description="on_loan and held are set only by lending, never by hand"
    )


# ---------------------------------------------------------------- lending


class BookRef(StrictInput):
    book_id: int = Field(gt=0)


class LoanOut(BaseModel):
    id: int
    copy_id: int
    barcode: str
    book_id: int
    book_title: str
    user_id: int
    borrowed_at: datetime
    due_at: datetime
    returned_at: datetime | None
    renewals: int
    renewals_left: int
    is_overdue: bool


class FineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    loan_id: int
    user_id: int
    amount_cents: int
    days_overdue: int
    status: Literal["unpaid", "paid", "waived"]
    created_at: datetime
    paid_at: datetime | None
    waived_at: datetime | None


class ReturnOut(BaseModel):
    loan: LoanOut
    fine: FineOut | None


class HoldOut(BaseModel):
    id: int
    book_id: int
    book_title: str
    user_id: int
    status: Literal["waiting", "ready", "fulfilled", "cancelled", "expired"]
    position: int | None = Field(description="Place in the queue for waiting holds (1 = next)")
    created_at: datetime
    ready_at: datetime | None
    expires_at: datetime | None
    copy_id: int | None
    barcode: str | None


# ---------------------------------------------------------------- reports


class SummaryOut(BaseModel):
    books: int
    copies: dict[str, int]
    users: dict[str, int]
    loans_total: int
    loans_active: int
    loans_overdue: int
    holds_waiting: int
    holds_ready: int
    fines_unpaid_cents: int
    fines_paid_cents: int
    fines_waived_cents: int


class PopularItem(BaseModel):
    book_id: int
    title: str
    author: str
    loans: int


class PopularOut(BaseModel):
    days: int
    items: list[PopularItem]


class HealthOut(BaseModel):
    status: Literal["ok"]
    database: Literal["ok"]
