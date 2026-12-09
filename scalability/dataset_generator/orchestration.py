"""Run the generator sequentially and publish a validated initial dataset."""

import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

from sqlalchemy import select

from scalability.dataset_generator.cleanup import managed_output
from scalability.dataset_generator.config import GeneratorConfig
from scalability.dataset_generator.database import (
    BenchmarkDatabaseError,
    open_benchmark_reader,
)
from scalability.dataset_generator.figures import generate_figures
from scalability.dataset_generator.generators import (
    audit,
    certifications_findings,
    certifiers,
    clients_sites,
    rag,
    regulations_rules,
    users,
)
from scalability.dataset_generator.generators.attachments import files, records
from scalability.dataset_generator.generators.attachments.catalogue import (
    FORMATS,
    load_catalogue,
    target_sizes,
)
from scalability.dataset_generator.manifest import dataset_manifest, write_json
from scalability.dataset_generator.sizing import estimate_database_bytes
from scalability.dataset_generator.validation import _tables, validate_dataset

logger = logging.getLogger(__name__)
GB = 1_000_000_000
MARKER = ".generation_incomplete"


def preflight(config: GeneratorConfig) -> Path:
    root = managed_output(config.output_directory)
    datasets = root / "datasets"
    if datasets.exists() and any(datasets.iterdir()):
        raise FileExistsError("Existing dataset output; use --clean first")
    with open_benchmark_reader() as connection:
        for table in _tables().values():
            if (
                connection.execute(select(1).select_from(table).limit(1)).first()
                is not None
            ):
                raise BenchmarkDatabaseError(
                    f"Benchmark table is not empty: {table.name}; use --clean first"
                )
    pool = root / "attachments"
    if pool.exists():
        catalogue = load_catalogue(pool)
        if catalogue.attachment_seed != config.attachment_seed:
            raise ValueError("Existing attachment references have a different seed")
        reference_bytes = sum(entry.actual_size_bytes for entry in catalogue.files)
        new_reference_bytes = 0
    else:
        reference_bytes = len(FORMATS) * sum(
            min(100_000_000, int(size * 1.02 + 1)) for size in target_sizes()
        )
        new_reference_bytes = reference_bytes + 500_000_000
    database_bytes = estimate_database_bytes(config.counts)
    mapping_bytes = config.counts.attachments + 4096
    limits = config.limits
    if database_bytes > (limits.database_gb or limits.total_dataset_gb) * GB:
        raise ValueError("Preliminary database estimate exceeds storage allocation")
    if reference_bytes > (limits.attachment_storage_gb or limits.total_dataset_gb) * GB:
        raise ValueError("Attachment references exceed storage allocation")
    if database_bytes + reference_bytes + mapping_bytes > limits.total_dataset_gb * GB:
        raise ValueError(
            "Preliminary dataset estimate exceeds total storage allocation"
        )
    # Real file volume is checked exactly by the attachment planner before copying.
    if config.storage_mode == "real":
        estimated_copies = config.counts.attachments * 5_000_000
        logger.info(
            "Estimated individual attachment volume: %.3f GB; exact volume checked during planning",
            estimated_copies / GB,
        )
        if (
            reference_bytes + estimated_copies
            > (limits.attachment_storage_gb or limits.total_dataset_gb) * GB
        ):
            raise ValueError(
                "Preliminary real attachment estimate exceeds storage allocation"
            )
        if (
            database_bytes + reference_bytes + mapping_bytes + estimated_copies
            > limits.total_dataset_gb * GB
        ):
            raise ValueError(
                "Preliminary real dataset estimate exceeds total storage allocation"
            )
    else:
        estimated_copies = 0
    # A configured output directory may be on another filesystem or may not
    # exist yet. Check the nearest existing ancestor on the output filesystem.
    disk_path = root
    while not disk_path.exists():
        disk_path = disk_path.parent
    if (
        shutil.disk_usage(disk_path).free
        < database_bytes + new_reference_bytes + mapping_bytes + estimated_copies
    ):
        raise ValueError("Insufficient free space for preliminary dataset estimate")
    return datasets / config.dataset_name


def _validate_and_plot(
    config: GeneratorConfig, directory: Path
) -> tuple[dict[str, Any], list[str]]:
    report = validate_dataset(config)
    write_json(directory / "validation_report.json", report)
    if not report["valid"]:
        return report, []
    return report, generate_figures(report, directory)


def validate_existing(config: GeneratorConfig) -> dict[str, Any]:
    root = managed_output(config.output_directory)
    directory = root / "datasets" / config.dataset_name
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Missing or unsafe dataset output directory")
    report, _ = _validate_and_plot(config, directory)
    return report


def generate_dataset(config: GeneratorConfig) -> dict[str, Any]:
    """Leave the incomplete marker on any generation or validation failure."""
    directory = preflight(config)
    directory.mkdir(parents=True, exist_ok=False)
    marker = directory / MARKER
    marker.touch(exist_ok=False)
    started_at = datetime.now(UTC)
    started = perf_counter()
    stages = (
        ("Attachment files", files.generate_attachment_files),
        ("Clients and sites", clients_sites.generate_clients_sites),
        ("Users", users.generate_users),
        ("Certifiers", certifiers.generate_certifiers),
        ("Regulations and rules", regulations_rules.generate_regulations_rules),
        (
            "Certifications and findings",
            certifications_findings.generate_certifications_findings,
        ),
        ("Attachment records and links", records.generate_attachment_records),
        ("RAG dataset", rag.generate_rag),
        ("Historical audit events", audit.generate_audit),
    )
    for index, (label, generate) in enumerate(stages, start=1):
        logger.info("[%s/10] %s", index, label)
        generate(config)
    generation_seconds = perf_counter() - started
    logger.info("[10/10] Independent validation")
    validating = perf_counter()
    report, figures = _validate_and_plot(config, directory)
    validation_seconds = perf_counter() - validating
    if not report["valid"]:
        return report
    manifest = dataset_manifest(
        config,
        report,
        started_at=started_at,
        completed_at=datetime.now(UTC),
        generation_seconds=generation_seconds,
        validation_seconds=validation_seconds,
        figures=figures,
    )
    write_json(directory / "dataset_manifest.json", manifest)
    marker.unlink()
    logger.info("Dataset manifest written: %s", directory / "dataset_manifest.json")
    return report
