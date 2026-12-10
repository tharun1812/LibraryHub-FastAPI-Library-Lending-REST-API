"""Catalogue: books and their physical copies."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response

from libraryhub import services
from libraryhub.deps import DB, CurrentUser, Now, Staff
from libraryhub.schemas import BookIn, BookOut, CopyOut, CopyStatusIn, Page
from libraryhub.views import book_out

router = APIRouter(tags=["catalogue"])


@router.get("/books", response_model=Page[BookOut], summary="Search the catalogue")
def list_books(
    _user: CurrentUser,
    db: DB,
    q: Annotated[str | None, Query(max_length=200, description="Matches title, author or ISBN")] = None,
    category: Annotated[str | None, Query(max_length=60)] = None,
    author: Annotated[str | None, Query(max_length=200)] = None,
    available_only: bool = False,
    sort: Literal["title", "author", "year", "newest"] = "title",
    order: Annotated[Literal["asc", "desc"] | None, Query(description="Default: desc for newest, else asc")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[BookOut]:
    rows, total = services.list_books(
        db, q=q, category=category, author=author, available_only=available_only,
        sort=sort, order=order, limit=limit, offset=offset,
    )
    return Page[BookOut](items=[book_out(r) for r in rows], total=total, limit=limit, offset=offset)


@router.get("/books/{book_id}", response_model=BookOut, summary="Get one book with copy counts")
def get_book(book_id: int, _user: CurrentUser, db: DB) -> BookOut:
    return book_out(services.get_book_row(db, book_id))


@router.post("/books", response_model=BookOut, status_code=201, summary="Add a book (staff)")
def create_book(body: BookIn, _staff: Staff, db: DB, now: Now) -> BookOut:
    book = services.create_book(db, data=body.model_dump(), now=now)
    return book_out(services.get_book_row(db, book.id))


@router.put("/books/{book_id}", response_model=BookOut, summary="Replace a book's details (staff)")
def update_book(book_id: int, body: BookIn, _staff: Staff, db: DB) -> BookOut:
    services.update_book(db, book_id=book_id, data=body.model_dump())
    return book_out(services.get_book_row(db, book_id))


@router.delete("/books/{book_id}", status_code=204, summary="Delete a never-lent book (staff)")
def delete_book(book_id: int, _staff: Staff, db: DB) -> Response:
    """Refused once any copy has been lent, to keep loan and fine history intact."""
    services.delete_book(db, book_id=book_id)
    return Response(status_code=204)


@router.get("/books/{book_id}/copies", response_model=list[CopyOut], summary="List a book's copies (staff)")
def list_copies(book_id: int, _staff: Staff, db: DB) -> list[CopyOut]:
    return [CopyOut.model_validate(c) for c in services.list_copies(db, book_id=book_id)]


@router.post("/books/{book_id}/copies", response_model=CopyOut, status_code=201, summary="Add a copy (staff)")
def add_copy(book_id: int, _staff: Staff, db: DB, now: Now) -> CopyOut:
    """The new copy goes straight to the first waiting hold, if any."""
    return CopyOut.model_validate(services.add_copy(db, book_id=book_id, now=now))


@router.patch("/copies/{copy_id}", response_model=CopyOut, summary="Set a copy's status (staff)")
def set_copy_status(copy_id: int, body: CopyStatusIn, _staff: Staff, db: DB, now: Now) -> CopyOut:
    """Refused while the copy is on loan or held. A copy made available serves the hold queue first."""
    return CopyOut.model_validate(services.set_copy_status(db, copy_id=copy_id, status=body.status, now=now))
