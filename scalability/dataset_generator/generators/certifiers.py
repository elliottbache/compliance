"""Generate synthetic certifying organizations."""

import logging
from collections.abc import Iterator
from itertools import batched
from typing import Any

from scalability.dataset_generator.config import GeneratorConfig
from scalability.dataset_generator.database import open_benchmark_database

logger = logging.getLogger(__name__)


def _certifier_rows(config: GeneratorConfig) -> Iterator[dict[str, Any]]:
    for number in range(1, config.counts.certifiers + 1):
        yield {
            "id": number,
            "organization_name": f"Entidad certificadora {number:07d}",
            "archived_at": None,
            "archive_reason": None,
        }


def generate_certifiers(config: GeneratorConfig) -> int:
    """Populate the empty certifiers table and return its inserted row count."""
    from compliance.db.models import Certifier

    expected = config.counts.certifiers
    with open_benchmark_database([Certifier.__table__]) as database:
        inserted = 0
        for batch in batched(_certifier_rows(config), config.batch_size):
            inserted += database.insert_batch(Certifier.__table__, list(batch))
            logger.info("certifiers: %s/%s inserted", inserted, expected)
        if inserted != expected:
            raise RuntimeError(f"certifiers: inserted {inserted}, expected {expected}")
        if inserted:
            database.synchronize_sequence(Certifier.__table__)
    return inserted
