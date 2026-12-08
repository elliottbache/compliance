"""Command-line entry point for the dataset generator."""

import argparse

from scalability.dataset_generator import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m scalability.dataset_generator",
        description="Generate synthetic Compliance benchmark datasets.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=__version__,
    )

    parser.parse_args(argv)
    parser.print_help()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
