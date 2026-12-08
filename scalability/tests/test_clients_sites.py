"""Client/site generation tests; use application table definitions."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import Table, create_engine, func, select, text

from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.database import BenchmarkDatabase
from scalability.dataset_generator.generators import clients_sites as gen


@pytest.fixture
def config() -> GeneratorConfig:
    path = Path(__file__).resolve().parents[1] / "configs" / "development.yaml"
    return load_config(path).model_copy(update={"batch_size": 3})


def _generated(
    config: GeneratorConfig,
) -> tuple[MagicMock, dict[str, int | float | None]]:
    writer = MagicMock()
    writer.insert_batch.side_effect = lambda table, rows: len(rows)
    with patch.object(gen, "open_benchmark_database") as open_database:
        open_database.return_value.__enter__.return_value = writer
        statistics = gen.generate_clients_sites(config)
    return writer, statistics


def _rows(writer: MagicMock, name: str) -> list[dict[str, Any]]:
    return [
        row
        for call in writer.insert_batch.call_args_list
        if call.args[0].name == name
        for row in call.args[1]
    ]


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        (1, "B00000018"),
        (2, "B00000026"),
        (3, "B00000034"),
        (9_999_999, "B99999997"),
    ],
)
def test_nif_examples(number: int, expected: str) -> None:
    assert gen.client_nif(number) == expected


@pytest.mark.parametrize("number", [0, -1, 10_000_000])
def test_invalid_nif_number(number: int) -> None:
    with pytest.raises(ValueError, match="Client number"):
        gen.client_nif(number)


def test_nif_uniqueness_and_checksum() -> None:
    values = {gen.client_nif(i) for i in range(1, 10_001)}
    assert len(values) == 10_000
    for nif in values:
        digits = [int(c) for c in nif[1:8]]
        doubled = [2 * d for d in digits[::2]]
        checksum = (
            sum(digits[1::2]) + sum(v - 9 if v > 9 else v for v in doubled)
        ) % 10
        assert (checksum + int(nif[-1])) % 10 == 0


def test_generation_order_counts_and_batches(config: GeneratorConfig) -> None:
    from compliance.db.models import Site

    writer, stats = _generated(config)
    calls = writer.insert_batch.call_args_list
    assert all(0 < len(call.args[1]) <= config.batch_size for call in calls)
    names = [call.args[0].name for call in calls]
    assert names == sorted(names)  # all clients before sites
    assert len(_rows(writer, "clients")) == config.counts.clients
    assert len(_rows(writer, "sites")) == config.counts.sites
    assert stats["parents"] == config.counts.clients
    assert stats["children"] == config.counts.sites
    writer.synchronize_sequence.assert_called_once_with(Site.__table__)
    assert writer.method_calls[-1][0] == "synchronize_sequence"


def test_relationships_and_archive_state(config: GeneratorConfig) -> None:
    writer, stats = _generated(config)
    clients = _rows(writer, "clients")
    sites = _rows(writer, "sites")
    client_nifs = {row["nif"] for row in clients}
    cardinalities = Counter(row["nif"] for row in sites)
    assert set(cardinalities) == client_nifs
    assert all(1 <= count <= 10 for count in cardinalities.values())
    assert min(cardinalities.values()) == stats["minimum"]
    assert max(cardinalities.values()) == stats["maximum"]
    assert len({row["company_name"] for row in clients}) == len(clients)
    assert [row["id"] for row in sites] == list(range(1, len(sites) + 1))
    addresses = {
        (
            row["city"],
            row["postal_code"],
            row["street"],
            row["street_number"],
            row["suite"],
        )
        for row in sites
    }
    assert len(addresses) == len(sites)
    reference = datetime.combine(config.reference_date, datetime.min.time(), tzinfo=UTC)
    for rows in (clients, sites):
        for i, row in enumerate(rows, 1):
            archived = i <= len(rows) // 10
            assert row["archived_at"] == (reference if archived else None)
            assert row["archive_reason"] == (gen.ARCHIVE_REASON if archived else None)


def test_reproducibility(config: GeneratorConfig) -> None:
    first, first_stats = _generated(config)
    second, second_stats = _generated(config)
    assert first_stats == second_stats
    for name in ("clients", "sites"):
        assert _rows(first, name) == _rows(second, name)


def test_infeasible_distribution_fails_before_database(config: GeneratorConfig) -> None:
    config = config.model_copy(
        update={"counts": config.counts.model_copy(update={"sites": 20})}
    )
    with (
        patch.object(gen, "open_benchmark_database") as open_database,
        pytest.raises(ValueError, match="sites_per_client"),
    ):
        gen.generate_clients_sites(config)
    open_database.assert_not_called()


def test_nif_capacity_fails_before_database(config: GeneratorConfig) -> None:
    config = config.model_copy(
        update={"counts": config.counts.model_copy(update={"clients": 10_000_000})}
    )
    with (
        patch.object(gen, "open_benchmark_database") as open_database,
        pytest.raises(ValueError, match="NIF capacity"),
    ):
        gen.generate_clients_sites(config)
    open_database.assert_not_called()


def test_failed_insert_prevents_sequence_update(config: GeneratorConfig) -> None:
    writer = MagicMock()
    writer.insert_batch.side_effect = RuntimeError("write failed")
    with (
        patch.object(gen, "open_benchmark_database") as open_database,
        pytest.raises(RuntimeError, match="write failed"),
    ):
        open_database.return_value.__enter__.return_value = writer
        gen.generate_clients_sites(config)
    writer.synchronize_sequence.assert_not_called()


def test_empty_entity_group(config: GeneratorConfig) -> None:
    counts = {name: 0 for name in type(config.counts).model_fields}
    counts["users"] = 1
    empty = config.model_copy(
        update={"counts": type(config.counts).model_validate(counts)}
    )
    writer, stats = _generated(empty)
    writer.insert_batch.assert_not_called()
    writer.synchronize_sequence.assert_not_called()
    assert stats["parents"] == stats["children"] == 0


def test_persisted_records_and_foreign_keys(config: GeneratorConfig) -> None:
    # Exercise SQLAlchemy insertion using only the two actual application tables.
    # SQLite cannot verify PostgreSQL sequence or migration behavior.
    from compliance.db.models import Client, Site

    clients = Client.__table__
    sites = Site.__table__
    engine = create_engine("sqlite://")
    try:
        with engine.connect() as connection:
            connection.execute(text("PRAGMA foreign_keys=ON"))
            connection.commit()
            clients.metadata.create_all(connection, tables=[clients, sites])
            connection.commit()

            @contextmanager
            def local_writer(tables: list[Table]) -> Iterator[BenchmarkDatabase]:
                assert tables == [clients, sites]
                writer = BenchmarkDatabase(connection, frozenset(tables))
                with patch.object(writer, "synchronize_sequence") as sync:
                    yield writer
                    sync.assert_called_once_with(sites)

            with patch.object(gen, "open_benchmark_database", local_writer):
                gen.generate_clients_sites(config)

            assert (
                connection.scalar(select(func.count()).select_from(clients))
                == config.counts.clients
            )
            assert (
                connection.scalar(select(func.count()).select_from(sites))
                == config.counts.sites
            )
            assert (
                connection.scalar(select(func.count()).select_from(sites.join(clients)))
                == config.counts.sites
            )
            for table, count in (
                (clients, config.counts.clients),
                (sites, config.counts.sites),
            ):
                archived = (
                    select(func.count())
                    .select_from(table)
                    .where(table.c.archived_at.is_not(None))
                )
                assert connection.scalar(archived) == count // 10
    finally:
        engine.dispose()
