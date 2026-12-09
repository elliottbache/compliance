"""Generate synthetic regulatory clauses and normalized numerical embeddings."""

import logging
from collections.abc import Iterator
from datetime import UTC, datetime, time
from itertools import batched
from typing import Any

import numpy as np
from numpy.random import Generator
from numpy.typing import NDArray
from sqlalchemy import Table, func, select

from scalability.dataset_generator.config import GeneratorConfig
from scalability.dataset_generator.database import (
    BenchmarkDatabase,
    BenchmarkDatabaseError,
    open_benchmark_database,
)
from scalability.dataset_generator.distributions import (
    IntArray,
    build_cardinality_histogram,
    histogram_statistics,
    iter_cardinality_batches,
)
from scalability.dataset_generator.generators.regulations_rules import RULE_DESCRIPTIONS
from scalability.dataset_generator.generators.users import _retention_start
from scalability.dataset_generator.randomness import DatabaseStream, database_rng

logger = logging.getLogger(__name__)
EMBEDDING_MODEL = "nomic-embed-text"
EMBEDDING_DIMENSIONS = 768

# Original synthetic regulatory text, not quotations from actual legislation.
TITLES = (
    "Inspección periódica de equipos",
    "Inventario de instalaciones",
    "Accesos y salidas de emergencia",
    "Verificación de instrumentos de medida",
    "Planificación del mantenimiento",
    "Documentación de las inspecciones",
)
DETAILS = (
    "La revisión comprenderá los elementos sometidos a desgaste y las protecciones "
    "que impidan el acceso a zonas peligrosas. Se comprobará el funcionamiento de "
    "los mecanismos de parada en las condiciones previstas por el fabricante.",
    "Cada elemento deberá identificarse mediante una referencia estable que permita "
    "localizarlo en la instalación. El inventario se actualizará cuando se produzca "
    "una sustitución, una ampliación o una modificación de las condiciones de uso.",
    "Las vías de evacuación deberán permitir el desplazamiento seguro del personal "
    "hasta el exterior. Se comprobará que la señalización y los puntos de corte "
    "puedan localizarse aun cuando se interrumpa el suministro eléctrico habitual.",
    "El procedimiento de comprobación indicará la incertidumbre de medida y las "
    "condiciones ambientales durante la calibración. Los certificados deberán "
    "permitir identificar el patrón de referencia y la fecha de la próxima revisión.",
    "La programación de los trabajos tendrá en cuenta el historial de averías y "
    "las recomendaciones del fabricante. Las intervenciones que afecten a elementos "
    "de seguridad requerirán una comprobación funcional antes de reanudar el servicio.",
    "El informe incluirá la identificación de los equipos examinados y los métodos "
    "empleados para comprobar su estado. Las fotografías y los resultados de las "
    "mediciones se vincularán a las observaciones que justifiquen cada hallazgo.",
)
COMMON_TEXT = (
    "El responsable de la instalación deberá establecer un procedimiento de seguimiento "
    "que permita identificar las actuaciones pendientes, sus plazos y las personas "
    "encargadas de ejecutarlas. La documentación se conservará en condiciones que "
    "garanticen su integridad y disponibilidad durante las inspecciones posteriores. "
    "Cuando se detecten deficiencias que puedan comprometer la seguridad, se adoptarán "
    "las medidas preventivas necesarias y se registrarán las comprobaciones efectuadas "
    "antes de autorizar la continuidad del servicio. Los cambios de funcionamiento "
    "deberán quedar reflejados en la documentación técnica."
)


def _document_rows(
    database: BenchmarkDatabase, regulations: Table, config: GeneratorConfig
) -> Iterator[dict[str, Any]]:
    """Read the actual regulation titles and dates using bounded keyset queries."""
    expected = config.counts.regulations
    c = regulations.c
    count, first, last = database.fetch_rows(
        select(func.count(), func.min(c.id), func.max(c.id))
    )[0]
    if (count, first, last) != (expected, 1 if expected else None, expected or None):
        raise BenchmarkDatabaseError(
            "Unexpected prerequisite IDs or count: regulations"
        )
    updated = _retention_start(config)
    for start in range(1, expected + 1, config.batch_size):
        stop = min(start + config.batch_size, expected + 1)
        rows = database.fetch_rows(
            select(c.id, c.title, c.published_date)
            .where(c.id >= start, c.id < stop)
            .order_by(c.id)
        )
        if [row[0] for row in rows] != list(range(start, stop)):
            raise BenchmarkDatabaseError("Unexpected regulation IDs")
        for document_id, title, published_date in rows:
            yield {
                "id": document_id,
                "source_id": f"SYNTH-{document_id:07d}",
                "title": title,
                "source_kind": "public_regulation",
                "jurisdiction": "ES",
                "effective_date": published_date,
                "updated_at": updated,
                "status": "active",
                "source_url": None,
            }


def _clause_rows(
    documents: Iterator[dict[str, Any]],
    config: GeneratorConfig,
    histogram: IntArray,
    rng: Generator,
) -> Iterator[tuple[dict[str, Any], str]]:
    """Use the real application's citation, content and embedding hash helpers."""
    from compliance.db.models import RagClause, RagDocument
    from compliance.llm.rag.embedding_input import build_clause_embedding_input_hash
    from compliance.llm.rag.extract_clauses import build_clause

    cardinalities = (
        int(count)
        for batch in iter_cardinality_batches(histogram, 1, config.batch_size, rng)
        for count in batch
    )
    clause_id = 0
    for document, count in zip(documents, cardinalities, strict=True):
        document_model = RagDocument(**document)
        for number in range(1, count + 1):
            clause_id += 1
            topic = (clause_id - 1) % len(TITLES)
            chapter = (number - 1) // 25 + 1
            title_number = (chapter - 1) // 5 + 1
            chapter_number = (chapter - 1) % 5 + 1
            article_index = (number - 1) % 25 + 1
            text = (
                RULE_DESCRIPTIONS[topic]
                + "\n\n"
                + DETAILS[topic]
                + "\n\n"
                + COMMON_TEXT
            )
            extracted = build_clause(
                document_id=document["source_id"],
                node={
                    "type": "article",
                    "number": str(number),
                    "title": TITLES[topic],
                    "text": text,
                },
                ancestors=[
                    {"type": "title", "number": str(title_number)},
                    {"type": "chapter", "number": str(chapter_number)},
                ],
                index_path=[title_number, chapter_number, article_index],
            )
            if extracted is None:
                raise RuntimeError("Synthetic clause unexpectedly empty")
            row: dict[str, Any] = {
                key: value
                for key, value in extracted.items()
                if key != "document_source_id"
            }
            row.update(id=clause_id, document_id=document["id"])
            input_hash = build_clause_embedding_input_hash(
                document_model, RagClause(**row)
            )
            yield row, input_hash


def _vectors(count: int, rng: Generator) -> NDArray[np.float32]:
    vectors = rng.standard_normal((count, EMBEDDING_DIMENSIONS), dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.all(np.isfinite(norms)) or np.any(norms == 0):
        raise RuntimeError("Invalid synthetic vector norm")
    vectors /= norms
    return vectors


def _embedding_rows(
    clauses: list[tuple[dict[str, Any], str]], config: GeneratorConfig, rng: Generator
) -> list[dict[str, Any]]:
    embedded_at = datetime.combine(config.reference_date, time.min, tzinfo=UTC)
    return [
        {
            "id": row["id"],
            "clause_id": row["id"],
            "embedding": vector.tolist(),
            "embedding_model": EMBEDDING_MODEL,
            "dimensions": EMBEDDING_DIMENSIONS,
            "input_hash": input_hash,
            "embedded_at": embedded_at,
        }
        for (row, input_hash), vector in zip(
            clauses, _vectors(len(clauses), rng), strict=True
        )
    ]


def _insert(
    database: BenchmarkDatabase, table: Table, rows: list[dict[str, Any]]
) -> int:
    inserted = database.insert_batch(table, rows)
    if inserted != len(rows):
        raise RuntimeError(f"{table.name}: inserted {inserted}, expected {len(rows)}")
    return inserted


def generate_rag(config: GeneratorConfig) -> dict[str, Any]:
    """Populate empty RAG tables with synthetic data; never call an embedding API."""
    from compliance.db.models import (
        RagClause,
        RagClauseEmbedding,
        RagDocument,
        Regulation,
    )

    counts = config.counts
    if (
        counts.regulations != counts.rag_documents
        or counts.rag_clauses != counts.rag_embeddings
    ):
        raise ValueError(
            "RAG counts must satisfy one document/regulation and one embedding/clause"
        )
    _retention_start(config)
    rng = database_rng(config.database_seed, DatabaseStream.RAG)
    histogram = build_cardinality_histogram(
        "clauses_per_document", counts.rag_documents, counts.rag_clauses, rng
    )
    # Separate child streams so vector generation cannot alter clause cardinalities.
    vector_rng = np.random.default_rng(int(rng.integers(0, 2**63)))
    documents = RagDocument.__table__
    clauses = RagClause.__table__
    embeddings = RagClauseEmbedding.__table__
    regulations = Regulation.__table__
    expected = (counts.rag_documents, counts.rag_clauses, counts.rag_embeddings)
    with open_benchmark_database([documents, clauses, embeddings]) as database:
        written_documents = 0
        for batch in batched(
            _document_rows(database, regulations, config), config.batch_size
        ):
            written_documents += _insert(database, documents, list(batch))
            logger.info("rag_documents: %s/%s", written_documents, expected[0])
        written_clauses = written_embeddings = 0
        rows = _clause_rows(
            _document_rows(database, regulations, config), config, histogram, rng
        )
        for batch in batched(rows, config.batch_size):
            group = list(batch)
            written_clauses += _insert(database, clauses, [row for row, _ in group])
            written_embeddings += _insert(
                database, embeddings, _embedding_rows(group, config, vector_rng)
            )
            logger.info(
                "rag_clauses: %s/%s; embeddings: %s/%s",
                written_clauses,
                expected[1],
                written_embeddings,
                expected[2],
            )
        if (written_documents, written_clauses, written_embeddings) != expected:
            raise RuntimeError("Unexpected generated RAG counts")
        for table, count in zip(
            (documents, clauses, embeddings), expected, strict=True
        ):
            if database.fetch_rows(select(func.count()).select_from(table)) != [
                (count,)
            ]:
                raise RuntimeError(f"Unexpected persisted count: {table.name}")
            if count:
                database.synchronize_sequence(table)
    return {
        "rag_documents": written_documents,
        "rag_clauses": written_clauses,
        "rag_embeddings": written_embeddings,
        "clauses_per_document": histogram_statistics(histogram, minimum=1),
        "embedding_model": EMBEDDING_MODEL,
        "embedding_dimensions": EMBEDDING_DIMENSIONS,
        "raw_vector_mb": written_embeddings * EMBEDDING_DIMENSIONS * 4 / 1e6,
    }
