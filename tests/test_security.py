"""Password hashing, JWT handling, settings and the UTC column type."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
import pytest
from sqlalchemy import select
from sqlalchemy.exc import StatementError

from libraryhub.config import Settings
from libraryhub.database import make_sessionmaker
from libraryhub.models import User
from libraryhub.security import TokenError, create_access_token, decode_access_token, hash_password, verify_password
from tests.helpers import FAST_SCRYPT_N, SECRET, T0, fresh_engine


def test_hash_and_verify_round_trip():
    stored = hash_password("s3cret-password", FAST_SCRYPT_N)
    assert stored.startswith(f"scrypt${FAST_SCRYPT_N}$")
    assert verify_password("s3cret-password", stored)
    assert not verify_password("s3cret-passwore", stored)


def test_same_password_gets_a_different_salt_each_time():
    assert hash_password("same", FAST_SCRYPT_N) != hash_password("same", FAST_SCRYPT_N)


@pytest.mark.parametrize("stored", ["", "plain", "bcrypt$1$2$3$aa$bb", "scrypt$x$8$1$zz$yy"])
def test_malformed_hash_never_verifies(stored):
    assert not verify_password("anything", stored)


def _token(now=T0, minutes=60, secret=SECRET):
    return create_access_token(user_id=7, role="member", secret=secret, now=now, minutes=minutes)


def test_token_contains_required_claims():
    claims = decode_access_token(_token(), secret=SECRET, now=T0)
    assert claims["sub"] == "7" and claims["role"] == "member"
    assert claims["exp"] - claims["iat"] == 3600


def test_token_expiry_uses_the_injected_clock():
    token = _token()
    assert decode_access_token(token, secret=SECRET, now=T0 + timedelta(minutes=59, seconds=59))
    with pytest.raises(TokenError):
        decode_access_token(token, secret=SECRET, now=T0 + timedelta(minutes=60))


def test_token_with_wrong_secret_or_tampering_is_rejected():
    token = _token()
    with pytest.raises(TokenError):
        decode_access_token(token, secret="a-different-secret-that-is-long-enough-0123", now=T0)
    header, payload, signature = token.split(".")
    with pytest.raises(TokenError):
        decode_access_token(f"{header}.{payload}.{signature[::-1]}", secret=SECRET, now=T0)


def test_token_missing_a_claim_is_rejected():
    token = jwt.encode({"sub": "1", "exp": int(T0.timestamp()) + 60}, SECRET, algorithm="HS256")
    with pytest.raises(TokenError):
        decode_access_token(token, secret=SECRET, now=T0)


def test_settings_reject_short_secret():
    with pytest.raises(ValueError):
        Settings(secret="too-short")


def test_settings_from_env_warns_and_generates_secret_when_missing(monkeypatch):
    monkeypatch.delenv("LIBRARYHUB_SECRET", raising=False)
    with pytest.warns(RuntimeWarning, match="LIBRARYHUB_SECRET"):
        settings = Settings.from_env()
    assert len(settings.secret) >= 16


def test_utc_column_refuses_naive_and_returns_aware_utc():
    engine = fresh_engine()
    sm = make_sessionmaker(engine)
    with sm() as db:
        db.add(User(email="naive@test.example", full_name="N", password_hash="x", role="member",
                    created_at=datetime(2026, 1, 1)))
        with pytest.raises(StatementError, match="naive datetime"):
            db.commit()
    plus_two = timezone(timedelta(hours=2))
    with sm() as db:
        db.add(User(email="aware@test.example", full_name="A", password_hash="x", role="member",
                    created_at=datetime(2026, 1, 1, 12, tzinfo=plus_two)))
        db.commit()
    with sm() as db:
        stored = db.scalars(select(User)).one().created_at
    engine.dispose()
    assert stored == datetime(2026, 1, 1, 10, tzinfo=timezone.utc) and stored.tzinfo == timezone.utc
