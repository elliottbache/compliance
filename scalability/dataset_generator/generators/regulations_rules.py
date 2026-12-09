"""Generate synthetic regulations and their rules using bounded batches."""

import logging
from collections.abc import Iterator
from itertools import batched
from typing import Any

from numpy.random import Generator

from scalability.dataset_generator.config import GeneratorConfig
from scalability.dataset_generator.database import open_benchmark_database
from scalability.dataset_generator.distributions import (
    IntArray,
    build_cardinality_histogram,
    histogram_statistics,
    iter_cardinality_batches,
)
from scalability.dataset_generator.generators.users import _retention_start
from scalability.dataset_generator.randomness import DatabaseStream, database_rng

logger = logging.getLogger(__name__)

REGULATION_DESCRIPTION = (
    "Normativa sintética que establece los requisitos de cumplimiento "
    "para instalaciones industriales."
)

# Original synthetic filler, not excerpts from actual regulations.
# Cycle through templates by rule ID for deterministic text variation.
RULE_DESCRIPTIONS = (
    (
        "Los equipos deberán inspeccionarse periódicamente para comprobar que "
        "se mantienen en condiciones de funcionamiento adecuadas. La "
        "inspección incluirá la verificación de la integridad estructural, "
        "los dispositivos de protección y los mecanismos de seguridad "
        "aplicables. Las deficiencias detectadas durante la inspección "
        "deberán documentarse. Las medidas correctoras se ejecutarán en los "
        "plazos establecidos y se conservarán los registros para su posterior "
        "verificación."
    ),
    (
        "El titular deberá mantener un inventario de las instalaciones "
        "sujetas a inspección periódica e identificar al responsable de cada "
        "elemento. El inventario incluirá los límites de funcionamiento, la "
        "fecha de la última inspección y el estado de las medidas correctoras "
        "pendientes. Las modificaciones de la instalación se registrarán "
        "antes de la siguiente inspección programada. El inventario estará a "
        "disposición del inspector cuando lo solicite."
    ),
    (
        "Las vías de acceso de emergencia deberán permanecer libres de "
        "obstáculos durante el funcionamiento normal y las actividades de "
        "mantenimiento. Las señales que identifiquen las salidas de "
        "emergencia y los puntos de aislamiento deberán ser visibles y "
        "legibles. El titular comprobará estas condiciones en las "
        "inspecciones rutinarias y documentará los obstáculos o las señales "
        "deterioradas. Las deficiencias se corregirán antes de devolver la "
        "zona afectada al uso normal."
    ),
    (
        "Los instrumentos de medida utilizados para verificar el cumplimiento "
        "deberán ser adecuados para el intervalo de funcionamiento y las "
        "condiciones ambientales previstos. Los registros de calibración "
        "identificarán el instrumento, el método empleado y los criterios de "
        "aceptación aplicables. Los instrumentos que no superen la "
        "verificación se retirarán del servicio hasta comprobar su idoneidad. "
        "El titular conservará los registros para su revisión en inspecciones "
        "posteriores."
    ),
    (
        "Las actividades de mantenimiento se planificarán conforme a las "
        "condiciones de funcionamiento y a los requisitos documentados de "
        "cada instalación. La persona que realice los trabajos registrará las "
        "actuaciones e identificará los componentes que requieran una "
        "evaluación adicional. Los defectos pendientes que puedan afectar a "
        "la seguridad se comunicarán al responsable de la instalación. La "
        "instalación se evaluará antes de su puesta en servicio."
    ),
    (
        "El informe de inspección identificará la instalación evaluada, el "
        "alcance del examen y las limitaciones que afecten a la evaluación. "
        "Los hallazgos se justificarán mediante observaciones u otras "
        "evidencias adecuadas, con referencias a los requisitos aplicables. "
        "El responsable revisará el informe y documentará las medidas "
        "correctoras propuestas. Se conservarán las evidencias de ejecución "
        "para su posterior verificación."
    ),
)


def _regulation_rows(config: GeneratorConfig) -> Iterator[dict[str, Any]]:
    published_date = _retention_start(config).date()
    for regulation_id in range(1, config.counts.regulations + 1):
        yield {
            "id": regulation_id,
            "title": f"Normativa {regulation_id:07d}",
            "description": REGULATION_DESCRIPTION,
            "published_date": published_date,
            "archived_at": None,
            "archive_reason": None,
        }


def _rule_rows(
    config: GeneratorConfig, histogram: IntArray, rng: Generator
) -> Iterator[dict[str, Any]]:
    regulation_id = 0
    rule_id = 0
    for batch in iter_cardinality_batches(histogram, 1, config.batch_size, rng):
        for cardinality in batch:
            regulation_id += 1
            for number in range(1, int(cardinality) + 1):
                rule_id += 1
                rule_index = f"{number:03d}"
                yield {
                    "id": rule_id,
                    "regulation_id": regulation_id,
                    "rule_index": rule_index,
                    "title": f"Requisito {rule_index}",
                    "description": RULE_DESCRIPTIONS[
                        (rule_id - 1) % len(RULE_DESCRIPTIONS)
                    ],
                    "archived_at": None,
                    "archive_reason": None,
                }


def generate_regulations_rules(
    config: GeneratorConfig,
) -> dict[str, int | float | None]:
    """Populate empty regulation and rule tables; return cardinality statistics."""
    from compliance.db.models import Regulation, Rule

    # Validate dates and the statistical distribution before opening the database.
    _retention_start(config)
    rng = database_rng(config.database_seed, DatabaseStream.REGULATIONS_RULES)
    histogram = build_cardinality_histogram(
        "rules_per_regulation", config.counts.regulations, config.counts.rules, rng
    )
    statistics = histogram_statistics(histogram, minimum=1)
    with open_benchmark_database([Regulation.__table__, Rule.__table__]) as database:
        for table, rows, expected in (
            (Regulation.__table__, _regulation_rows(config), config.counts.regulations),
            (Rule.__table__, _rule_rows(config, histogram, rng), config.counts.rules),
        ):
            inserted = 0
            for batch in batched(rows, config.batch_size):
                inserted += database.insert_batch(table, list(batch))
                logger.info("%s: %s/%s inserted", table.name, inserted, expected)
            if inserted != expected:
                raise RuntimeError(
                    f"{table.name}: inserted {inserted}, expected {expected}"
                )
        # Only synchronize after successful insertion of both related tables.
        if config.counts.regulations:
            database.synchronize_sequence(Regulation.__table__)
        if config.counts.rules:
            database.synchronize_sequence(Rule.__table__)
    return statistics
