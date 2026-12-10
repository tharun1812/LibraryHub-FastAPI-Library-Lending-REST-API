"""Registration, login and user administration."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.security import OAuth2PasswordRequestForm

from libraryhub import services
from libraryhub.deps import DB, Admin, CurrentUser, Now, Staff
from libraryhub.schemas import Page, RegisterIn, Role, TokenOut, UserOut, UserUpdate
from libraryhub.security import create_access_token

router = APIRouter()

BAD_LOGIN = "incorrect email or password"


@router.post("/auth/register", response_model=UserOut, status_code=201, tags=["auth"],
             summary="Create a member account")
def register(body: RegisterIn, request: Request, db: DB, now: Now) -> UserOut:
    """Every new account is a **member**; only an admin can grant staff roles."""
    user = services.register_user(
        db, email=body.email, full_name=body.full_name, password=body.password, now=now,
        scrypt_n=request.app.state.settings.scrypt_n,
    )
    return UserOut.model_validate(user)


@router.post("/auth/login", response_model=TokenOut, tags=["auth"], summary="Exchange email and password for a token")
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], request: Request, db: DB, now: Now) -> TokenOut:
    """OAuth2 password form: send the email as `username`. Unknown emails and wrong passwords get the same 401."""
    settings = request.app.state.settings
    user = services.authenticate(db, email=form.username, password=form.password,
                                 dummy_hash=request.app.state.dummy_hash)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, BAD_LOGIN, headers={"WWW-Authenticate": "Bearer"})
    token = create_access_token(user_id=user.id, role=user.role, secret=settings.secret, now=now,
                                minutes=settings.token_minutes)
    return TokenOut(access_token=token, expires_in=settings.token_minutes * 60)


@router.get("/users/me", response_model=UserOut, tags=["users"], summary="Who am I")
def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.get("/users", response_model=Page[UserOut], tags=["users"], summary="List and search users (staff)")
def list_users(
    _staff: Staff,
    db: DB,
    q: Annotated[str | None, Query(max_length=100, description="Search email and name")] = None,
    role: Role | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[UserOut]:
    users, total = services.list_users(db, q=q, role=role, limit=limit, offset=offset)
    return Page[UserOut](items=[UserOut.model_validate(u) for u in users], total=total, limit=limit, offset=offset)


@router.patch("/users/{user_id}", response_model=UserOut, tags=["users"], summary="Change role or active flag (admin)")
def update_user(user_id: int, body: UserUpdate, admin: Admin, db: DB, now: Now) -> UserOut:
    """Admins cannot change their own account, so the last admin cannot lock everyone out by accident."""
    user = services.update_user(db, actor=admin, user_id=user_id, role=body.role, is_active=body.is_active, now=now)
    return UserOut.model_validate(user)
