"""Regression proof for the default per-test database isolation fixture."""

from __future__ import annotations

import pytest

from backend.core.database import SessionLocal, engine
from backend.models.models import User


@pytest.mark.parametrize("iteration", (1, 2))
def test_committed_rows_do_not_leak_between_tests(iteration: int):
    username = "fixture_transaction_rollback_probe"
    with SessionLocal() as db:
        assert db.query(User).filter(User.username == username).first() is None
        db.add(
            User(
                username=username,
                password_hash="fixture-only-hash",
                full_name="Transaction rollback probe",
                email="fixture-rollback@example.test",
                role="operator",
                is_active=True,
            )
        )
        db.commit()

    # The application commit is visible to later sessions inside this test.
    with SessionLocal() as db:
        assert db.query(User).filter(User.username == username).count() == 1

    # The next parametrized invocation must see the same freshly migrated and
    # seeded baseline, never the preceding invocation's committed rows.


@pytest.mark.shared_database
def test_shared_database_marker_is_an_explicit_integration_opt_out():
    with SessionLocal() as db:
        assert db.get_bind() is engine


def test_default_database_fixture_uses_isolated_engine_with_real_transactions():
    with SessionLocal() as db:
        db.query(User.id).first()
        assert db.get_bind() is engine
        assert db.in_transaction()
