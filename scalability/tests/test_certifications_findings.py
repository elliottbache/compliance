"""Verify certification/finding generation, dependencies and chronology."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, call, patch

import numpy as np
import pytest
from sqlalchemy import Table, create_engine, func, select, text

from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.database import (
    BenchmarkDatabase,
    BenchmarkDatabaseError,
)
from scalability.dataset_generator.generators import certifications_findings as gen
from scalability.dataset_generator.generators import (
    certifiers,
    clients_sites,
    regulations_rules,
    users,
)
from scalability.dataset_generator.randomness import DatabaseStream, database_rng


@pytest.fixture
def config() -> GeneratorConfig:
    path = Path(__file__).resolve().parents[1] / "configs" / "development.yaml"
    return load_config(path).model_copy(update={"batch_size": 7})


def _writer() -> MagicMock:
    writer = MagicMock()
    writer.insert_batch.side_effect = lambda table, rows: len(rows)
    writer.fetch_rows.side_effect = [
        [(11, 1, 11)],
        [(10, 1, 10)],
        [(2, 1, 2)],
        [(8, 1, 8)],
        [(3, 2, 4)],
        [(3,)],
        [(1, 1, 22, 22), (2, 23, 60, 38)],
    ]
    return writer


def _generate(
    config: GeneratorConfig, writer: MagicMock | None = None
) -> tuple[MagicMock, dict[str, dict[str, int | float | None]]]:
    if writer is None:
        writer = _writer()
    with patch.object(gen, "open_benchmark_database") as open_database:
        open_database.return_value.__enter__.return_value = writer
        stats = gen.generate_certifications_findings(config)
    return writer, stats


def _rows(writer: MagicMock, name: str) -> list[dict[str, Any]]:
    return [
        row
        for c in writer.insert_batch.call_args_list
        if c.args[0].name == name
        for row in c.args[1]
    ]


def test_counts_batches_order_and_sequences(config: GeneratorConfig) -> None:
    from compliance.db.models import Certification, Finding

    writer, stats = _generate(config)
    certs = _rows(writer, "certifications")
    findings = _rows(writer, "findings")
    assert len(certs) == 154
    assert len(findings) == 1540
    assert [r["id"] for r in certs] == list(range(1, 155))
    assert [r["id"] for r in findings] == list(range(1, 1541))
    assert [r["site_id"] for r in certs] == sorted(r["site_id"] for r in certs)
    assert [r["certification_id"] for r in findings] == sorted(
        r["certification_id"] for r in findings
    )
    seen: set[int] = set()
    for c in writer.insert_batch.call_args_list:
        table, rows = c.args
        assert 0 < len(rows) <= config.batch_size
        if table.name == "certifications":
            seen.update(r["id"] for r in rows)
        else:
            assert all(r["certification_id"] in seen for r in rows)
    assert writer.synchronize_sequence.call_args_list == [
        call(Certification.__table__),
        call(Finding.__table__),
    ]
    assert all(c[0] == "synchronize_sequence" for c in writer.method_calls[-2:])
    for parent_ids, parent_count, key in [
        ([r["site_id"] for r in certs], 11, "certifications_per_site"),
        ([r["certification_id"] for r in findings], 154, "findings_per_certification"),
    ]:
        counter = Counter(parent_ids)
        values = [counter[i] for i in range(1, parent_count + 1)]
        assert min(values) == stats[key]["minimum"]
        assert max(values) == stats[key]["maximum"]
        assert sum(values) == stats[key]["children"]


def test_compatible_rules_and_matching_text(config: GeneratorConfig) -> None:
    writer, _ = _generate(config)
    certs = {r["id"]: r for r in _rows(writer, "certifications")}
    for finding in _rows(writer, "findings"):
        parent = certs[finding["certification_id"]]
        rule = finding["rule_id"]
        if parent["regulation_id"] == 1:
            assert 1 <= rule <= 22
        else:
            assert 23 <= rule <= 60
        assert finding["finding"] in gen.FINDING_DESCRIPTIONS[(rule - 1) % 6]
        assert finding["archived_at"] == parent["archived_at"]
        assert finding["archive_reason"] == parent["archive_reason"]
    assert len(gen.FINDING_DESCRIPTIONS) == len(regulations_rules.RULE_DESCRIPTIONS)
    assert all(len(group) == 3 for group in gen.FINDING_DESCRIPTIONS)
    assert (
        len(
            {description for group in gen.FINDING_DESCRIPTIONS for description in group}
        )
        == 18
    )


def test_certifier_pools_and_inspector_assignments(config: GeneratorConfig) -> None:
    rng = database_rng(config.database_seed, DatabaseStream.CERTIFICATIONS)
    pools = gen._certifier_pools(config, rng)
    assert pools.shape == (2, 3)
    assert pools.dtype == np.int32
    assert all(len(set(row)) == 3 for row in pools)
    assert np.all((pools >= 1) & (pools <= 10))
    writer, _ = _generate(config)
    by_regulation: dict[int, set[int]] = {1: set(), 2: set()}
    for cert in _rows(writer, "certifications"):
        assert 2 <= cert["inspector_id"] <= 4
        assert 1 <= cert["certifier_id"] <= 10
        by_regulation[cert["regulation_id"]].add(cert["certifier_id"])
    assert all(len(pool) <= 3 for pool in by_regulation.values())


@pytest.mark.parametrize(
    ("inspection", "is_open", "archived"),
    [
        (date(2019, 1, 1), False, True),
        (date(2019, 12, 31), False, True),
        (date(2020, 1, 1), False, False),
        (date(2025, 12, 17), False, False),
        (date(2025, 12, 18), True, False),
        (date(2025, 12, 31), True, False),
    ],
)
def test_temporal_boundaries(inspection: date, is_open: bool, archived: bool) -> None:
    reference = datetime(2026, 1, 1, tzinfo=UTC)
    state = gen._certification_state(
        inspection, date(2020, 1, 1), reference, np.random.default_rng(42)
    )
    assert (state["result"] is None) == is_open
    assert state["resolution_date"] == (
        None if is_open else inspection + timedelta(days=14)
    )
    assert state["archived_at"] == (reference if archived else None)
    assert (state["archive_reason"] is not None) == archived


def test_temporal_records_and_reproducibility(config: GeneratorConfig) -> None:
    first, first_stats = _generate(config)
    second, second_stats = _generate(config)
    assert first_stats == second_stats
    for table in ("certifications", "findings"):
        assert _rows(first, table) == _rows(second, table)
    for row in _rows(first, "certifications"):
        inspection = row["inspection_date"]
        assert date(2019, 1, 1) <= inspection < config.reference_date
        if row["resolution_date"] is not None:
            assert row["resolution_date"] == inspection + timedelta(days=14)
            assert row["resolution_date"] < config.reference_date
            assert row["result"] in ("Pass", "Fail")


@pytest.mark.parametrize(
    ("index", "invalid"),
    [
        (0, [(11, 2, 12)]),
        (4, [(2, 2, 3)]),
        (5, [(4,)]),
        (6, [(1, 1, 22, 21), (2, 23, 60, 38)]),
        (6, [(1, 1, 22, 22), (2, 23, 59, 37)]),
    ],
)
def test_bad_prerequisites_no_writes(
    config: GeneratorConfig, index: int, invalid: list[tuple[int, ...]]
) -> None:
    writer = _writer()
    valid = list(writer.fetch_rows.side_effect)
    valid[index] = invalid
    writer.fetch_rows.side_effect = valid
    with pytest.raises(BenchmarkDatabaseError):
        _generate(config, writer)
    writer.insert_batch.assert_not_called()
    writer.synchronize_sequence.assert_not_called()


def test_unsupported_mean_fails_before_database(config: GeneratorConfig) -> None:
    config = config.model_copy(
        update={"counts": config.counts.model_copy(update={"findings": 154 * 40})}
    )
    with (
        patch.object(gen, "open_benchmark_database") as db,
        pytest.raises(ValueError, match="findings_per_certification"),
    ):
        gen.generate_certifications_findings(config)
    db.assert_not_called()


@pytest.mark.parametrize("failed_table", ["certifications", "findings"])
def test_insert_failure(config: GeneratorConfig, failed_table: str) -> None:
    writer = _writer()

    def insert(table: Table, rows: list[dict[str, Any]]) -> int:
        if table.name == failed_table:
            raise RuntimeError("write failed")
        return len(rows)

    writer.insert_batch.side_effect = insert
    with pytest.raises(RuntimeError, match="write failed"):
        _generate(config, writer)
    writer.synchronize_sequence.assert_not_called()


def test_persisted_records_and_constraints(config: GeneratorConfig) -> None:
    from compliance.db.models import Base, Certification, Finding, Rule

    engine = create_engine("sqlite://")
    try:
        with engine.connect() as connection:
            connection.execute(text("PRAGMA foreign_keys=ON"))
            connection.commit()
            tables = [
                Base.metadata.tables[name]
                for name in (
                    "clients",
                    "sites",
                    "users",
                    "certifiers",
                    "regulations",
                    "rules",
                    "certifications",
                    "findings",
                )
            ]
            Base.metadata.create_all(connection, tables=tables)
            connection.commit()

            @contextmanager
            def local_writer(selected: list[Table]) -> Iterator[BenchmarkDatabase]:
                writer = BenchmarkDatabase(connection, frozenset(selected))
                with patch.object(writer, "synchronize_sequence"):
                    yield writer

            with (
                patch.object(clients_sites, "open_benchmark_database", local_writer),
                patch.object(users, "open_benchmark_database", local_writer),
                patch.object(certifiers, "open_benchmark_database", local_writer),
                patch.object(
                    regulations_rules, "open_benchmark_database", local_writer
                ),
                patch.object(gen, "open_benchmark_database", local_writer),
                patch(
                    "compliance.auth.authentication._hash_password",
                    return_value="test-hash",
                ),
            ):
                clients_sites.generate_clients_sites(config)
                users.generate_users(config)
                certifiers.generate_certifiers(config)
                regulations_rules.generate_regulations_rules(config)
                gen.generate_certifications_findings(config)
            c, f, r = Certification.__table__, Finding.__table__, Rule.__table__
            assert connection.scalar(select(func.count()).select_from(c)) == 154
            assert connection.scalar(select(func.count()).select_from(f)) == 1540
            assert (
                connection.scalar(
                    select(func.count())
                    .select_from(
                        f.join(c, f.c.certification_id == c.c.id).join(
                            r, f.c.rule_id == r.c.id
                        )
                    )
                    .where(c.c.regulation_id != r.c.regulation_id)
                )
                == 0
            )
    finally:
        engine.dispose()


def test_empty_certifications_and_findings(config: GeneratorConfig) -> None:
    config = config.model_copy(
        update={
            "counts": config.counts.model_copy(
                update={"certifications": 0, "findings": 0}
            )
        }
    )
    writer, stats = _generate(config)
    writer.insert_batch.assert_not_called()
    writer.synchronize_sequence.assert_not_called()
    assert stats["certifications_per_site"]["children"] == 0
    assert stats["findings_per_certification"]["children"] == 0


def test_read_transaction_closes_before_write() -> None:
    from compliance.db.models import Certifier

    table = Certifier.__table__
    engine = create_engine("sqlite://")
    try:
        with engine.connect() as connection:
            table.metadata.create_all(connection, tables=[table])
            connection.commit()
            writer = BenchmarkDatabase(connection, frozenset([table]))
            assert writer.fetch_rows(select(func.count()).select_from(table)) == [(0,)]
            assert not connection.in_transaction()
            assert (
                writer.insert_batch(table, [{"id": 1, "organization_name": "Test"}])
                == 1
            )
            assert writer.fetch_rows(select(table.c.id)) == [(1,)]
            assert not connection.in_transaction()
    finally:
        engine.dispose()
