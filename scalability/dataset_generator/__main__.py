"""Command-line entry point for the dataset generator."""

import argparse
import sys
from pathlib import Path

import yaml

from scalability.dataset_generator import __version__
from scalability.dataset_generator.config import load_config
from scalability.dataset_generator.sizing import estimate_database_bytes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m scalability.dataset_generator",
        description="Generate synthetic Compliance benchmark datasets.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--config",
        type=Path,
        help="YAML dataset configuration to validate and inspect.",
    )
    args = parser.parse_args(argv)

    if args.config is None:
        parser.print_help()
        return 0

    try:
        config = load_config(args.config)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        parser.error(str(exc))

    print(f"Dataset: {config.dataset_name}")
    print(f"Stage: {config.stage}")
    print(f"Reference date: {config.reference_date}")
    print(f"Storage mode: {config.storage_mode}")
    print("\nTarget counts:")
    for name, count in config.counts.model_dump().items():
        print(f"  {name}: {count:,}")

    print("\nTarget relationship means:")
    for name, mean in config.counts.relationship_means().items():
        value = f"{mean:.4f}" if mean is not None else "N/A"
        print(f"  {name}: {value}")

    estimated_gb = estimate_database_bytes(config.counts) / 1_000_000_000
    print(f"\nEstimated database size: {estimated_gb:.3f} GB")
    print("Configuration validated. No data generated.")

    limit = config.limits.database_gb or config.limits.total_dataset_gb
    if estimated_gb > limit:
        print(
            f"WARNING: preliminary database estimate exceeds the {limit:g} GB "
            "allocation. Attachment payloads and working space are not included.",
            file=sys.stderr,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
