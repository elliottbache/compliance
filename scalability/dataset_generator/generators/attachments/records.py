"""Generate attachment records and their within-certification associations.

Run against the dedicated benchmark database with exclusive access. A failure
may leave committed batches and incomplete output; do not resume in place.
"""

import json
import logging
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from numpy.random import Generator, SeedSequence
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
    conditional_link_histograms,
    histogram_statistics,
    iter_cardinality_batches,
    sample_attachment_sizes_mb,
)
from scalability.dataset_generator.generators.attachments.catalogue import (
    CATALOGUE_NAME,
    FORMATS,
    AttachmentCatalogue,
    load_catalogue,
    sha256_file,
)
from scalability.dataset_generator.manifest import attachment_manifest_mb
from scalability.dataset_generator.randomness import AttachmentStream, attachment_rng
from scalability.dataset_generator.sizing import estimate_database_bytes

logger = logging.getLogger(__name__)
FORMAT_PROBABILITIES = (0.2, 0.3, 0.3, 0.1, 0.1)
DESCRIPTIONS = (
    "Estado de equipos y evidencias de inspección",
    "Documentación justificativa de la inspección",
    "Registros de mantenimiento y medidas correctoras",
    "Evidencias de calibración de instrumentos",
    "Registros de verificación de instalaciones",
)
MAPPING_NAME = "attachment_mapping.npy"
MANIFEST_NAME = "attachment_manifest.json"


def _metadata_rng(config: GeneratorConfig, substream: int) -> Generator:
    # Separate cardinality, file selection and record metadata so planning can
    # be repeated without depending on the order of other random operations.
    return np.random.default_rng(
        SeedSequence(
            config.attachment_seed,
            spawn_key=(1, int(AttachmentStream.METADATA), substream),
        )
    )


def _certification_batches(
    database: BenchmarkDatabase,
    certifications: Table,
    findings: Table,
    config: GeneratorConfig,
) -> Iterator[list[tuple[Any, ...]]]:
    """Keyset batches; group finding IDs only for the current certification range."""
    c, f = certifications.c, findings.c
    next_cert = next_finding = 1
    reference = datetime.combine(config.reference_date, time.min, tzinfo=UTC)
    while True:
        parents = database.fetch_rows(
            select(
                c.id,
                c.inspection_date,
                c.resolution_date,
                c.archived_at,
                c.archive_reason,
            )
            .where(c.id >= next_cert)
            .order_by(c.id)
            .limit(config.batch_size)
        )
        if not parents:
            break
        last = parents[-1][0]
        groups = database.fetch_rows(
            select(f.certification_id, func.min(f.id), func.max(f.id), func.count())
            .where(f.certification_id >= next_cert, f.certification_id <= last)
            .group_by(f.certification_id)
            .order_by(f.certification_id)
        )
        ranges = {row[0]: row[1:] for row in groups}
        result = []
        for cert_id, inspection, resolution, archived, reason in parents:
            if (
                cert_id != next_cert
                or inspection is None
                or inspection >= config.reference_date
                or (
                    resolution is not None
                    and not inspection <= resolution <= config.reference_date
                )
            ):
                raise BenchmarkDatabaseError("Unexpected certification IDs or dates")
            if archived is not None:
                # SQLite test adapters may return naive UTC; PostgreSQL is aware.
                archived = archived if archived.tzinfo else archived.replace(tzinfo=UTC)
                if (
                    not datetime.combine(inspection, time.min, tzinfo=UTC)
                    <= archived
                    <= reference
                ):
                    raise BenchmarkDatabaseError(
                        "Unexpected certification archive date"
                    )
            first, final, count = ranges.pop(cert_id, (None, None, 0))
            if count and (
                first != next_finding or final - first + 1 != count or count > 50
            ):
                raise BenchmarkDatabaseError("Invalid contiguous finding ID range")
            result.append(
                (cert_id, inspection, resolution, archived, reason, next_finding, count)
            )
            next_cert += 1
            next_finding += count
        if ranges:
            raise BenchmarkDatabaseError("Unexpected finding parent")
        yield result
    if (
        next_cert - 1 != config.counts.certifications
        or next_finding - 1 != config.counts.findings
    ):
        raise BenchmarkDatabaseError("Unexpected certification or finding population")
    if database.fetch_rows(select(func.count()).select_from(findings)) != [
        (config.counts.findings,)
    ]:
        raise BenchmarkDatabaseError("Unexpected total finding count")


def _planned_batches(
    database: BenchmarkDatabase,
    certifications: Table,
    findings: Table,
    config: GeneratorConfig,
    histogram: IntArray,
) -> Iterator[tuple[list[tuple[Any, ...]], IntArray]]:
    rng = _metadata_rng(config, 0)
    cardinalities = iter_cardinality_batches(histogram, 0, config.batch_size, rng)
    for parents, counts in zip(
        _certification_batches(database, certifications, findings, config),
        cardinalities,
        strict=True,
    ):
        if len(parents) != len(counts):
            raise BenchmarkDatabaseError(
                "Certification batch does not match planned cardinalities"
            )
        yield parents, counts


def _capacity_counts(
    database: BenchmarkDatabase,
    certifications: Table,
    findings: Table,
    config: GeneratorConfig,
    histogram: IntArray,
) -> IntArray:
    result = np.zeros(6, dtype=np.int64)
    for parents, counts in _planned_batches(
        database, certifications, findings, config, histogram
    ):
        caps = np.array([min(5, row[-1]) for row in parents], dtype=np.int64)
        np.add.at(result, caps, counts)
    return result


def _file_mapping_batches(
    catalogue: AttachmentCatalogue, count: int, batch_size: int, rng: Generator
) -> Iterator[tuple[NDArray[np.uint8], NDArray[np.float64]]]:
    """Vectorized nearest-size selection; indexes refer to saved catalogue order."""
    indexes = []
    for fmt in FORMATS:
        ordered = sorted(
            (
                i
                for i, entry in enumerate(catalogue.files)
                if entry.format == fmt and entry.variant == 0
            ),
            key=lambda i: catalogue.files[i].actual_size_bytes,
        )
        indexes.append(np.array(ordered, dtype=np.uint8))
    sizes = np.array(
        [entry.actual_size_bytes for entry in catalogue.files], dtype=np.int64
    )
    for start in range(0, count, batch_size):
        length = min(batch_size, count - start)
        formats = rng.choice(len(FORMATS), size=length, p=FORMAT_PROBABILITIES)
        sampled = sample_attachment_sizes_mb(length, rng) * 1e6
        mapping = np.empty(length, dtype=np.uint8)
        for i, order in enumerate(indexes):
            mask = formats == i
            requested = sampled[mask]
            available = sizes[order]
            high = np.searchsorted(available, requested).clip(0, len(order) - 1)
            low = (high - 1).clip(0)
            nearest = np.where(
                requested - available[low] <= available[high] - requested, low, high
            )
            mapping[mask] = order[nearest]
        yield mapping, sampled


def _plan_mapping(
    config: GeneratorConfig, catalogue: AttachmentCatalogue, path: Path
) -> dict[str, Any]:
    if len(catalogue.files) > 256:
        raise ValueError("Attachment catalogue exceeds uint8 index capacity")
    count = config.counts.attachments
    mapping = np.lib.format.open_memmap(path, mode="w+", dtype=np.uint8, shape=(count,))
    frequencies = np.zeros(len(catalogue.files), dtype=np.int64)
    sampled_total = 0.0
    # Fixed 0.1 MB bins approximate sampled quantiles without retaining samples.
    sampled_histogram = np.zeros(1000, dtype=np.int64)
    sampled_min, sampled_max = float("inf"), 0.0
    position = 0
    for batch, sampled in _file_mapping_batches(
        catalogue, count, config.batch_size, _metadata_rng(config, 1)
    ):
        mapping[position : position + len(batch)] = batch
        position += len(batch)
        frequencies += np.bincount(batch, minlength=len(frequencies))
        sampled_total += float(sampled.sum())
        bins = np.minimum((sampled / 100_000).astype(np.int64), 999)
        sampled_histogram += np.bincount(bins, minlength=1000)
        sampled_min = min(sampled_min, float(sampled.min()))
        sampled_max = max(sampled_max, float(sampled.max()))
    mapping.flush()
    del mapping
    sizes = [entry.actual_size_bytes for entry in catalogue.files]
    logical = sum(int(n) * size for n, size in zip(frequencies, sizes, strict=True))
    occupied = [size for n, size in zip(frequencies, sizes, strict=True) if n]
    sampled_quantiles: dict[str, int | None] = {}
    realized_quantiles: dict[str, int | None] = {}
    order = np.argsort(sizes)
    cumulative_realized = np.cumsum(frequencies[order])
    cumulative_sampled = np.cumsum(sampled_histogram)
    for percentile in (50, 95, 99):
        rank = (percentile * count + 99) // 100
        key = f"p{percentile}"
        sampled_quantiles[key] = (
            100_000 * (int(np.searchsorted(cumulative_sampled, rank)) + 1)
            if count
            else None
        )
        realized_quantiles[key] = (
            sizes[int(order[np.searchsorted(cumulative_realized, rank)])]
            if count
            else None
        )
    return {
        "logical_bytes": logical,
        "sampled_size_bytes": {
            "mean": sampled_total / count if count else None,
            "minimum": sampled_min if count else None,
            "maximum": sampled_max if count else None,
            **sampled_quantiles,
        },
        "sampled_quantile_bin_bytes": 100_000,
        "sampled_size_histogram": sampled_histogram.tolist(),
        "realized_size_bytes": {
            "mean": logical / count if count else None,
            "minimum": min(occupied) if occupied else None,
            "maximum": max(occupied) if occupied else None,
            **realized_quantiles,
        },
        "file_counts": frequencies.tolist(),
        "format_counts": {
            fmt: sum(
                int(n)
                for n, entry in zip(frequencies, catalogue.files, strict=True)
                if entry.format == fmt
            )
            for fmt in FORMATS
        },
    }


def _check_storage(
    config: GeneratorConfig,
    pool_bytes: int,
    logical_bytes: int,
    mapping_bytes: int,
    directory: Path,
) -> int:
    copies = logical_bytes if config.storage_mode == "real" else 0
    physical = pool_bytes + copies
    database_estimate = estimate_database_bytes(config.counts)
    limits = config.limits
    if (
        limits.attachment_storage_gb is not None
        and physical > limits.attachment_storage_gb * 1e9
    ):
        raise ValueError("Planned attachment storage exceeds allocation")
    if limits.database_gb is not None and database_estimate > limits.database_gb * 1e9:
        raise ValueError("Estimated database size exceeds allocation")
    if physical + mapping_bytes + database_estimate > limits.total_dataset_gb * 1e9:
        raise ValueError("Estimated total dataset exceeds allocation")
    if copies > shutil.disk_usage(directory).free:
        raise ValueError("Insufficient free disk space for attachment copies")
    return physical


def _copy_verified(source: Path, destination: Path, size: int, digest: str) -> None:
    # Exclusive creation; neither hard links nor symlinks are used.
    with source.open("rb") as reader, destination.open("xb") as writer:
        shutil.copyfileobj(reader, writer, length=1024 * 1024)
    if destination.stat().st_size != size or sha256_file(destination) != digest:
        raise ValueError(f"Copied attachment integrity failure: {destination}")


def _insert(
    database: BenchmarkDatabase, table: Table, rows: list[dict[str, Any]]
) -> int:
    if database.insert_batch(table, rows) != len(rows):
        raise RuntimeError(f"Unexpected insertion count: {table.name}")
    return len(rows)


def _write_records(
    database: BenchmarkDatabase,
    certifications: Table,
    findings: Table,
    attachments: Table,
    links: Table,
    config: GeneratorConfig,
    catalogue: AttachmentCatalogue,
    directory: Path,
    pool: Path,
    histogram: IntArray,
    link_histograms: IntArray,
    rng: Generator,
) -> None:
    mapping = np.load(directory / MAPPING_NAME, mmap_mode="r", allow_pickle=False)
    metadata_rng = _metadata_rng(config, 2)
    # A separate draw stream for each capacity; assignment is independent of
    # the particular IDs selected for the links.
    streams = [
        iter(
            int(n)
            for batch in iter_cardinality_batches(
                link_histograms[c, : c + 1],
                0,
                config.batch_size,
                np.random.default_rng(
                    SeedSequence(
                        config.attachment_seed,
                        spawn_key=(1, int(AttachmentStream.FINDING_LINKS), c),
                    )
                ),
            )
            for n in batch
        )
        for c in range(6)
    ]
    reference = datetime.combine(config.reference_date, time.min, tzinfo=UTC)
    storage = directory / "storage"
    if config.storage_mode == "real":
        storage.mkdir()
    attachment_rows: list[dict[str, Any]] = []
    link_rows: list[dict[str, Any]] = []
    attachment_id = inserted = linked = 0

    def flush() -> None:
        nonlocal inserted, linked
        inserted += _insert(database, attachments, attachment_rows)
        attachment_rows.clear()
        for start in range(0, len(link_rows), config.batch_size):
            linked += _insert(
                database, links, link_rows[start : start + config.batch_size]
            )
        link_rows.clear()
        logger.info(
            "attachments %s/%s; links %s/%s",
            inserted,
            config.counts.attachments,
            linked,
            config.counts.finding_attachment_links,
        )

    for parents, counts in _planned_batches(
        database, certifications, findings, config, histogram
    ):
        for parent, count in zip(parents, counts, strict=True):
            cert_id, inspection, resolution, archived, reason, first, available = parent
            start = datetime.combine(inspection, time.min, tzinfo=UTC)
            end = min(
                reference,
                (
                    datetime.combine(resolution, time.max, tzinfo=UTC)
                    if resolution
                    else reference
                ),
                archived or reference,
            )
            seconds = int((end - start).total_seconds())
            cap = min(5, available)
            for _ in range(int(count)):
                attachment_id += 1
                entry = catalogue.files[int(mapping[attachment_id - 1])]
                name = f"evidencia_inspeccion_{attachment_id:09d}"
                destination = storage / (name + Path(entry.path).suffix)
                if config.storage_mode == "real":
                    _copy_verified(
                        pool / entry.path,
                        destination,
                        entry.actual_size_bytes,
                        entry.sha256,
                    )
                attachment_rows.append(
                    {
                        "id": attachment_id,
                        "certification_id": cert_id,
                        "file_name": name,
                        "file_path": destination.as_posix(),
                        "description": DESCRIPTIONS[
                            int(metadata_rng.integers(len(DESCRIPTIONS)))
                        ],
                        "uploaded_at": start
                        + timedelta(seconds=int(metadata_rng.integers(seconds + 1))),
                        "archived_at": archived,
                        "archive_reason": reason,
                    }
                )
                n = next(streams[cap])
                if n:
                    link_rows.extend(
                        {
                            "finding_id": first + int(finding_id),
                            "attachment_id": attachment_id,
                            "certification_id": cert_id,
                        }
                        for finding_id in rng.choice(available, size=n, replace=False)
                    )
                if (
                    len(attachment_rows) >= config.batch_size
                    or len(link_rows) >= config.batch_size
                ):
                    flush()
    if attachment_rows:
        flush()
    if (
        inserted != config.counts.attachments
        or linked != config.counts.finding_attachment_links
    ):
        raise RuntimeError("Unexpected final attachment or link insertion counts")
    if any(next(stream, None) is not None for stream in streams):
        raise RuntimeError("Unused finding-link cardinalities")
    for table, expected in ((attachments, inserted), (links, linked)):
        if database.fetch_rows(select(func.count()).select_from(table)) != [
            (expected,)
        ]:
            raise RuntimeError(f"Unexpected persisted count: {table.name}")
    if inserted:
        database.synchronize_sequence(attachments)


def generate_attachment_records(config: GeneratorConfig) -> dict[str, Any]:
    """Generate the full logical population; only real mode persists file copies."""
    from compliance.db.models import (
        Attachment,
        Certification,
        Finding,
        FindingAttachment,
    )

    return _generate_attachment_records(
        config,
        Certification.__table__,
        Finding.__table__,
        Attachment.__table__,
        FindingAttachment.__table__,
    )


def _generate_attachment_records(
    config: GeneratorConfig,
    certifications: Table,
    findings: Table,
    attachments: Table,
    links: Table,
) -> dict[str, Any]:
    pool = config.output_directory / "attachments"
    catalogue = load_catalogue(pool)
    if catalogue.attachment_seed != config.attachment_seed:
        raise ValueError("Attachment catalogue seed does not match configuration")
    catalogue.verify(pool)
    pool_bytes = sum(entry.actual_size_bytes for entry in catalogue.files)
    directory = config.output_directory / "datasets" / config.dataset_name
    counts = config.counts
    if (
        len(
            (
                directory
                / "storage"
                / f"inspection_evidence_{counts.attachments:09d}.docx"
            ).as_posix()
        )
        > 300
    ):
        raise ValueError("Generated attachment path exceeds database field length")
    histogram = build_cardinality_histogram(
        "attachments_per_certification",
        counts.certifications,
        counts.attachments,
        _metadata_rng(config, 3),
    )
    rng = attachment_rng(config.attachment_seed, AttachmentStream.FINDING_LINKS)
    with open_benchmark_database([attachments, links]) as database:
        # Reject obviously oversized datasets before scanning their prerequisites.
        _check_storage(config, pool_bytes, 0, counts.attachments + 128, pool)
        capacities = _capacity_counts(
            database, certifications, findings, config, histogram
        )
        if int(capacities.sum()) != counts.attachments:
            raise RuntimeError("Unexpected attachment capacity population")
        link_histograms = conditional_link_histograms(
            capacities, counts.finding_attachment_links, rng
        )
        directory.mkdir(parents=True, exist_ok=True)
        if any(
            (directory / name).exists()
            for name in (
                MAPPING_NAME,
                MANIFEST_NAME,
                "storage",
                ".attachments_incomplete",
            )
        ):
            raise FileExistsError(
                "Attachment output already exists; refusing to overwrite"
            )
        # Preflight uses a temporary mapping. No records are inserted before
        # calibration and capacity checks succeed.
        temporary = directory / (MAPPING_NAME + ".tmp")
        if temporary.exists():
            raise FileExistsError(temporary)
        try:
            if counts.attachments + 4096 > shutil.disk_usage(directory).free:
                raise ValueError("Insufficient disk space for attachment mapping")
            stats = _plan_mapping(config, catalogue, temporary)
            physical = _check_storage(
                config,
                pool_bytes,
                stats["logical_bytes"],
                temporary.stat().st_size,
                directory,
            )
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        marker = directory / ".attachments_incomplete"
        marker.touch(exist_ok=False)
        temporary.rename(directory / MAPPING_NAME)
        _write_records(
            database,
            certifications,
            findings,
            attachments,
            links,
            config,
            catalogue,
            directory,
            pool,
            histogram,
            link_histograms,
            rng,
        )
        manifest = {
            "format_version": 1,
            "dataset_name": config.dataset_name,
            "attachment_seed": config.attachment_seed,
            "database_seed": config.database_seed,
            "reference_date": config.reference_date.isoformat(),
            "batch_size": config.batch_size,
            "storage_mode": config.storage_mode,
            "catalogue_sha256": sha256_file(pool / CATALOGUE_NAME),
            "mapping_sha256": sha256_file(directory / MAPPING_NAME),
            "mapping_dtype": "uint8",
            "attachment_id_start": 1,
            "attachment_count": counts.attachments,
            "finding_attachment_link_count": counts.finding_attachment_links,
            "mapping_mb": (directory / MAPPING_NAME).stat().st_size / 1e6,
            "base_collection_mb": pool_bytes / 1e6,
            "physical_attachment_mb": physical / 1e6,
            "attachments_per_certification": histogram_statistics(histogram, 0),
            "finding_links_per_attachment": histogram_statistics(
                link_histograms.sum(axis=0), 0
            ),
            "capacity_counts": capacities.tolist(),
            "conditional_link_histograms": link_histograms.tolist(),
            "logical_mb": stats["logical_bytes"] / 1e6,
            "sampled_size_mb": {
                key: round(value / 1e6, 3) if value is not None else None
                for key, value in stats["sampled_size_bytes"].items()
            },
            "realized_size_mb": {
                key: round(value / 1e6, 3) if value is not None else None
                for key, value in stats["realized_size_bytes"].items()
            },
            "sampled_quantile_bin_mb": stats["sampled_quantile_bin_bytes"] / 1e6,
            "file_counts": stats["file_counts"],
            "format_counts": stats["format_counts"],
        }
        manifest = attachment_manifest_mb(manifest, stats)
        manifest_path = directory / MANIFEST_NAME
        with manifest_path.open("x", encoding="utf-8") as file:
            json.dump(manifest, file, indent=2)
            file.write("\n")
        marker.unlink()
    return manifest
