"""Command-line entry point for the dataset generator."""

import argparse
import json
import logging
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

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
        "--config", type=Path, help="YAML dataset configuration (optional for cleanup)."
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--generate", action="store_true", help="Generate and validate the dataset."
    )
    actions.add_argument(
        "--validate", action="store_true", help="Validate and plot an existing dataset."
    )
    actions.add_argument(
        "--clean",
        action="store_true",
        help="Empty the benchmark database and remove dataset output.",
    )
    args = parser.parse_args(argv)
    if args.clean:
        from scalability.dataset_generator.cleanup import clean_dataset

        try:
            if args.config is None:
                clean_dataset()
            else:
                clean_dataset(load_config(args.config))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            parser.error(str(exc))
        return 0
    if (args.generate or args.validate) and args.config is None:
        parser.error("--generate and --validate require --config")

    if args.config is None:
        parser.print_help()
        return 0

    try:
        config = load_config(args.config)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        parser.error(str(exc))

    if args.generate or args.validate:
        from scalability.dataset_generator.orchestration import (
            generate_dataset,
            validate_existing,
        )

        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
        report = (
            generate_dataset(config) if args.generate else validate_existing(config)
        )
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if report["valid"] else 1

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
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    raise SystemExit(main())
