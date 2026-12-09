"""Generate certifications and their findings in dependency-ordered batches."""

import logging
from collections.abc import Iterator, Sequence
from datetime import UTC, date, datetime, time, timedelta
from itertools import batched
from typing import Any

import numpy as np
from numpy.random import Generator
from numpy.typing import NDArray
from sqlalchemy import Select, func, select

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
from scalability.dataset_generator.generators.clients_sites import ARCHIVE_REASON
from scalability.dataset_generator.generators.regulations_rules import RULE_DESCRIPTIONS
from scalability.dataset_generator.generators.users import _retention_start
from scalability.dataset_generator.randomness import DatabaseStream, database_rng

logger = logging.getLogger(__name__)

# Same order as RULE_DESCRIPTIONS: each group contains three original findings.
FINDING_DESCRIPTIONS = (
    (
        "Se detectaron varios dispositivos de protección deteriorados durante "
        "el examen de los equipos. Los registros de inspección no recogían "
        "estas deficiencias ni las medidas correctoras propuestas.",
        "Las comprobaciones de integridad estructural no se habían realizado "
        "en el plazo establecido. No se disponía de un registro de "
        "verificación posterior.",
        "Un mecanismo de seguridad no superó la prueba funcional durante la "
        "inspección. El titular no había documentado el defecto ni programado "
        "su reparación.",
    ),
    (
        "Dos instalaciones no figuraban en el inventario de inspecciones. No "
        "se habían registrado sus responsables ni los límites de "
        "funcionamiento.",
        "El inventario omitía las fechas de las últimas inspecciones. No pudo "
        "determinarse el estado de las medidas correctoras pendientes.",
        "Una modificación reciente de la instalación no figuraba en el "
        "inventario. El titular no pudo aportar un registro actualizado "
        "durante el examen.",
    ),
    (
        "Se encontraron materiales que obstruían una vía de acceso de "
        "emergencia durante el funcionamiento normal. El registro de "
        "inspección rutinaria no identificaba esta obstrucción.",
        "La señal que identificaba un punto de aislamiento de emergencia "
        "estaba deteriorada y era ilegible. No se había documentado ninguna "
        "medida correctora.",
        "Una salida de emergencia quedó parcialmente bloqueada tras los "
        "trabajos de mantenimiento. La zona volvió a utilizarse sin verificar "
        "la vía de acceso.",
    ),
    (
        "Los registros de calibración del manómetro no identificaban los "
        "criterios de aceptación. No pudo establecerse su idoneidad para las "
        "mediciones de cumplimiento.",
        "Un instrumento de temperatura no superó la verificación, pero "
        "permaneció en servicio. No constaba ningún registro que acreditara "
        "su idoneidad posterior.",
        "El instrumento de medida seleccionado no era adecuado para el "
        "intervalo de funcionamiento previsto. El titular no pudo aportar "
        "registros de calibración que justificaran su uso.",
    ),
    (
        "Los registros de mantenimiento no identificaban las actuaciones "
        "sobre un componente defectuoso. El defecto pendiente no se había "
        "comunicado al responsable de la instalación.",
        "La instalación se puso de nuevo en servicio sin una evaluación "
        "documentada. Varios componentes aún requerían un examen adicional.",
        "El plan de mantenimiento no reflejaba las condiciones de "
        "funcionamiento de la instalación. El registro de trabajos omitía la "
        "evaluación de seguimiento requerida.",
    ),
    (
        "El informe de inspección omitía las limitaciones que afectaban al "
        "examen. No se conservaron las observaciones que respaldaban varios "
        "hallazgos.",
        "El informe no hacía referencia a los requisitos aplicables a sus "
        "hallazgos. El responsable no había documentado las medidas "
        "correctoras propuestas.",
        "Las medidas correctoras descritas en el informe figuraban como "
        "finalizadas. No se disponía de evidencias de ejecución para su "
        "posterior verificación.",
    ),
)


def _certifier_pools(config: GeneratorConfig, rng: Generator) -> NDArray[np.int32]:
    """One fixed, distinct pool per regulation; row zero represents regulation 1."""
    count = config.counts.certifiers
    size = max(1, (3 * count + 5) // 10) if count else 0
    pools = np.empty((config.counts.regulations, size), dtype=np.int32)
    for pool in pools:
        pool[:] = rng.choice(count, size=size, replace=False) + 1
    return pools


def _require_ids(
    database: BenchmarkDatabase,
    name: str,
    statement: Select[Any],
    count: int,
    first: int = 1,
) -> None:
    expected = (count, first if count else None, first + count - 1 if count else None)
    if database.fetch_rows(statement) != [expected]:
        raise BenchmarkDatabaseError(f"Unexpected prerequisite IDs or count: {name}")


def _rule_ranges(database: BenchmarkDatabase, config: GeneratorConfig) -> IntArray:
    """Validate prerequisite populations and return [first,last] rule IDs per regulation."""
    from compliance.db.models import Certifier, Regulation, Role, Rule, Site, User

    counts = config.counts
    for table, count in (
        (Site.__table__, counts.sites),
        (Certifier.__table__, counts.certifiers),
        (Regulation.__table__, counts.regulations),
        (User.__table__, counts.users),
    ):
        _require_ids(
            database,
            table.name,
            select(func.count(), func.min(table.c.id), func.max(table.c.id)),
            count,
        )
    user = User.__table__
    rule = Rule.__table__
    _require_ids(
        database,
        "active inspectors",
        select(func.count(), func.min(user.c.id), func.max(user.c.id)).where(
            user.c.role == Role.INSPECTOR, user.c.is_active.is_(True)
        ),
        counts.inspectors,
        first=2,
    )
    # Also reject extra inactive inspectors outside the expected active population.
    if database.fetch_rows(
        select(func.count()).select_from(user).where(user.c.role == Role.INSPECTOR)
    ) != [(counts.inspectors,)]:
        raise BenchmarkDatabaseError("Unexpected inspector role population")
    rows = database.fetch_rows(
        select(
            rule.c.regulation_id, func.min(rule.c.id), func.max(rule.c.id), func.count()
        )
        .group_by(rule.c.regulation_id)
        .order_by(rule.c.regulation_id)
    )
    if len(rows) != counts.regulations:
        raise BenchmarkDatabaseError("Unexpected number of regulation rule groups")
    ranges = np.empty((counts.regulations, 2), dtype=np.int64)
    next_id = 1
    for index, (regulation_id, first, last, count) in enumerate(rows):
        if (
            regulation_id != index + 1
            or first != next_id
            or not 1 <= count <= 150
            or last - first + 1 != count
        ):
            raise BenchmarkDatabaseError("Invalid contiguous rule ID ranges")
        ranges[index] = (first, last)
        next_id = last + 1
    if next_id - 1 != counts.rules:
        raise BenchmarkDatabaseError("Unexpected prerequisite rule count")
    return ranges


def _certification_state(
    inspection: date, archive_before: date, reference: datetime, rng: Generator
) -> dict[str, Any]:
    is_open = inspection >= reference.date() - timedelta(days=14)
    archived = inspection < archive_before
    return {
        "inspection_date": inspection,
        "resolution_date": None if is_open else inspection + timedelta(days=14),
        "result": None if is_open else ("Pass" if rng.random() < 0.95 else "Fail"),
        "archived_at": reference if archived else None,
        "archive_reason": ARCHIVE_REASON if archived else None,
    }


def _certification_rows(
    config: GeneratorConfig,
    histogram: IntArray,
    pools: NDArray[np.int32],
    rng: Generator,
) -> Iterator[dict[str, Any]]:
    start = _retention_start(config).date()
    reference = datetime.combine(config.reference_date, time.min, tzinfo=UTC)
    archive_before = start.replace(year=start.year + 1)
    days = (reference.date() - start).days
    site_id = certification_id = 0
    for batch in iter_cardinality_batches(histogram, 0, config.batch_size, rng):
        for cardinality in batch:
            site_id += 1
            for _ in range(int(cardinality)):
                certification_id += 1
                regulation_id = int(rng.integers(1, config.counts.regulations + 1))
                pool = pools[regulation_id - 1]
                inspection = start + timedelta(days=int(rng.integers(days)))
                yield {
                    "id": certification_id,
                    "site_id": site_id,
                    "inspector_id": int(rng.integers(2, config.counts.inspectors + 2)),
                    "regulation_id": regulation_id,
                    "certifier_id": int(pool[rng.integers(len(pool))]),
                    **_certification_state(inspection, archive_before, reference, rng),
                }


def _finding_rows(
    certifications: Sequence[dict[str, Any]],
    cardinalities: Iterator[int],
    ranges: IntArray,
    rng: Generator,
    start_id: int,
) -> Iterator[dict[str, Any]]:
    finding_id = start_id
    for certification in certifications:
        count = next(cardinalities)
        first, last = ranges[certification["regulation_id"] - 1]
        # Generate random selections for at most 50 findings at a time.
        for rule_id, variant in zip(
            rng.integers(first, last + 1, size=count),
            rng.integers(0, 3, size=count),
            strict=True,
        ):
            finding_id += 1
            template = (int(rule_id) - 1) % len(RULE_DESCRIPTIONS)
            yield {
                "id": finding_id,
                "certification_id": certification["id"],
                "rule_id": int(rule_id),
                "finding": FINDING_DESCRIPTIONS[template][int(variant)],
                "archived_at": certification["archived_at"],
                "archive_reason": certification["archive_reason"],
            }


def generate_certifications_findings(
    config: GeneratorConfig,
) -> dict[str, dict[str, int | float | None]]:
    """Populate certifications and findings; return both cardinality summaries."""
    from compliance.db.models import Certification, Finding

    _retention_start(config)
    counts = config.counts
    cert_rng = database_rng(config.database_seed, DatabaseStream.CERTIFICATIONS)
    finding_rng = database_rng(config.database_seed, DatabaseStream.FINDINGS)
    cert_hist = build_cardinality_histogram(
        "certifications_per_site", counts.sites, counts.certifications, cert_rng
    )
    finding_hist = build_cardinality_histogram(
        "findings_per_certification",
        counts.certifications,
        counts.findings,
        finding_rng,
    )
    stats = {
        "certifications_per_site": histogram_statistics(cert_hist, 0),
        "findings_per_certification": histogram_statistics(finding_hist, 0),
    }
    certifications = Certification.__table__
    findings = Finding.__table__
    with open_benchmark_database([certifications, findings]) as database:
        ranges = _rule_ranges(database, config)
        pools = _certifier_pools(config, cert_rng)
        cardinalities = (
            int(n)
            for batch in iter_cardinality_batches(
                finding_hist, 0, config.batch_size, finding_rng
            )
            for n in batch
        )
        cert_inserted = finding_inserted = 0
        for batch in batched(
            _certification_rows(config, cert_hist, pools, cert_rng), config.batch_size
        ):
            inserted = database.insert_batch(certifications, list(batch))
            if inserted != len(batch):
                raise RuntimeError("Unexpected certification batch insertion count")
            cert_inserted += inserted
            logger.info(
                "certifications: %s/%s inserted", cert_inserted, counts.certifications
            )
            rows = _finding_rows(
                batch, cardinalities, ranges, finding_rng, finding_inserted
            )
            for finding_batch in batched(rows, config.batch_size):
                inserted = database.insert_batch(findings, list(finding_batch))
                if inserted != len(finding_batch):
                    raise RuntimeError("Unexpected finding batch insertion count")
                finding_inserted += inserted
                logger.info(
                    "findings: %s/%s inserted", finding_inserted, counts.findings
                )
        if (
            cert_inserted != counts.certifications
            or finding_inserted != counts.findings
        ):
            raise RuntimeError("Unexpected final certification or finding count")
        if next(cardinalities, None) is not None:
            raise RuntimeError("Unused finding cardinalities")
        if cert_inserted:
            database.synchronize_sequence(certifications)
        if finding_inserted:
            database.synchronize_sequence(findings)
    return stats
