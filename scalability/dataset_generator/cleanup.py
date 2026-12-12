"""Explicit, confirmed cleanup of the dedicated benchmark database only."""

import shutil
from pathlib import Path

from sqlalchemy import Connection, create_engine, text
from sqlalchemy.pool import NullPool

from scalability.dataset_generator import database as db
from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.validation import _tables

CONFIG_DIRECTORY = Path(__file__).resolve().parents[1] / "configs"


def managed_output(root: Path) -> Path:
    """Use the configured directory; reject unsafe paths and symlinks."""
    absolute = root.absolute()
    for path in (absolute, *absolute.parents):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ValueError(f"Unsafe output directory: {path}")
    resolved = absolute.resolve()
    # Never treat the repository, home, working directory or their ancestors
    # as a disposable generator output root.
    repository = Path(__file__).resolve().parents[2]
    for protected in (repository, Path.home().resolve(), Path.cwd().resolve()):
        if resolved == protected or resolved in protected.parents:
            raise ValueError(f"Unsafe output directory: {resolved}")
    for path in (resolved / "datasets", resolved / "attachments"):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ValueError(f"Unsafe output directory: {path}")
    return resolved


def cleanup_output(config: GeneratorConfig | None = None) -> Path:
    """Resolve the explicit config or the common root of all dataset configs."""
    if config is not None:
        return managed_output(config.output_directory)
    paths = sorted((*CONFIG_DIRECTORY.glob("*.yaml"), *CONFIG_DIRECTORY.glob("*.yml")))
    if not paths:
        raise ValueError("No dataset configurations found; specify --config")
    roots = {managed_output(load_config(path).output_directory) for path in paths}
    if len(roots) != 1:
        raise ValueError(
            "Dataset configurations specify different output directories; "
            "specify --config for the dataset being removed"
        )
    return roots.pop()


def _cleanup_plan(connection: Connection) -> tuple[list[str], list[tuple[str, int]]]:
    """Verify every required privilege and owned sequence before truncation."""
    tables = sorted(_tables().values(), key=lambda table: table.name)
    names = [f'public."{table.name}"' for table in tables]
    sequences: list[tuple[str, int]] = []
    for table, name in zip(tables, names, strict=True):
        if not connection.execute(
            text("SELECT has_table_privilege(:name, 'TRUNCATE')"), {"name": name}
        ).scalar_one():
            raise db.BenchmarkDatabaseError(f"Missing TRUNCATE privilege on {name}")
        if "id" not in table.c or len(table.primary_key.columns) != 1:
            continue
        sequence = connection.execute(
            text("SELECT pg_get_serial_sequence(:name, 'id')"), {"name": name}
        ).scalar_one()
        if sequence is None:
            raise db.BenchmarkDatabaseError(f"Missing owned sequence for {name}")
        start, allowed = connection.execute(
            text(
                "SELECT seqstart, has_sequence_privilege(seqrelid, 'UPDATE') "
                "FROM pg_sequence WHERE seqrelid = CAST(:name AS regclass)"
            ),
            {"name": sequence},
        ).one()
        if not allowed:
            raise db.BenchmarkDatabaseError(
                f"Missing sequence UPDATE privilege: {sequence}"
            )
        sequences.append((sequence, int(start)))
    return names, sequences


def clean_dataset(config: GeneratorConfig | None = None) -> bool:
    """Return False if cancelled. Stop application and generators before use."""
    root = cleanup_output(config)
    datasets = root / "datasets"
    engine = create_engine(
        db._get_database_url(),
        poolclass=NullPool,
        hide_parameters=True,
        connect_args={"connect_timeout": 5},
    )
    try:
        with engine.connect() as connection:
            with connection.begin():
                db._verify_target(connection)
                db._verify_migrations(connection)
                names, sequences = _cleanup_plan(connection)
            print(
                f"Database: {db._get_database_name()} at {db.DATABASE_HOST}:{db.DATABASE_PORT}"
            )
            print("Empty tables: " + ", ".join(names))
            print(f"Remove all dataset-specific output: {datasets}")
            print(f"Preserve attachment references: {root / 'attachments'}")
            try:
                confirmed = input("Type CLEAN to continue: ") == "CLEAN"
            except EOFError:
                confirmed = False
            if not confirmed:
                print("Cleanup cancelled.")
                return False
            # Recheck after confirmation. RESTRICT prevents implicit cascading
            # into tables outside the explicitly approved application data set.
            if managed_output(root) != root:
                raise ValueError("Output directory changed during confirmation")
            with connection.begin():
                db._verify_target(connection)
                db._verify_migrations(connection)
                names, sequences = _cleanup_plan(connection)
                connection.execute(text("SET LOCAL lock_timeout = '5s'"))
                connection.execute(
                    text("TRUNCATE " + ", ".join(names) + " CONTINUE IDENTITY RESTRICT")
                )
            # setval requires UPDATE rather than sequence ownership. Reset only
            # after truncation commits; a failure is recoverable by rerunning clean.
            with connection.begin():
                for sequence, start in sequences:
                    connection.execute(
                        text("SELECT setval(CAST(:name AS regclass), :start, false)"),
                        {"name": sequence, "start": start},
                    )
            if datasets.exists():
                shutil.rmtree(datasets)
    finally:
        engine.dispose()
    print("Benchmark database and dataset-specific output cleaned.")
    return True
