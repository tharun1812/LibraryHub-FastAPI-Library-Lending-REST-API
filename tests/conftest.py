"""Pytest fixtures only; reusable helpers live in tests/helpers.py."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.helpers import Api


@pytest.fixture
def api() -> Iterator[Api]:
    api = Api()
    yield api
    # Release pooled connections; matters when the suite runs against PostgreSQL.
    api.app.state.engine.dispose()


@pytest.fixture
def staff(api: Api) -> dict[str, str]:
    return api.user("librarian@test.example", role="librarian")


@pytest.fixture
def admin(api: Api) -> dict[str, str]:
    return api.user("admin@test.example", role="admin")


@pytest.fixture
def member(api: Api) -> dict[str, str]:
    return api.user("member@test.example")


@pytest.fixture
def member2(api: Api) -> dict[str, str]:
    return api.user("member2@test.example")


@pytest.fixture
def member3(api: Api) -> dict[str, str]:
    return api.user("member3@test.example")
