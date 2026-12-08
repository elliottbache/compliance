"""Verify PostgreSQL sequence synchronization without a live server."""

from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table
from sqlalchemy.dialects import postgresql

from scalability.dataset_generator.database import (
    BenchmarkDatabase,
    BenchmarkDatabaseError,
)


@pytest.fixture
def table() -> Table:
    return Table("sites", MetaData(), Column("id", Integer, primary_key=True))


def _connection(*values: object) -> MagicMock:
    connection = MagicMock()
    connection.dialect = postgresql.dialect()
    results = []
    for value in values:
        result = MagicMock()
        result.scalar_one.return_value = value
        results.append(result)
    connection.execute.side_effect = results
    return connection


def test_synchronize_sequence(table: Table) -> None:
    connection = _connection(11, "public.sites_id_seq", 11)
    database = BenchmarkDatabase(connection, frozenset([table]))
    database.synchronize_sequence(table)

    maximum, lookup, update = connection.execute.call_args_list
    assert "max(sites.id)" in str(maximum.args[0]).lower()
    assert "pg_get_serial_sequence" in str(lookup.args[0])
    assert lookup.args[1] == {"table_name": '"public"."sites"', "column_name": "id"}
    assert "setval(CAST(:sequence_name AS regclass), :maximum, true)" in str(
        update.args[0]
    )
    assert update.args[1] == {"sequence_name": "public.sites_id_seq", "maximum": 11}
    connection.begin.assert_called_once()


def test_empty_table_is_unchanged(table: Table) -> None:
    connection = _connection(None)
    BenchmarkDatabase(connection, frozenset([table])).synchronize_sequence(table)
    connection.execute.assert_called_once()


def test_missing_owned_sequence(table: Table) -> None:
    connection = _connection(11, None)
    database = BenchmarkDatabase(connection, frozenset([table]))
    with pytest.raises(BenchmarkDatabaseError, match="No owned sequence"):
        database.synchronize_sequence(table)
    assert connection.execute.call_count == 2


def test_unselected_table(table: Table) -> None:
    connection = _connection()
    database = BenchmarkDatabase(connection, frozenset())
    with pytest.raises(BenchmarkDatabaseError, match="not selected"):
        database.synchronize_sequence(table)
    connection.execute.assert_not_called()


@pytest.mark.parametrize("composite", [False, True])
def test_noninteger_or_composite_key(composite: bool) -> None:
    columns: list[Column[Any]] = [Column("nif", String, primary_key=True)]
    if composite:
        columns.append(Column("id", Integer, primary_key=True))
    table = Table("example", MetaData(), *columns)
    connection = _connection()
    database = BenchmarkDatabase(connection, frozenset([table]))
    with pytest.raises(BenchmarkDatabaseError, match="single integer primary key"):
        database.synchronize_sequence(table)
    connection.execute.assert_not_called()


def test_nonpositive_maximum(table: Table) -> None:
    connection = _connection(0)
    database = BenchmarkDatabase(connection, frozenset([table]))
    with pytest.raises(BenchmarkDatabaseError, match="positive generated"):
        database.synchronize_sequence(table)
    connection.execute.assert_called_once()
