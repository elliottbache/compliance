"""Generate synthetic clients and sites using bounded batches."""

import logging
from collections.abc import Iterator
from datetime import UTC, datetime, time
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
from scalability.dataset_generator.randomness import DatabaseStream, database_rng

logger = logging.getLogger(__name__)
MAX_CLIENTS = 9_999_999
ARCHIVE_REASON = "Archivo histórico sintético"


def client_nif(number: int) -> str:
    """Return a unique, checksum-valid synthetic company NIF (prefix B)."""
    if not 1 <= number <= MAX_CLIENTS:
        raise ValueError(f"Client number must be between 1 and {MAX_CLIENTS}")
    digits = f"{number:07d}"
    total = 0
    for index, digit in enumerate(digits):
        value = int(digit)
        if index % 2 == 0:
            value *= 2
            value = value // 10 + value % 10
        total += value
    return f"B{digits}{(-total) % 10}"


def _archive_fields(
    number: int, total: int, reference: datetime
) -> dict[str, datetime | str | None]:
    archived = number <= total // 10
    return {
        "archived_at": reference if archived else None,
        "archive_reason": ARCHIVE_REASON if archived else None,
    }


def _client_rows(config: GeneratorConfig) -> Iterator[dict[str, Any]]:
    reference = datetime.combine(config.reference_date, time.min, tzinfo=UTC)
    for number in range(1, config.counts.clients + 1):
        yield {
            "nif": client_nif(number),
            "company_name": f"Empresa {number:07d}",
            "contact_name": f"Contacto {number:07d}",
            "email": f"client{number:07d}@example.com",
            "telephone": 600_000_000 + number,
            **_archive_fields(number, config.counts.clients, reference),
        }


def _site_rows(
    config: GeneratorConfig, histogram: IntArray, rng: Generator
) -> Iterator[dict[str, Any]]:
    reference = datetime.combine(config.reference_date, time.min, tzinfo=UTC)
    client_number = 0
    site_id = 0
    for batch in iter_cardinality_batches(histogram, 1, config.batch_size, rng):
        for cardinality in batch:
            client_number += 1
            nif = client_nif(client_number)
            for _ in range(int(cardinality)):
                site_id += 1
                yield {
                    "id": site_id,
                    "nif": nif,
                    "city": "Valencia",
                    "postal_code": 46022,
                    "street": f"Calle Sintética {site_id:07d}",
                    "street_number": 10,
                    "suite": "2A",
                    "address_info": "Instalación industrial",
                    **_archive_fields(site_id, config.counts.sites, reference),
                }


def generate_clients_sites(config: GeneratorConfig) -> dict[str, int | float | None]:
    """Insert clients, then sites; return the realized site-count statistics.

    Both tables must be empty. Histogram feasibility is checked before any
    writes. The caller must exclusively control the benchmark database.
    """
    # Import the real application models only when executing a generation run.
    from compliance.db.models import Client, Site

    if config.counts.clients > MAX_CLIENTS:
        raise ValueError(f"Client count exceeds synthetic NIF capacity ({MAX_CLIENTS})")
    rng = database_rng(config.database_seed, DatabaseStream.CLIENTS_SITES)
    histogram = build_cardinality_histogram(
        "sites_per_client", config.counts.clients, config.counts.sites, rng
    )
    statistics = histogram_statistics(histogram, minimum=1)
    with open_benchmark_database([Client.__table__, Site.__table__]) as database:
        for table, rows, expected in (
            (Client.__table__, _client_rows(config), config.counts.clients),
            (Site.__table__, _site_rows(config, histogram, rng), config.counts.sites),
        ):
            inserted = 0
            for batch in batched(rows, config.batch_size):
                inserted += database.insert_batch(table, list(batch))
                logger.info("%s: %s/%s inserted", table.name, inserted, expected)
            if inserted != expected:
                raise RuntimeError(
                    f"{table.name}: inserted {inserted}, expected {expected}"
                )
        if config.counts.sites:
            database.synchronize_sequence(Site.__table__)
    return statistics
