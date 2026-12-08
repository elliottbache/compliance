"""Verify regulation/rule generation and relational persistence."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, call, patch

import pytest
from sqlalchemy import Table, create_engine, func, select, text
from sqlalchemy.exc import IntegrityError

from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.database import BenchmarkDatabase
from scalability.dataset_generator.generators import regulations_rules as gen


@pytest.fixture
def config() -> GeneratorConfig:
    path = Path(__file__).resolve().parents[1] / "configs" / "development.yaml"
    return load_config(path).model_copy(update={"batch_size": 7})


def _generated(
    config: GeneratorConfig,
) -> tuple[MagicMock, dict[str, int | float | None]]:
    writer = MagicMock()
    writer.insert_batch.side_effect = lambda table, rows: len(rows)
    with patch.object(gen, "open_benchmark_database") as open_database:
        open_database.return_value.__enter__.return_value = writer
        statistics = gen.generate_regulations_rules(config)
    return writer, statistics


def _rows(writer: MagicMock, name: str) -> list[dict[str, Any]]:
    return [
        row
        for insertion in writer.insert_batch.call_args_list
        if insertion.args[0].name == name
        for row in insertion.args[1]
    ]


def test_counts_order_batches_and_sequences(config: GeneratorConfig) -> None:
    from compliance.db.models import Regulation, Rule

    writer, stats = _generated(config)
    calls = writer.insert_batch.call_args_list
    assert all(0 < len(c.args[1]) <= config.batch_size for c in calls)
    names = [c.args[0].name for c in calls]
    assert names == sorted(names)
    assert len(_rows(writer, "regulations")) == config.counts.regulations
    assert len(_rows(writer, "rules")) == config.counts.rules
    assert stats["parents"] == config.counts.regulations
    assert stats["children"] == config.counts.rules
    assert stats["mean"] == config.counts.rules / config.counts.regulations
    assert writer.synchronize_sequence.call_args_list == [
        call(Regulation.__table__),
        call(Rule.__table__),
    ]
    assert all(c[0] == "synchronize_sequence" for c in writer.method_calls[-2:])


def test_regulation_fields(config: GeneratorConfig) -> None:
    writer, _ = _generated(config)
    rows = _rows(writer, "regulations")
    assert [row["id"] for row in rows] == list(range(1, len(rows) + 1))
    assert len({row["title"] for row in rows}) == len(rows)
    for row in rows:
        assert len(row["title"]) <= 80
        assert row["description"]
        assert row["published_date"] == date(2019, 1, 1)
        assert row["archived_at"] is None
        assert row["archive_reason"] is None


def test_rule_fields_and_relationships(config: GeneratorConfig) -> None:
    writer, stats = _generated(config)
    rules = _rows(writer, "rules")
    assert [row["id"] for row in rules] == list(range(1, len(rules) + 1))
    cardinalities = Counter(row["regulation_id"] for row in rules)
    assert set(cardinalities) == set(range(1, config.counts.regulations + 1))
    assert all(1 <= n <= 150 for n in cardinalities.values())
    assert min(cardinalities.values()) == stats["minimum"]
    assert max(cardinalities.values()) == stats["maximum"]
    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in rules:
        groups[row["regulation_id"]].append(row)
        assert row["archived_at"] is None
        assert row["archive_reason"] is None
        assert len(row["title"]) <= 80
        assert 300 <= len(row["description"]) <= 600
        assert 3 <= row["description"].count(".") <= 5
    assert [row["regulation_id"] for row in rules] == sorted(
        row["regulation_id"] for row in rules
    )
    for group in groups.values():
        assert [row["rule_index"] for row in group] == [
            f"{i:03d}" for i in range(1, len(group) + 1)
        ]
        ids = [row["id"] for row in group]
        assert ids == list(range(ids[0], ids[0] + len(ids)))
    assert len({row["description"] for row in rules}) > 1


def test_reproducibility(config: GeneratorConfig) -> None:
    first, first_stats = _generated(config)
    second, second_stats = _generated(config)
    assert first_stats == second_stats
    for name in ("regulations", "rules"):
        assert _rows(first, name) == _rows(second, name)


def test_leap_reference_date(config: GeneratorConfig) -> None:
    config = config.model_copy(update={"reference_date": date(2024, 2, 29)})
    assert next(gen._regulation_rows(config))["published_date"] == date(2017, 2, 28)


def test_unsupported_mean_fails_before_database(config: GeneratorConfig) -> None:
    config = config.model_copy(
        update={"counts": config.counts.model_copy(update={"rules": 300})}
    )
    with (
        patch.object(gen, "open_benchmark_database") as open_database,
        pytest.raises(ValueError, match="rules_per_regulation"),
    ):
        gen.generate_regulations_rules(config)
    open_database.assert_not_called()


def test_empty_group(config: GeneratorConfig) -> None:
    counts = dict.fromkeys(type(config.counts).model_fields, 0)
    counts["users"] = 1
    empty = config.model_copy(
        update={"counts": type(config.counts).model_validate(counts)}
    )
    writer, stats = _generated(empty)
    writer.insert_batch.assert_not_called()
    writer.synchronize_sequence.assert_not_called()
    assert stats["parents"] == stats["children"] == 0


@pytest.mark.parametrize("failed_table", ["regulations", "rules"])
def test_insert_failure(config: GeneratorConfig, failed_table: str) -> None:
    writer = MagicMock()

    def insert(table: Table, rows: list[dict[str, Any]]) -> int:
        if table.name == failed_table:
            raise RuntimeError("write failed")
        return len(rows)

    writer.insert_batch.side_effect = insert
    with (
        patch.object(gen, "open_benchmark_database") as open_database,
        pytest.raises(RuntimeError, match="write failed"),
    ):
        open_database.return_value.__enter__.return_value = writer
        gen.generate_regulations_rules(config)
    writer.synchronize_sequence.assert_not_called()
    if failed_table == "regulations":
        assert all(
            c.args[0].name == "regulations" for c in writer.insert_batch.call_args_list
        )


def test_incorrect_insert_count(config: GeneratorConfig) -> None:
    writer = MagicMock()
    writer.insert_batch.return_value = 0
    with (
        patch.object(gen, "open_benchmark_database") as open_database,
        pytest.raises(RuntimeError, match="regulations: inserted 0"),
    ):
        open_database.return_value.__enter__.return_value = writer
        gen.generate_regulations_rules(config)
    writer.synchronize_sequence.assert_not_called()


def test_persisted_records_and_constraints(config: GeneratorConfig) -> None:
    from compliance.db.models import Regulation, Rule

    regulations = Regulation.__table__
    rules = Rule.__table__
    engine = create_engine("sqlite://")
    try:
        with engine.connect() as connection:
            connection.execute(text("PRAGMA foreign_keys=ON"))
            connection.commit()
            regulations.metadata.create_all(connection, tables=[regulations, rules])
            connection.commit()

            @contextmanager
            def local_writer(tables: list[Table]) -> Iterator[BenchmarkDatabase]:
                assert tables == [regulations, rules]
                writer = BenchmarkDatabase(connection, frozenset(tables))
                with patch.object(writer, "synchronize_sequence") as sync:
                    yield writer
                    assert sync.call_args_list == [call(regulations), call(rules)]

            with patch.object(gen, "open_benchmark_database", local_writer):
                gen.generate_regulations_rules(config)

            assert (
                connection.scalar(select(func.count()).select_from(regulations))
                == config.counts.regulations
            )
            assert (
                connection.scalar(select(func.count()).select_from(rules))
                == config.counts.rules
            )
            assert (
                connection.scalar(
                    select(func.count()).select_from(rules.join(regulations))
                )
                == config.counts.rules
            )
            counts = dict(
                connection.execute(
                    select(rules.c.regulation_id, func.count()).group_by(
                        rules.c.regulation_id
                    )
                )
                .tuples()
                .all()
            )
            assert all(1 <= n <= 150 for n in counts.values())
            row = dict(connection.execute(select(rules).limit(1)).mappings().one())
            connection.commit()
            row["id"] = config.counts.rules + 1
            with pytest.raises(IntegrityError), connection.begin():
                connection.execute(rules.insert(), row)
            row["regulation_id"] = config.counts.regulations + 1
            with pytest.raises(IntegrityError), connection.begin():
                connection.execute(rules.insert(), row)
    finally:
        engine.dispose()
