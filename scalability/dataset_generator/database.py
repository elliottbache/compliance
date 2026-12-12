"""Safe, batched writes to the dedicated local benchmark database."""

import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import (
    Connection,
    Integer,
    Select,
    Table,
    create_engine,
    func,
    insert,
    inspect,
    select,
    text,
)
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.pool import NullPool

from scalability.constants import DATABASE_MARKER

DATABASE_ENV = "BENCHMARK_DATABASE_URL"
DATABASE_USER = "compliance_benchmark"
DATABASE_HOST = "127.0.0.1"
DATABASE_PORT = 5433
MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "backend" / "migrations"


class BenchmarkDatabaseError(RuntimeError):
    """The target database does not satisfy a generator safety requirement."""


def _get_database_name() -> str:
    name = os.environ.get("BENCHMARK_DB")
    if not name:
        raise BenchmarkDatabaseError("BENCHMARK_DB must be explicitly set")
    return name


def _get_database_url() -> URL:
    raw_url = os.environ.get(DATABASE_ENV)
    if not raw_url:
        raise BenchmarkDatabaseError(f"{DATABASE_ENV} must be explicitly set")
    try:
        url = make_url(raw_url)
    except (ArgumentError, ValueError):
        raise BenchmarkDatabaseError("Invalid benchmark database URL") from None

    if (
        url.drivername != "postgresql+psycopg2"
        or url.host != DATABASE_HOST
        or url.port != DATABASE_PORT
        or url.database != _get_database_name()
        or url.username != DATABASE_USER
        or not url.password
        or url.query
    ):
        raise BenchmarkDatabaseError(
            "Expected the dedicated local benchmark PostgreSQL endpoint and role, "
            "with a password and no URL query parameters"
        )
    return url


def _verify_target(connection: Connection) -> None:
    """Confirm the connected server's database, role, schema and designation."""
    database, user, schema, marker, privileged = connection.execute(
        text(
            """
            SELECT current_database(), current_user, current_schema(),
                   shobj_description(d.oid, 'pg_database'),
                   r.rolsuper OR r.rolcreaterole OR r.rolcreatedb
                       OR r.rolreplication OR r.rolbypassrls
            FROM pg_database AS d
            JOIN pg_roles AS r ON r.rolname = current_user
            WHERE d.datname = current_database()
            """
        )
    ).one()
    if (
        database != _get_database_name()
        or user != DATABASE_USER
        or schema != "public"
        or marker != DATABASE_MARKER
        or privileged
    ):
        raise BenchmarkDatabaseError(
            "Connected database is not the designated benchmark database "
            "with the restricted generator role and public schema"
        )


def _verify_migrations(connection: Connection) -> None:
    expected_heads = set(ScriptDirectory(str(MIGRATIONS_DIR)).get_heads())
    actual_heads = set(MigrationContext.configure(connection).get_current_heads())
    if not expected_heads or expected_heads != actual_heads:
        raise BenchmarkDatabaseError(
            "Benchmark database is not at the current Alembic migration heads"
        )


def _verify_empty_tables(connection: Connection, tables: frozenset[Table]) -> None:
    inspector = inspect(connection)
    for table in sorted(tables, key=lambda item: item.fullname):
        if table.schema not in (None, "public"):
            raise BenchmarkDatabaseError("Only public-schema tables are supported")
        if not inspector.has_table(table.name, schema="public"):
            raise BenchmarkDatabaseError(f"Missing benchmark table: {table.fullname}")
        # Stop at the first row instead of counting every row in a large table.
        if (
            connection.execute(select(1).select_from(table).limit(1)).first()
            is not None
        ):
            raise BenchmarkDatabaseError(
                f"Benchmark table is not empty: {table.fullname}"
            )


class BenchmarkDatabase:
    """Batch writer; obtain an instance via open_benchmark_database()."""

    def __init__(self, connection: Connection, tables: frozenset[Table]) -> None:
        self._connection = connection
        self._tables = tables

    def insert_batch(self, table: Table, rows: list[dict[str, Any]]) -> int:
        """Commit one batch; return its size only after a successful commit."""
        if table not in self._tables:
            raise BenchmarkDatabaseError(
                f"Table not selected for generation: {table.fullname}"
            )
        if not rows:
            return 0
        with self._connection.begin():
            self._connection.execute(insert(table), rows)
        return len(rows)

    def fetch_rows(self, statement: Select[Any]) -> list[tuple[Any, ...]]:
        """Read a bounded prerequisite result in its own transaction."""
        with self._connection.begin():
            return [tuple(row) for row in self._connection.execute(statement)]

    def synchronize_sequence(self, table: Table) -> None:
        """Set the owned integer-PK sequence to the largest persisted ID.

        Only call after successful insertion, with exclusive database access.
        An empty table is left unchanged. PostgreSQL sequence changes are
        not rolled back with ordinary transactions.
        """
        if table not in self._tables:
            raise BenchmarkDatabaseError(
                f"Table not selected for generation: {table.fullname}"
            )
        keys = list(table.primary_key.columns)
        if len(keys) != 1 or not isinstance(keys[0].type, Integer):
            raise BenchmarkDatabaseError(
                "Sequence synchronization requires a single integer primary key"
            )
        key = keys[0]
        # pg_get_serial_sequence expects a relation name, with any case-sensitive
        # identifiers quoted, and the column name as separate arguments.
        preparer = self._connection.dialect.identifier_preparer
        qualified_name = (
            f'{preparer.quote_identifier("public")}.'
            f"{preparer.quote_identifier(table.name)}"
        )
        with self._connection.begin():
            maximum = self._connection.execute(select(func.max(key))).scalar_one()
            if maximum is None:
                return
            if maximum < 1:
                raise BenchmarkDatabaseError(
                    "Expected positive generated integer identifiers"
                )
            sequence = self._connection.execute(
                text("SELECT pg_get_serial_sequence(:table_name, :column_name)"),
                {"table_name": qualified_name, "column_name": key.name},
            ).scalar_one()
            if sequence is None:
                raise BenchmarkDatabaseError(
                    f"No owned sequence for {table.fullname}.{key.name}"
                )
            self._connection.execute(
                text("SELECT setval(CAST(:sequence_name AS regclass), :maximum, true)"),
                {"sequence_name": sequence, "maximum": maximum},
            ).scalar_one()


@contextmanager
def open_benchmark_database(tables: Iterable[Table]) -> Iterator[BenchmarkDatabase]:
    """Check safety and emptiness before exposing a writer on the same connection.

    The caller must exclusively control the benchmark database during generation.
    Only selected tables must be empty, allowing dependency-ordered modular runs.
    No schema changes or destructive reset operations are performed here.
    """
    selected = frozenset(tables)
    if not selected:
        raise BenchmarkDatabaseError("Select at least one table for generation")
    url = _get_database_url()
    engine = create_engine(
        url,
        poolclass=NullPool,
        hide_parameters=True,
        connect_args={"connect_timeout": 5},
    )
    try:
        with engine.connect() as connection:
            with connection.begin():
                _verify_target(connection)
                _verify_migrations(connection)
                _verify_empty_tables(connection, selected)
            yield BenchmarkDatabase(connection, selected)
    finally:
        engine.dispose()


@contextmanager
def open_benchmark_reader() -> Iterator[Connection]:
    """Open a consistent, read-only snapshot of the designated benchmark DB.

    Generation and file changes must be stopped throughout validation. No
    emptiness requirement applies, and no sequence or schema is modified.
    """
    engine = create_engine(
        _get_database_url(),
        poolclass=NullPool,
        hide_parameters=True,
        connect_args={"connect_timeout": 5},
        isolation_level="REPEATABLE READ",
    )
    try:
        with engine.connect() as connection, connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            _verify_target(connection)
            _verify_migrations(connection)
            yield connection
    finally:
        engine.dispose()
