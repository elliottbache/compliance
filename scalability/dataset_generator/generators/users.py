"""Generate synthetic users with the prescribed role distribution."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import UTC, datetime, time
from itertools import batched
from typing import TYPE_CHECKING, Any

from scalability.dataset_generator.config import GeneratorConfig
from scalability.dataset_generator.database import open_benchmark_database

if TYPE_CHECKING:
    from compliance.db.models import Role

logger = logging.getLogger(__name__)

# Public, synthetic benchmark credential; never use for real accounts.
TEST_PASSWORD = "benchmark_user_password"  # noqa: S105


def role_counts(config: GeneratorConfig) -> dict[Role, int]:
    """Allocate one admin and split remaining non-inspectors 3:1."""
    from compliance.db.models import Role

    remaining = config.counts.users - config.counts.inspectors - 1
    # Round to the nearest integer, with ties rounded up.
    reviewers = (3 * remaining + 2) // 4
    return {
        Role.ADMIN: 1,
        Role.INSPECTOR: config.counts.inspectors,
        Role.REVIEWER: reviewers,
        Role.VIEWER: remaining - reviewers,
    }


def _retention_start(config: GeneratorConfig) -> datetime:
    reference = config.reference_date
    year = reference.year - 7
    # February 29 becomes February 28 in a non-leap target year.
    day = 28 if (reference.month, reference.day) == (2, 29) else reference.day
    start = reference.replace(year=year, day=day)
    return datetime.combine(start, time.min, tzinfo=UTC)


ROLE_NAMES = {
    "admin": "Administrador",
    "inspector": "Inspector",
    "reviewer": "Revisor",
    "viewer": "Usuario de consulta",
}


def _user_rows(config: GeneratorConfig, password_hash: str) -> Iterator[dict[str, Any]]:
    created_at = _retention_start(config)
    user_id = 0
    for role, count in role_counts(config).items():
        for _ in range(count):
            user_id += 1
            yield {
                "id": user_id,
                "email": f"user{user_id:07d}@example.com",
                "hashed_password": password_hash,
                "full_name": f"{ROLE_NAMES[role.value]} {user_id:07d}",
                "role": role,
                "is_active": True,
                "created_at": created_at,
            }


def generate_users(config: GeneratorConfig) -> dict[str, int]:
    """Populate the empty users table and return counts by role."""
    from compliance.auth.authentication import _hash_password
    from compliance.db.models import User

    # Validate date before writing; generate one salted hash per dataset.
    _retention_start(config)
    counts = role_counts(config)
    expected = config.counts.users
    with open_benchmark_database([User.__table__]) as database:
        password_hash = _hash_password(TEST_PASSWORD)
        inserted = 0
        for batch in batched(_user_rows(config, password_hash), config.batch_size):
            inserted += database.insert_batch(User.__table__, list(batch))
            logger.info("users: %s/%s inserted", inserted, expected)
        if inserted != expected:
            raise RuntimeError(f"users: inserted {inserted}, expected {expected}")
        database.synchronize_sequence(User.__table__)
    return {role.value: count for role, count in counts.items()}
