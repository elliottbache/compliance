"""Exercise synthetic RAG data and integration with actual application helpers."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest
from sqlalchemy import Table, create_engine, select, text

from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.database import (
    BenchmarkDatabase,
    BenchmarkDatabaseError,
)
from scalability.dataset_generator.generators import rag

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "development.yaml"


def test_vectors() -> None:
    first = rag._vectors(32, np.random.default_rng(42))
    second = rag._vectors(32, np.random.default_rng(42))
    assert first.shape == (32, 768)
    assert first.dtype == np.float32
    assert np.isfinite(first).all()
    np.testing.assert_allclose(np.linalg.norm(first, axis=1), 1.0, atol=1e-6)
    np.testing.assert_array_equal(first, second)
    assert len({vector.tobytes() for vector in first}) == len(first)
    assert not np.array_equal(first, rag._vectors(32, np.random.default_rng(43)))


def test_spanish_clause_text_lengths() -> None:
    for rule, detail in zip(rag.RULE_DESCRIPTIONS, rag.DETAILS, strict=True):
        value = rule + "\n\n" + detail + "\n\n" + rag.COMMON_TEXT
        assert 1000 <= len(value) <= 1400
        assert 1000 <= len(value.encode("utf-8")) <= 1500


@pytest.fixture
def config() -> GeneratorConfig:
    return load_config(CONFIG).model_copy(update={"batch_size": 7})


def _run(
    config: GeneratorConfig,
    *,
    missing_regulation: bool = False,
    preexisting: bool = False,
) -> tuple[dict[str, Any], list[list[dict[str, Any]]]]:
    from compliance.db.models import (
        RagClause,
        RagClauseEmbedding,
        RagDocument,
        Regulation,
    )
    from compliance.llm.rag.embedding_input import build_clause_embedding_input_hash
    from compliance.llm.rag.extract_clauses import build_content_hash

    from scalability.dataset_generator.generators.regulations_rules import (
        _regulation_rows,
    )

    regulations = Regulation.__table__
    tables = [RagDocument.__table__, RagClause.__table__, RagClauseEmbedding.__table__]
    engine = create_engine("sqlite://")
    try:
        with engine.connect() as connection:
            connection.execute(text("PRAGMA foreign_keys=ON"))
            connection.commit()
            regulations.metadata.create_all(connection, tables=[regulations, *tables])
            connection.commit()
            regs = list(_regulation_rows(config))
            if missing_regulation:
                regs = regs[:-1]
            with connection.begin():
                if regs:
                    connection.execute(regulations.insert(), regs)
                if preexisting:
                    connection.execute(
                        tables[0].insert(),
                        {
                            "id": 1,
                            "source_id": "existing",
                            "title": "Preexistente",
                            "source_kind": "public_regulation",
                            "jurisdiction": "ES",
                            "effective_date": config.reference_date,
                            "status": "active",
                        },
                    )

            @contextmanager
            def local_writer(selected: list[Table]) -> Iterator[BenchmarkDatabase]:
                assert selected == tables
                # The production context enforces emptiness and database identity.
                with connection.begin():
                    for table in selected:
                        if connection.execute(select(table.c.id).limit(1)).first():
                            raise BenchmarkDatabaseError("Target table not empty")
                writer = BenchmarkDatabase(connection, frozenset(selected))
                with patch.object(writer, "synchronize_sequence") as sync:
                    yield writer
                    assert [call.args[0] for call in sync.call_args_list] == tables

            with patch.object(rag, "open_benchmark_database", local_writer):
                stats = rag.generate_rag(config)
            result = [
                [
                    dict(row)
                    for row in connection.execute(
                        select(table).order_by(table.c.id)
                    ).mappings()
                ]
                for table in tables
            ]
            documents, clauses, embeddings = result
            by_id = {row["id"]: RagDocument(**row) for row in documents}
            assert [row["title"] for row in documents] == [row["title"] for row in regs]
            assert [row["effective_date"] for row in documents] == [
                row["published_date"] for row in regs
            ]
            for clause, embedding in zip(clauses, embeddings, strict=True):
                assert clause["content_hash"] == build_content_hash(
                    **{
                        key: clause[key]
                        for key in ("citation_ref", "title", "path_text", "text")
                    }
                )
                assert embedding["input_hash"] == build_clause_embedding_input_hash(
                    by_id[clause["document_id"]], RagClause(**clause)
                )
                assert embedding["clause_id"] == clause["id"] == embedding["id"]
                assert embedding["embedding_model"] == rag.EMBEDDING_MODEL
                assert embedding["dimensions"] == 768
                assert abs(np.linalg.norm(embedding["embedding"]) - 1) < 1e-6
            return stats, result
    finally:
        engine.dispose()


def test_persisted_rag(config: GeneratorConfig) -> None:
    stats, (documents, clauses, embeddings) = _run(config)
    assert len(documents) == config.counts.rag_documents
    assert len(clauses) == config.counts.rag_clauses
    assert len(embeddings) == config.counts.rag_embeddings
    assert stats["raw_vector_mb"] == len(embeddings) * 768 * 4 / 1e6
    assert stats["clauses_per_document"]["mean"] == 100
    counts = Counter(row["document_id"] for row in clauses)
    assert set(counts) == {row["id"] for row in documents}
    assert all(1 <= count <= 500 for count in counts.values())
    assert len({(row["document_id"], row["sort_key"]) for row in clauses}) == len(
        clauses
    )
    assert len({(row["document_id"], row["content_hash"]) for row in clauses}) == len(
        clauses
    )
    assert all(row["citation_ref"].startswith("Artículo ") for row in clauses)
    assert all(row["path_text"].startswith("Título ") for row in clauses)


def test_reproducibility(config: GeneratorConfig) -> None:
    assert _run(config) == _run(config)


def test_missing_regulation(config: GeneratorConfig) -> None:
    with pytest.raises(BenchmarkDatabaseError, match="prerequisite"):
        _run(config, missing_regulation=True)


def test_nonempty_tables(config: GeneratorConfig) -> None:
    with pytest.raises(BenchmarkDatabaseError, match="not empty"):
        _run(config, preexisting=True)
