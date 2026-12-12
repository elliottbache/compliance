"""Unit checks and local transaction tests for the benchmark batch writer."""

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, create_engine, select
from sqlalchemy.exc import IntegrityError

from scalability.dataset_generator import database as db

TEST_DATABASE_NAME = "compliance_benchmark"

VALID_URL = (
    "postgresql+psycopg2://compliance_benchmark:test-only@"
    f"127.0.0.1:5433/{TEST_DATABASE_NAME}"
)


@pytest.fixture
def table() -> Table:
    return Table("example", MetaData(), Column("id", Integer, primary_key=True))


def test_no_fallback_to_application_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(db.DATABASE_ENV, raising=False)
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    with pytest.raises(db.BenchmarkDatabaseError, match="explicitly set"):
        db._get_database_url()


def test_valid_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(db.DATABASE_ENV, VALID_URL)
    assert db._get_database_url().database == TEST_DATABASE_NAME


@pytest.mark.parametrize(
    "url",
    [
        "not-a-url",
        "sqlite:///test.db",
        VALID_URL.replace("postgresql+psycopg2", "postgresql"),
        VALID_URL.replace(":5433", ":5432"),
        VALID_URL.replace("127.0.0.1", "example.invalid"),
        VALID_URL.replace("/compliance_benchmark", "/compliance"),
        VALID_URL.replace("//compliance_benchmark:", "//postgres:"),
        VALID_URL.replace(":test-only", ""),
        VALID_URL + "?host=example.invalid",
    ],
)
def test_unsafe_urls_rejected(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(db.DATABASE_ENV, url)
    with pytest.raises(db.BenchmarkDatabaseError):
        db._get_database_url()


@pytest.fixture
def verified_row() -> list[object]:
    return [
        TEST_DATABASE_NAME,
        db.DATABASE_USER,
        "public",
        db.DATABASE_MARKER,
        False,
    ]


def test_verified_target(verified_row: list[object]) -> None:
    connection = MagicMock()
    connection.execute.return_value.one.return_value = verified_row
    db._verify_target(connection)


@pytest.mark.parametrize(
    ("index", "value"),
    [(0, "production"), (1, "postgres"), (2, "private"), (3, None), (4, True)],
)
def test_wrong_target_rejected(
    verified_row: list[object], index: int, value: object
) -> None:
    verified_row[index] = value
    connection = MagicMock()
    connection.execute.return_value.one.return_value = verified_row
    with pytest.raises(db.BenchmarkDatabaseError, match="designated benchmark"):
        db._verify_target(connection)


@pytest.mark.parametrize(
    ("expected", "actual", "valid"),
    [
        (["head"], ["head"], True),
        (["head"], [], False),
        (["head"], ["old"], False),
        ([], [], False),
        (["a", "b"], ["b", "a"], True),
    ],
)
def test_migration_heads(expected: list[str], actual: list[str], valid: bool) -> None:
    with (
        patch.object(db, "ScriptDirectory") as scripts,
        patch.object(db, "MigrationContext") as migration,
    ):
        scripts.return_value.get_heads.return_value = expected
        migration.configure.return_value.get_current_heads.return_value = actual
        if valid:
            db._verify_migrations(MagicMock())
        else:
            with pytest.raises(db.BenchmarkDatabaseError, match="migration heads"):
                db._verify_migrations(MagicMock())


def test_empty_tables(table: Table) -> None:
    connection = MagicMock()
    connection.execute.return_value.first.return_value = None
    with patch.object(db, "inspect") as inspect:
        inspect.return_value.has_table.return_value = True
        db._verify_empty_tables(connection, frozenset([table]))
        inspect.return_value.has_table.assert_called_once_with(
            table.name, schema="public"
        )


def test_missing_table(table: Table) -> None:
    with patch.object(db, "inspect") as inspect:
        inspect.return_value.has_table.return_value = False
        with pytest.raises(db.BenchmarkDatabaseError, match="Missing benchmark table"):
            db._verify_empty_tables(MagicMock(), frozenset([table]))


def test_nonempty_table(table: Table) -> None:
    connection = MagicMock()
    connection.execute.return_value.first.return_value = (1,)
    with patch.object(db, "inspect") as inspect:
        inspect.return_value.has_table.return_value = True
        with pytest.raises(db.BenchmarkDatabaseError, match="not empty"):
            db._verify_empty_tables(connection, frozenset([table]))


def test_wrong_schema() -> None:
    table = Table("example", MetaData(), schema="private")

    with (
        patch.object(db, "inspect"),
        pytest.raises(db.BenchmarkDatabaseError, match="public-schema"),
    ):
        db._verify_empty_tables(MagicMock(), frozenset([table]))


def test_no_tables_selected() -> None:
    with (
        patch.object(db, "create_engine") as create,
        pytest.raises(db.BenchmarkDatabaseError, match="at least one"),
        db.open_benchmark_database([]),
    ):
        pytest.fail("Unsafe writer exposed")
        create.assert_not_called()


@pytest.mark.parametrize(
    "failed_check", ["_verify_target", "_verify_migrations", "_verify_empty_tables"]
)
def test_preflight_failure_never_exposes_writer(
    failed_check: str, table: Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(db.DATABASE_ENV, VALID_URL)
    with (
        patch.object(db, "create_engine") as create,
        patch.object(db, "_verify_target") as target,
        patch.object(db, "_verify_migrations") as migrations,
        patch.object(db, "_verify_empty_tables") as empty,
    ):
        checks = {
            "_verify_target": target,
            "_verify_migrations": migrations,
            "_verify_empty_tables": empty,
        }
        checks[failed_check].side_effect = db.BenchmarkDatabaseError("preflight failed")
        with (
            pytest.raises(db.BenchmarkDatabaseError, match="preflight failed"),
            db.open_benchmark_database([table]),
        ):
            pytest.fail("Unsafe writer exposed")
        create.return_value.dispose.assert_called_once()
        for name in list(checks)[list(checks).index(failed_check) + 1 :]:
            checks[name].assert_not_called()


def test_preflight_uses_writer_connection(
    table: Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(db.DATABASE_ENV, VALID_URL)
    with (
        patch.object(db, "create_engine") as create,
        patch.object(db, "_verify_target") as target,
        patch.object(db, "_verify_migrations") as migrations,
        patch.object(db, "_verify_empty_tables") as empty,
    ):
        engine = create.return_value
        connection = engine.connect.return_value.__enter__.return_value
        with db.open_benchmark_database([table]) as writer:
            target.assert_called_once_with(connection)
            migrations.assert_called_once_with(connection)
            empty.assert_called_once_with(connection, frozenset([table]))
            assert writer.insert_batch(table, [{"id": 1}]) == 1
            connection.execute.assert_called_once()
        engine.dispose.assert_called_once()


def test_transaction_commit_and_rollback(table: Table) -> None:
    # SQLite checks actual transaction semantics without a live PostgreSQL server.
    # The public open_benchmark_database() entry point never accepts SQLite.
    engine = create_engine("sqlite://")
    try:
        table.metadata.create_all(engine)
        with engine.connect() as connection:
            writer = db.BenchmarkDatabase(connection, frozenset([table]))
            assert writer.insert_batch(table, [{"id": 1}, {"id": 2}]) == 2
            with pytest.raises(IntegrityError):
                writer.insert_batch(table, [{"id": 3}, {"id": 1}])
            with connection.begin():
                assert connection.execute(
                    select(table.c.id).order_by(table.c.id)
                ).scalars().all() == [1, 2]
    finally:
        engine.dispose()


def test_empty_batch_and_unselected_table(table: Table) -> None:
    connection = MagicMock()
    writer = db.BenchmarkDatabase(connection, frozenset([table]))
    assert writer.insert_batch(table, []) == 0
    other = Table("other", MetaData(), Column("id", Integer, primary_key=True))
    with pytest.raises(db.BenchmarkDatabaseError, match="not selected"):
        writer.insert_batch(other, [{"id": 1}])
    connection.begin.assert_not_called()
    connection.execute.assert_not_called()


@pytest.mark.parametrize("name", [None, ""])
def test_missing_database_name(
    name: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    if name is None:
        monkeypatch.delenv("BENCHMARK_DB", raising=False)
    else:
        monkeypatch.setenv("BENCHMARK_DB", name)

    monkeypatch.setenv(db.DATABASE_ENV, VALID_URL)

    with pytest.raises(db.BenchmarkDatabaseError, match="BENCHMARK_DB"):
        db._get_database_url()


def test_configurable_database_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = "alternative_benchmark"
    monkeypatch.setenv("BENCHMARK_DB", name)
    monkeypatch.setenv(
        db.DATABASE_ENV,
        f"{VALID_URL.rsplit('/', 1)[0]}/{name}",
    )

    assert db._get_database_url().database == name
