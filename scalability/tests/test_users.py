"""Verify role allocation, user content and batch persistence."""

from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, select

from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.database import BenchmarkDatabase
from scalability.dataset_generator.generators import users as gen

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


@pytest.fixture
def config() -> GeneratorConfig:
    return load_config(CONFIGS / "development.yaml").model_copy(
        update={"batch_size": 3}
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("development", [1, 3, 3, 1]),
        ("medium", [1, 75, 39, 13]),
        ("large", [1, 2000, 1049, 350]),
        ("multinational", [1, 50000, 26249, 8750]),
    ],
)
def test_role_counts(name: str, expected: list[int]) -> None:
    from compliance.db.models import Role

    config = load_config(CONFIGS / f"{name}.yaml")
    counts = gen.role_counts(config)
    assert counts == dict(zip(Role, expected, strict=True))
    assert sum(counts.values()) == config.counts.users


def test_user_rows(config: GeneratorConfig) -> None:
    rows = list(gen._user_rows(config, "test-hash"))
    assert len(rows) == config.counts.users
    assert [row["id"] for row in rows] == list(range(1, len(rows) + 1))
    assert len({row["email"] for row in rows}) == len(rows)
    assert len({row["full_name"] for row in rows}) == len(rows)
    assert Counter(row["role"] for row in rows) == gen.role_counts(config)
    assert all(row["is_active"] for row in rows)
    assert all(row["hashed_password"] == "test-hash" for row in rows)  # noqa: S105
    assert all(row["created_at"] == datetime(2019, 1, 1, tzinfo=UTC) for row in rows)
    assert all(len(row["email"]) <= 80 and len(row["full_name"]) <= 80 for row in rows)
    assert [row["role"].value for row in rows] == [
        "admin",
        "inspector",
        "inspector",
        "inspector",
        "reviewer",
        "reviewer",
        "reviewer",
        "viewer",
    ]


def test_leap_day(config: GeneratorConfig) -> None:
    config = config.model_copy(update={"reference_date": date(2024, 2, 29)})
    assert gen._retention_start(config) == datetime(2017, 2, 28, tzinfo=UTC)


def test_admin_only(config: GeneratorConfig) -> None:
    counts = config.counts.model_copy(update={"users": 1, "inspectors": 0})
    config = config.model_copy(update={"counts": counts})
    assert [row["role"].value for row in gen._user_rows(config, "hash")] == ["admin"]


def test_generate_users(config: GeneratorConfig) -> None:
    from compliance.auth import authentication
    from compliance.db.models import User

    writer = MagicMock()
    writer.insert_batch.side_effect = lambda table, rows: len(rows)
    with (
        patch.object(gen, "open_benchmark_database") as opening,
        patch.object(
            authentication, "_hash_password", return_value="test-hash"
        ) as hash_,
    ):
        opening.return_value.__enter__.return_value = writer
        result = gen.generate_users(config)
    opening.assert_called_once_with([User.__table__])
    hash_.assert_called_once_with(gen.TEST_PASSWORD)
    calls = writer.insert_batch.call_args_list
    assert [len(call.args[1]) for call in calls] == [3, 3, 2]
    assert all(call.args[0] is User.__table__ for call in calls)
    assert all(
        row["hashed_password"] == "test-hash"  # noqa: S105
        for call in calls
        for row in call.args[1]
    )
    assert result == {"admin": 1, "inspector": 3, "reviewer": 3, "viewer": 1}
    writer.synchronize_sequence.assert_called_once_with(User.__table__)
    assert writer.method_calls[-1][0] == "synchronize_sequence"


def test_insert_failure(config: GeneratorConfig) -> None:
    from compliance.auth import authentication

    writer = MagicMock()
    writer.insert_batch.side_effect = RuntimeError("write failed")
    with (
        patch.object(gen, "open_benchmark_database") as opening,
        patch.object(authentication, "_hash_password", return_value="test-hash"),
        pytest.raises(RuntimeError, match="write failed"),
    ):
        opening.return_value.__enter__.return_value = writer
        gen.generate_users(config)
    writer.synchronize_sequence.assert_not_called()


def test_password_and_persistence(config: GeneratorConfig) -> None:
    from compliance.auth.authentication import _verify_password
    from compliance.db.models import User

    table = User.__table__
    engine = create_engine("sqlite://")
    try:
        with engine.connect() as connection:
            table.create(connection)
            connection.commit()
            writer = BenchmarkDatabase(connection, frozenset([table]))
            with (
                patch.object(gen, "open_benchmark_database") as opening,
                patch.object(writer, "synchronize_sequence") as sync,
            ):
                opening.return_value.__enter__.return_value = writer
                gen.generate_users(config)
            sync.assert_called_once_with(table)
            rows = (
                connection.execute(select(table).order_by(table.c.id)).mappings().all()
            )
            assert len(rows) == config.counts.users
            assert Counter(row["role"] for row in rows) == gen.role_counts(config)
            hashes = {row["hashed_password"] for row in rows}
            assert len(hashes) == 1
            hash_ = hashes.pop()
            assert hash_ != gen.TEST_PASSWORD
            assert _verify_password(gen.TEST_PASSWORD, hash_)
            assert not _verify_password("incorrect-password", hash_)
    finally:
        engine.dispose()
