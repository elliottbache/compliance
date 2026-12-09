"""Persist dataset metadata and use consistent decimal-MB attachment names."""

import json
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from scalability.dataset_generator import __version__
from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.generators.attachments.catalogue import sha256_file

MB = 1_000_000


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Publish complete JSON atomically; do not expose a partial document."""
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".manifest-", delete=False
    ) as file:
        temporary = Path(file.name)
        try:
            json.dump(data, file, indent=2, allow_nan=False, ensure_ascii=False)
            file.write("\n")
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def attachment_manifest_mb(
    manifest: dict[str, Any], stats: dict[str, Any]
) -> dict[str, Any]:
    """Convert legacy storage totals; retain the exact internal byte statistics."""
    result = dict(manifest)
    for old, new in (
        ("mapping", "attachment_mapping_mb"),
        ("base_collection", "attachment_references_mb"),
    ):
        if old + "_bytes" in result:
            value = result.pop(old + "_bytes") / MB
        else:
            value = result.pop(old + "_mb")
        result.pop(old + "_mb", None)
        result[new] = value
    # The legacy physical total includes the references; the new field does not.
    result["attachments_mb"] = (
        stats["logical_bytes"] / MB if result["storage_mode"] == "real" else 0.0
    )
    result.pop("physical_attachment_bytes", None)
    result.pop("physical_attachment_mb", None)
    result["total_attachment_size_mb"] = stats["logical_bytes"] / MB
    for key in (
        "logical_bytes",
        "logical_mb",
        "sampled_size_bytes",
        "realized_size_bytes",
        "sampled_quantile_bin_bytes",
    ):
        result.pop(key, None)
    for key in ("sampled", "realized"):
        result[key + "_size_mb"] = {
            name: value / MB if value is not None else None
            for name, value in stats[key + "_size_bytes"].items()
        }
    result["sampled_quantile_bin_mb"] = stats["sampled_quantile_bin_bytes"] / MB
    result["sampled_size_histogram"] = stats["sampled_size_histogram"]
    return result


def dataset_manifest(
    config: GeneratorConfig,
    report: dict[str, Any],
    *,
    started_at: datetime,
    completed_at: datetime,
    generation_seconds: float,
    validation_seconds: float,
    figures: list[str],
) -> dict[str, Any]:
    """Build the initial dataset's reproducibility record, without credentials."""
    nominal = load_config(
        Path(__file__).resolve().parents[1] / "configs" / f"{config.stage}.yaml"
    )
    counts = config.counts.model_dump()
    targets = nominal.counts.model_dump()
    directory = config.output_directory / "datasets" / config.dataset_name
    files = [
        config.output_directory / "attachments" / "catalogue.json",
        directory / "attachment_manifest.json",
        directory / "attachment_mapping.npy",
    ]
    return {
        "format_version": 1,
        "generator_version": __version__,
        "dataset_name": config.dataset_name,
        "stage": config.stage,
        "configuration": config.model_dump(mode="json"),
        "nominal_stage_counts": targets,
        "stage_population_fractions": {
            key: counts[key] / value if value else None
            for key, value in targets.items()
        },
        "record_counts": report["record_counts"],
        "relationship_distributions": report["relationship_distributions"],
        "statistics": report["statistics"],
        "storage_mb": report["storage_mb"],
        "validation": {key: report[key] for key in ("valid", "errors", "warnings")},
        "attachment_artifacts": [
            {
                "path": path.relative_to(config.output_directory).as_posix(),
                "sha256": sha256_file(path),
            }
            for path in files
        ],
        "figures": figures,
        "generation": {
            "started_at": started_at.isoformat(),
            "completed_at": completed_at.isoformat(),
            "generation_seconds": generation_seconds,
            "validation_seconds": validation_seconds,
            "elapsed_seconds": (completed_at - started_at).total_seconds(),
        },
    }
