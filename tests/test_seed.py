"""The seed simulation is deterministic and leaves a consistent database."""

from __future__ import annotations

import random
from datetime import timedelta

from libraryhub import seed
from libraryhub.database import make_sessionmaker
from libraryhub.rules import is_valid_isbn13
from tests.helpers import FAST_SCRYPT_N, T0, check_invariants, fresh_engine


def _run(end):
    engine = fresh_engine()
    with make_sessionmaker(engine)() as db:
        stats = seed.simulate(db, end=end, scrypt_n=FAST_SCRYPT_N)
        check_invariants(db)
        facts = seed.build_facts(db, stats, end)
    engine.dispose()
    return facts


def test_seed_is_deterministic_and_independent_of_the_end_date():
    first = _run(T0)
    assert first == _run(T0 + timedelta(days=123, hours=5))
    assert first["books"] == 35 and first["users"] == 12
    assert first["loans_total"] == first["summary_at_end"]["loans_total"] > 50
    assert first["actions"]["borrow"] > 0 and first["actions"]["return"] > 0


def test_generated_isbns_are_valid_and_unique():
    rng = random.Random(0)
    isbns = [seed.generated_isbn(rng) for _ in range(500)]
    assert all(is_valid_isbn13(i) and i.startswith("9798") for i in isbns)
    assert len(set(isbns)) == len(isbns)
