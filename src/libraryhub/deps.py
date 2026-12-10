"""FastAPI dependencies: database session, clock, current user and role guards."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from libraryhub.models import STAFF_ROLES, User
from libraryhub.security import TokenError, decode_access_token

# auto_error=False lets us return our own 401 message for a missing token.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)


def get_db(request: Request) -> Iterator[Session]:
    db = request.app.state.sessionmaker()
    try:
        yield db
    finally:
        db.close()


def get_now(request: Request) -> datetime:
    return request.app.state.clock()


DB = Annotated[Session, Depends(get_db)]
Now = Annotated[datetime, Depends(get_now)]


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"})


def get_current_user(
    request: Request, db: DB, now: Now, token: Annotated[str | None, Depends(oauth2_scheme)]
) -> User:
    """Resolve the bearer token to an active user.

    The role is read from the database, not the token, so a role change or a
    deactivation takes effect immediately instead of when the token expires.
    """
    if not token:
        raise _unauthorized("not authenticated")
    try:
        claims = decode_access_token(token, secret=request.app.state.settings.secret, now=now)
        user_id = int(claims["sub"])
    except (TokenError, ValueError):
        raise _unauthorized("invalid or expired token") from None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized("invalid or expired token")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_member(user: CurrentUser) -> User:
    if user.role != "member":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only members can borrow or place holds")
    return user


def require_staff(user: CurrentUser) -> User:
    if user.role not in STAFF_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "librarian or admin role required")
    return user


def require_admin(user: CurrentUser) -> User:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "admin role required")
    return user


Member = Annotated[User, Depends(require_member)]
Staff = Annotated[User, Depends(require_staff)]
Admin = Annotated[User, Depends(require_admin)]
