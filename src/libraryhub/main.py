"""Application factory.

The app is built by `create_app(settings, clock)` rather than at import time, so
tests get an isolated database and a controllable clock per test. Run it with:
    uvicorn --factory libraryhub.main:create_app
"""

from __future__ import annotations

from fastapi import FastAPI

from libraryhub import __version__
from libraryhub.config import Settings
from libraryhub.database import init_db, make_engine, make_sessionmaker
from libraryhub.errors import install_error_handlers
from libraryhub.routers import auth, books, lending, reports
from libraryhub.security import Clock, hash_password, utc_now

DESCRIPTION = """
Library inventory and lending API (portfolio project).

* **Roles**: `member` (default at signup) borrows and reserves; `librarian` manages the catalogue,
  copies and fines; `admin` can also change roles.
* **Auth**: log in at `/auth/login` with the OAuth2 password form (username = email) and send
  `Authorization: Bearer <token>`.
* **Errors** are always `{"detail": "..."}`; validation errors add an `errors` list of `{field, message}`.
"""

TAGS = [
    {"name": "auth", "description": "Registration and login."},
    {"name": "users", "description": "Accounts and roles."},
    {"name": "catalogue", "description": "Books and physical copies."},
    {"name": "loans", "description": "Borrowing, renewing and returning."},
    {"name": "holds", "description": "First-come, first-served reservation queue."},
    {"name": "fines", "description": "Late-return fines in integer cents."},
    {"name": "reports", "description": "Staff dashboards."},
    {"name": "meta", "description": "Service health."},
]


def create_app(settings: Settings | None = None, clock: Clock | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = make_engine(settings.database_url)
    init_db(engine)

    app = FastAPI(title="LibraryHub", version=__version__, description=DESCRIPTION, openapi_tags=TAGS)
    app.state.settings = settings
    app.state.clock = clock or utc_now
    app.state.engine = engine
    app.state.sessionmaker = make_sessionmaker(engine)
    # Unknown emails are verified against this hash so login timing does not leak which accounts exist.
    app.state.dummy_hash = hash_password("not-a-real-password", settings.scrypt_n)

    install_error_handlers(app)
    for module in (auth, books, lending, reports):
        app.include_router(module.router)
    return app
