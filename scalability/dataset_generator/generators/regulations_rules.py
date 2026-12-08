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
    "Synthetic regulation governing compliance requirements "
    "for industrial facilities."
)

# Original synthetic filler, not excerpts from actual regulations.
# Cycle through templates by rule ID for deterministic text variation.
RULE_DESCRIPTIONS = (
    (
        "All equipment shall be inspected periodically to ensure that it remains "
        "in satisfactory operating condition. The inspection shall include "
        "verification of structural integrity, protective devices and applicable "
        "safety mechanisms. Any deficiencies identified during the inspection "
        "shall be documented. Corrective actions shall be completed within the "
        "prescribed time limits, and records shall be retained for subsequent "
        "verification."
    ),
    (
        "The operator shall maintain an inventory of installations subject to "
        "periodic inspection and identify the person responsible for each item. "
        "The inventory shall include the relevant operating limits, the date of "
        "the most recent inspection and the status of any outstanding corrective "
        "measures. Changes to the installation shall be recorded before the next "
        "scheduled inspection. The inventory shall be made available to the "
        "inspector upon request."
    ),
    (
        "Emergency access routes shall remain unobstructed during normal operation "
        "and maintenance activities. Signs identifying emergency exits and isolation "
        "points shall be visible and maintained in legible condition. The operator "
        "shall verify these conditions during routine inspections and document any "
        "obstructions or damaged signs. Deficiencies shall be corrected before the "
        "affected area is returned to normal use."
    ),
    (
        "Measuring instruments used to establish compliance shall be suitable for "
        "the expected operating range and environmental conditions. Calibration "
        "records shall identify the instrument, the method used and the applicable "
        "acceptance criteria. Instruments that fail verification shall be removed "
        "from service until their suitability has been established. The operator "
        "shall retain the relevant records for review during subsequent inspections."
    ),
    (
        "Maintenance activities shall be planned in accordance with the operating "
        "conditions and documented requirements for each installation. The person "
        "performing the work shall record the actions taken and identify components "
        "requiring further assessment. Any outstanding defect that could affect "
        "safe operation shall be communicated to the responsible operator. The "
        "installation shall be assessed before being returned to service."
    ),
    (
        "The inspection report shall identify the installation assessed, the scope "
        "of the examination and any limitations affecting the assessment. Findings "
        "shall be supported by observations or other appropriate evidence, with "
        "references to the applicable requirements. The responsible party shall "
        "review the report and document the proposed corrective measures. Evidence "
        "of completion shall be retained for subsequent verification."
    ),
)


def _regulation_rows(config: GeneratorConfig) -> Iterator[dict[str, Any]]:
    published_date = _retention_start(config).date()
    for regulation_id in range(1, config.counts.regulations + 1):
        yield {
            "id": regulation_id,
            "title": f"Regulation {regulation_id:07d}",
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
                    "title": f"Rule {rule_index}",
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
