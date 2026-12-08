"""Verify certifier generation and batch persistence."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, select

from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.database import BenchmarkDatabase
from scalability.dataset_generator.generators import certifiers as gen


@pytest.fixture
def config() -> GeneratorConfig:
    path = Path(__file__).resolve().parents[1] / "configs" / "development.yaml"
    return load_config(path).model_copy(update={"batch_size": 3})


def test_certifier_rows(config: GeneratorConfig) -> None:
    rows = list(gen._certifier_rows(config))
    assert len(rows) == config.counts.certifiers
    assert [row["id"] for row in rows] == list(range(1, len(rows) + 1))
    assert len({row["organization_name"] for row in rows}) == len(rows)
    assert all(len(row["organization_name"]) <= 80 for row in rows)
    assert all(
        row["archived_at"] is None and row["archive_reason"] is None for row in rows
    )
    assert rows == list(gen._certifier_rows(config))


def test_generate_certifiers(config: GeneratorConfig) -> None:
    from compliance.db.models import Certifier

    writer = MagicMock()
    writer.insert_batch.side_effect = lambda table, rows: len(rows)
    with patch.object(gen, "open_benchmark_database") as opening:
        opening.return_value.__enter__.return_value = writer
        assert gen.generate_certifiers(config) == config.counts.certifiers
    opening.assert_called_once_with([Certifier.__table__])
    assert [len(call.args[1]) for call in writer.insert_batch.call_args_list] == [
        3,
        3,
        3,
        1,
    ]
    writer.synchronize_sequence.assert_called_once_with(Certifier.__table__)
    assert writer.method_calls[-1][0] == "synchronize_sequence"


def test_empty_certifiers(config: GeneratorConfig) -> None:
    counts = config.counts.model_copy(update={"certifiers": 0})
    config = config.model_copy(update={"counts": counts})
    writer = MagicMock()
    with patch.object(gen, "open_benchmark_database") as opening:
        opening.return_value.__enter__.return_value = writer
        assert gen.generate_certifiers(config) == 0
    writer.insert_batch.assert_not_called()
    writer.synchronize_sequence.assert_not_called()


def test_insert_failure(config: GeneratorConfig) -> None:
    writer = MagicMock()
    writer.insert_batch.side_effect = RuntimeError("write failed")
    with (
        patch.object(gen, "open_benchmark_database") as opening,
        pytest.raises(RuntimeError, match="write failed"),
    ):
        opening.return_value.__enter__.return_value = writer
        gen.generate_certifiers(config)
    writer.synchronize_sequence.assert_not_called()


def test_persisted_certifiers(config: GeneratorConfig) -> None:
    from compliance.db.models import Certifier

    table = Certifier.__table__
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
                gen.generate_certifiers(config)
            sync.assert_called_once_with(table)
            rows = (
                connection.execute(select(table).order_by(table.c.id)).mappings().all()
            )
            assert [dict(row) for row in rows] == list(gen._certifier_rows(config))
    finally:
        engine.dispose()
