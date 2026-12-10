"""Loans, holds and fines."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from libraryhub import services
from libraryhub.deps import DB, CurrentUser, Member, Now, Staff
from libraryhub.schemas import BookRef, FineOut, HoldOut, LoanOut, Page, ReturnOut
from libraryhub.views import hold_out, loan_out

router = APIRouter()

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
UserFilter = Annotated[int | None, Query(description="Staff only; ignored for members")]


# ---------------------------------------------------------------- loans


@router.post("/loans", response_model=LoanOut, status_code=201, tags=["loans"], summary="Borrow a book")
def borrow(body: BookRef, member: Member, db: DB, now: Now) -> LoanOut:
    """Lends your reserved copy if you have a ready hold, otherwise the first available copy."""
    return loan_out(services.borrow(db, user=member, book_id=body.book_id, now=now), now)


@router.get("/loans", response_model=Page[LoanOut], tags=["loans"], summary="List loans (own; staff see all)")
def list_loans(
    user: CurrentUser,
    db: DB,
    now: Now,
    status: Literal["active", "overdue", "returned"] | None = None,
    user_id: UserFilter = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[LoanOut]:
    loans, total = services.list_loans(db, actor=user, now=now, status=status, user_id=user_id,
                                       limit=limit, offset=offset)
    return Page[LoanOut](items=[loan_out(x, now) for x in loans], total=total, limit=limit, offset=offset)


@router.get("/loans/{loan_id}", response_model=LoanOut, tags=["loans"], summary="Get one loan")
def get_loan(loan_id: int, user: CurrentUser, db: DB, now: Now) -> LoanOut:
    return loan_out(services.get_loan(db, actor=user, loan_id=loan_id), now)


@router.post("/loans/{loan_id}/renew", response_model=LoanOut, tags=["loans"], summary="Renew a loan")
def renew(loan_id: int, user: CurrentUser, db: DB, now: Now) -> LoanOut:
    return loan_out(services.renew(db, actor=user, loan_id=loan_id, now=now), now)


@router.post("/loans/{loan_id}/return", response_model=ReturnOut, tags=["loans"], summary="Return a loan")
def return_loan(loan_id: int, user: CurrentUser, db: DB, now: Now) -> ReturnOut:
    """Members return their own loans; staff can check in any loan. A late return creates a fine for the borrower."""
    loan, fine = services.return_loan(db, actor=user, loan_id=loan_id, now=now)
    return ReturnOut(loan=loan_out(loan, now), fine=FineOut.model_validate(fine) if fine else None)


# ---------------------------------------------------------------- holds


@router.post("/holds", response_model=HoldOut, status_code=201, tags=["holds"], summary="Join the queue for a book")
def place_hold(body: BookRef, member: Member, db: DB, now: Now) -> HoldOut:
    """Allowed only when the book has copies and none is on the shelf."""
    hold = services.place_hold(db, user=member, book_id=body.book_id, now=now)
    return hold_out(hold, services.hold_positions(db, [hold]))


@router.get("/holds", response_model=Page[HoldOut], tags=["holds"], summary="List holds (own; staff see all)")
def list_holds(
    user: CurrentUser,
    db: DB,
    now: Now,
    status: Literal["waiting", "ready", "fulfilled", "cancelled", "expired"] | None = None,
    user_id: UserFilter = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[HoldOut]:
    holds, total = services.list_holds(db, actor=user, now=now, status=status, user_id=user_id,
                                       limit=limit, offset=offset)
    positions = services.hold_positions(db, holds)
    return Page[HoldOut](items=[hold_out(h, positions) for h in holds], total=total, limit=limit, offset=offset)


@router.delete("/holds/{hold_id}", response_model=HoldOut, tags=["holds"], summary="Cancel a hold")
def cancel_hold(hold_id: int, user: CurrentUser, db: DB, now: Now) -> HoldOut:
    """Cancelling a ready hold passes its copy to the next member in the queue."""
    return hold_out(services.cancel_hold(db, actor=user, hold_id=hold_id, now=now), {})


# ---------------------------------------------------------------- fines


@router.get("/fines", response_model=Page[FineOut], tags=["fines"], summary="List fines (own; staff see all)")
def list_fines(
    user: CurrentUser,
    db: DB,
    status: Literal["unpaid", "paid", "waived"] | None = None,
    user_id: UserFilter = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[FineOut]:
    fines, total = services.list_fines(db, actor=user, status=status, user_id=user_id, limit=limit, offset=offset)
    return Page[FineOut](items=[FineOut.model_validate(f) for f in fines], total=total, limit=limit, offset=offset)


@router.post("/fines/{fine_id}/pay", response_model=FineOut, tags=["fines"], summary="Record a payment")
def pay_fine(fine_id: int, user: CurrentUser, db: DB, now: Now) -> FineOut:
    """No real payment provider: this only records that the fine was paid."""
    return FineOut.model_validate(services.pay_fine(db, actor=user, fine_id=fine_id, now=now))


@router.post("/fines/{fine_id}/waive", response_model=FineOut, tags=["fines"], summary="Waive a fine (staff)")
def waive_fine(fine_id: int, staff: Staff, db: DB, now: Now) -> FineOut:
    return FineOut.model_validate(services.waive_fine(db, actor=staff, fine_id=fine_id, now=now))
