"""Attachment planning, relational integrity and storage-mode tests."""

import hashlib
import json
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    create_engine,
    select,
)

from scalability.dataset_generator.config import (
    GeneratorConfig,
    StorageLimits,
    load_config,
)
from scalability.dataset_generator.database import (
    BenchmarkDatabase,
    BenchmarkDatabaseError,
)
from scalability.dataset_generator.distributions import conditional_link_histograms
from scalability.dataset_generator.generators.attachments import records as gen
from scalability.dataset_generator.generators.attachments.catalogue import (
    FORMATS,
    MIME_TYPES,
    AttachmentCatalogue,
    AttachmentFile,
    attachment_id,
    relative_path,
    sha256_file,
    target_sizes,
)

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "development.yaml"


@pytest.mark.parametrize(
    "capacities,total",
    [
        ([3, 5, 6, 8, 10, 100], 198),
        ([0, 0, 0, 0, 0, 100000], 150000),
        ([20, 20, 20, 20, 20, 20], 100),
        ([0, 0, 0, 0, 0, 0], 0),
        ([100, 0, 0, 0, 0, 0], 0),
    ],
)
def test_conditional_histograms(capacities: list[int], total: int) -> None:
    caps = np.array(capacities, dtype=np.int64)
    a = conditional_link_histograms(caps, total, np.random.default_rng(42))
    b = conditional_link_histograms(caps, total, np.random.default_rng(42))
    np.testing.assert_array_equal(a, b)
    np.testing.assert_array_equal(a.sum(axis=1), caps)
    assert int(a.sum(axis=0) @ np.arange(6)) == total
    assert np.all(a >= 0)
    assert np.all(np.triu(a, 1) == 0)


@pytest.mark.parametrize(
    "caps,total",
    [
        ([10, 0, 0, 0, 0, 0], 1),
        ([0, 3, 0, 0, 0, 0], 2),
        ([0, 0, 0, 0, 0, 10], 51),
        ([1, 2], 0),
        ([-1, 0, 0, 0, 0, 0], 0),
        ([0, 0, 0, 0, 0, 10], -1),
    ],
)
def test_infeasible_links(caps: list[int], total: int) -> None:
    with pytest.raises(ValueError):
        conditional_link_histograms(np.array(caps), total, np.random.default_rng(1))


def _catalogue(directory: Path) -> AttachmentCatalogue:
    """Metadata-only fixtures except a small TXT file used in real-mode tests."""
    directory.mkdir(parents=True, exist_ok=True)
    entries = []
    for fmt in FORMATS:
        for i, size in enumerate(target_sizes()):
            name = attachment_id(fmt, i)
            path = relative_path(fmt, i)
            digest = hashlib.sha256(name.encode()).hexdigest()
            if fmt == "txt" and i == 0:
                file = directory / path
                file.parent.mkdir(exist_ok=True)
                file.write_bytes(b"a" * size)
                digest = sha256_file(file)
            entries.append(
                AttachmentFile(
                    format=fmt,
                    size_index=i,
                    variant=0,
                    payload_id=name,
                    path=path,
                    mime_type=MIME_TYPES[fmt],
                    target_size_bytes=size,
                    actual_size_bytes=size,
                    sha256=digest,
                )
            )
    catalogue = AttachmentCatalogue(attachment_seed=43, files=tuple(entries))
    catalogue.save(directory)
    return catalogue


@pytest.fixture
def config(tmp_path: Path) -> GeneratorConfig:
    return load_config(CONFIG).model_copy(
        update={"output_directory": tmp_path, "batch_size": 7}
    )


def test_mapping_matches_scalar_nearest(config: GeneratorConfig) -> None:
    catalogue = _catalogue(config.output_directory / "attachments")
    samples = list(
        gen._file_mapping_batches(catalogue, 1000, 23, np.random.default_rng(42))
    )
    assert sum(len(batch) for batch, _ in samples) == 1000
    for batch, sizes in samples:
        assert batch.dtype == np.uint8
        for index, size in zip(batch, sizes, strict=True):
            entry = catalogue.files[int(index)]
            assert entry == catalogue.nearest(entry.format, float(size))


def test_mapping_statistics_and_reproducibility(config: GeneratorConfig) -> None:
    catalogue = _catalogue(config.output_directory / "attachments")
    a, b = config.output_directory / "a.npy", config.output_directory / "b.npy"
    first = gen._plan_mapping(config, catalogue, a)
    second = gen._plan_mapping(config, catalogue, b)
    assert first == second
    assert sha256_file(a) == sha256_file(b)
    mapping = np.load(a, mmap_mode="r", allow_pickle=False)
    assert mapping.shape == (3080,)
    assert mapping.dtype == np.uint8
    assert first["logical_bytes"] == sum(
        catalogue.files[int(i)].actual_size_bytes for i in mapping
    )
    assert sum(first["format_counts"].values()) == 3080
    assert sum(first["file_counts"]) == 3080


@pytest.mark.parametrize("mode,expected", [("simulated", 1000), ("real", 3000)])
def test_physical_storage(config: GeneratorConfig, mode: str, expected: int) -> None:
    config = config.model_copy(update={"storage_mode": mode})
    assert (
        gen._check_storage(config, 1000, 2000, 100, config.output_directory) == expected
    )


def test_storage_limits(config: GeneratorConfig) -> None:
    limits = StorageLimits(total_dataset_gb=1, attachment_storage_gb=0.1)
    restricted = config.model_copy(update={"limits": limits, "storage_mode": "real"})
    with pytest.raises(ValueError, match="attachment storage"):
        gen._check_storage(restricted, 10**8, 1000, 100, config.output_directory)
    restricted = config.model_copy(update={"limits": StorageLimits(total_dataset_gb=1)})
    with pytest.raises(ValueError, match="total dataset"):
        gen._check_storage(restricted, 10**9, 0, 100, config.output_directory)


def test_copy_integrity_and_no_overwrite(tmp_path: Path) -> None:
    source, target = tmp_path / "source", tmp_path / "target"
    source.write_bytes(b"evidence")
    gen._copy_verified(source, target, 8, sha256_file(source))
    assert target.read_bytes() == source.read_bytes()
    assert source.stat().st_ino != target.stat().st_ino
    with pytest.raises(FileExistsError):
        gen._copy_verified(source, target, 8, sha256_file(source))
    with pytest.raises(ValueError, match="integrity"):
        gen._copy_verified(source, tmp_path / "bad", 8, "0" * 64)


def _tables() -> tuple[Table, Table, Table, Table]:
    """Equivalent subset of the production schema, with composite foreign keys."""
    metadata = MetaData()
    c = Table(
        "certifications",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("inspection_date", Date),
        Column("resolution_date", Date),
        Column("archived_at", DateTime(timezone=True)),
        Column("archive_reason", String),
    )
    f = Table(
        "findings",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("certification_id", ForeignKey(c.c.id), nullable=False),
        UniqueConstraint("id", "certification_id"),
    )
    a = Table(
        "attachments",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("certification_id", ForeignKey(c.c.id), nullable=False),
        Column("file_name", String(300)),
        Column("file_path", String(300)),
        Column("description", String(80)),
        Column("uploaded_at", DateTime(timezone=True)),
        Column("archived_at", DateTime(timezone=True)),
        Column("archive_reason", String),
        UniqueConstraint("id", "certification_id"),
    )
    links = Table(
        "finding_attachments",
        metadata,
        Column("finding_id", Integer, primary_key=True),
        Column("attachment_id", Integer, primary_key=True),
        Column("certification_id", ForeignKey(c.c.id), nullable=False),
        ForeignKeyConstraint(
            ["finding_id", "certification_id"], [f.c.id, f.c.certification_id]
        ),
        ForeignKeyConstraint(
            ["attachment_id", "certification_id"], [a.c.id, a.c.certification_id]
        ),
    )
    return c, f, a, links


def _populate(connection: Any, c: Table, f: Table, config: GeneratorConfig) -> None:
    counts = config.counts
    with connection.begin():
        connection.execute(
            c.insert(),
            [
                {
                    "id": i,
                    "inspection_date": date(2025, 12, 1),
                    "resolution_date": date(2025, 12, 15) if i % 2 else None,
                    "archived_at": (
                        datetime(2026, 1, 1, tzinfo=UTC) if i % 3 == 0 else None
                    ),
                    "archive_reason": "Historical" if i % 3 == 0 else None,
                }
                for i in range(1, counts.certifications + 1)
            ],
        )
        # Include parents with zero/one/few findings; preserve exact total.
        distribution = [0, 1, 2, 3, 4, 5] + [10] * (counts.certifications - 6)
        for i in range(counts.findings - sum(distribution)):
            distribution[6 + i % (counts.certifications - 6)] += 1
        rows = []
        for i, n in enumerate(distribution, start=1):
            for _ in range(n):
                rows.append({"id": len(rows) + 1, "certification_id": i})
        connection.execute(f.insert(), rows)


def _run(
    config: GeneratorConfig,
    *,
    corrupt: bool = False,
    real_fixture: bool = False,
    verify_pool: bool = False,
) -> tuple[dict[str, Any], list[Any], list[Any]]:
    c, f, a, links = _tables()
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.commit()
        c.metadata.create_all(connection)
        connection.commit()
        _populate(connection, c, f, config)
        if corrupt:
            with connection.begin():
                connection.execute(f.delete().where(f.c.id == 1))
        database = BenchmarkDatabase(connection, frozenset((a, links)))
        with (
            patch.object(gen, "open_benchmark_database") as opening,
            patch.object(database, "synchronize_sequence") as sequence,
        ):
            opening.return_value.__enter__.return_value = database
            if verify_pool:
                stats = gen._generate_attachment_records(config, c, f, a, links)
            else:
                # Fixtures describe 160 files but only the small TXT file is materialized.
                with patch.object(AttachmentCatalogue, "verify"):
                    if real_fixture:
                        # Make real-copy test small and deterministic.
                        def small_batches(
                            catalogue: AttachmentCatalogue,
                            count: int,
                            batch_size: int,
                            rng: Any,
                        ) -> Any:
                            del rng
                            index = next(
                                i
                                for i, e in enumerate(catalogue.files)
                                if e.format == "txt" and e.size_index == 0
                            )
                            for start in range(0, count, batch_size):
                                n = min(batch_size, count - start)
                                yield np.full(n, index, dtype=np.uint8), np.full(
                                    n, 100000.0
                                )

                        with patch.object(gen, "_file_mapping_batches", small_batches):
                            stats = gen._generate_attachment_records(
                                config, c, f, a, links
                            )
                    else:
                        stats = gen._generate_attachment_records(config, c, f, a, links)
            sequence.assert_called_once_with(a)
        attachments = database.fetch_rows(select(a).order_by(a.c.id))
        links = database.fetch_rows(
            select(links).order_by(links.c.attachment_id, links.c.finding_id)
        )
    engine.dispose()
    return stats, attachments, links


def test_simulated_relational_generation(config: GeneratorConfig) -> None:
    catalogue = _catalogue(config.output_directory / "attachments")
    manifest, attachments, links = _run(config)
    directory = config.output_directory / "datasets" / config.dataset_name
    assert len(attachments) == 3080
    assert len(links) == 4620
    assert not (directory / "storage").exists()
    assert not (directory / ".attachments_incomplete").exists()
    assert manifest == json.loads((directory / gen.MANIFEST_NAME).read_text())
    assert sha256_file(directory / gen.MAPPING_NAME) == manifest["mapping_sha256"]
    mapping = np.load(directory / gen.MAPPING_NAME)
    assert (
        manifest["attachment_references_mb"]
        == sum(e.actual_size_bytes for e in catalogue.files) / 1e6
    )
    assert manifest["attachments_mb"] == 0
    assert manifest["finding_links_per_attachment"]["mean"] == 1.5
    assert len({(f, a) for f, a, _ in links}) == len(links)
    assert max(Counter(a for _, a, _ in links).values()) <= 5
    for i, (
        attachment,
        cert,
        name,
        path,
        description,
        uploaded,
        archived,
        reason,
    ) in enumerate(attachments):
        assert attachment == i + 1
        assert Path(path).suffix == Path(catalogue.files[int(mapping[i])].path).suffix
        assert Path(path).stem == name
        assert description in gen.DESCRIPTIONS
        assert (
            date(2025, 12, 1)
            <= uploaded.date()
            <= (date(2025, 12, 15) if cert % 2 else config.reference_date)
        )
        assert (archived is not None) == (cert % 3 == 0)
        assert (reason is not None) == (archived is not None)
    # Re-running against even an empty database cannot overwrite the output.
    with pytest.raises(FileExistsError):
        _run(config)


def test_real_storage_generation(config: GeneratorConfig) -> None:
    catalogue = _catalogue(config.output_directory / "attachments")
    counts = config.counts.model_copy(
        update={
            "certifications": 8,
            "findings": 80,
            "attachments": 40,
            "finding_attachment_links": 60,
        }
    )
    config = config.model_copy(update={"storage_mode": "real", "counts": counts})
    manifest, attachments, _ = _run(config, real_fixture=True)
    directory = config.output_directory / "datasets" / config.dataset_name / "storage"
    assert manifest["total_attachment_size_mb"] == 40 * 100000 / 1e6
    assert manifest["attachments_mb"] == manifest["total_attachment_size_mb"]
    assert len(list(directory.iterdir())) == len(attachments)
    source = (
        config.output_directory / "attachments" / catalogue.nearest("txt", 100000).path
    )
    for row in attachments:
        path = Path(row[3])
        assert path.stat().st_ino != source.stat().st_ino
        assert sha256_file(path) == sha256_file(source)


def test_bad_prerequisites_fail_before_mapping(config: GeneratorConfig) -> None:
    _catalogue(config.output_directory / "attachments")
    with pytest.raises(BenchmarkDatabaseError):
        _run(config, corrupt=True)
    assert not (
        config.output_directory / "datasets" / config.dataset_name / gen.MAPPING_NAME
    ).exists()


def test_real_budget_rejected_before_records(config: GeneratorConfig) -> None:
    _catalogue(config.output_directory / "attachments")
    config = config.model_copy(
        update={"storage_mode": "real", "limits": StorageLimits(total_dataset_gb=3)}
    )
    with pytest.raises(ValueError, match="total dataset"):
        _run(config)
    directory = config.output_directory / "datasets" / config.dataset_name
    assert not (directory / gen.MAPPING_NAME).exists()
    assert not (directory / "storage").exists()


def test_empty_mapping(config: GeneratorConfig) -> None:
    catalogue = _catalogue(config.output_directory / "attachments")
    counts = config.counts.model_copy(
        update={"attachments": 0, "finding_attachment_links": 0}
    )
    config = config.model_copy(update={"counts": counts})
    path = config.output_directory / "empty.npy"
    stats = gen._plan_mapping(config, catalogue, path)
    assert np.load(path).shape == (0,)
    assert stats["logical_bytes"] == 0
    assert stats["realized_size_bytes"]["mean"] is None
    assert stats["sampled_size_bytes"]["p95"] is None


def test_catalogue_seed_mismatch(config: GeneratorConfig) -> None:
    _catalogue(config.output_directory / "attachments")
    c, f, a, links = _tables()
    config = config.model_copy(update={"attachment_seed": 44})
    with pytest.raises(ValueError, match="seed"):
        gen._generate_attachment_records(config, c, f, a, links)


def test_sampled_and_realized_percentiles(config: GeneratorConfig) -> None:
    catalogue = _catalogue(config.output_directory / "attachments")
    path = config.output_directory / "mapping.npy"
    stats = gen._plan_mapping(config, catalogue, path)
    mapping = np.load(path)
    sizes = np.array(
        [catalogue.files[int(index)].actual_size_bytes for index in mapping]
    )
    assert stats["realized_size_bytes"]["p95"] == int(
        np.sort(sizes)[(95 * len(sizes) + 99) // 100 - 1]
    )
    assert stats["sampled_quantile_bin_bytes"] == 100_000


def test_interrupted_generation_leaves_incomplete_marker(
    config: GeneratorConfig,
) -> None:
    _catalogue(config.output_directory / "attachments")
    with (
        patch.object(gen, "_write_records", side_effect=RuntimeError("interrupted")),
        pytest.raises(RuntimeError, match="interrupted"),
    ):
        _run(config)
    directory = config.output_directory / "datasets" / config.dataset_name
    assert (directory / ".attachments_incomplete").exists()
    assert (directory / gen.MAPPING_NAME).exists()
    assert not (directory / gen.MANIFEST_NAME).exists()
    with pytest.raises(FileExistsError):
        _run(config)


def test_common_parameter_calibration() -> None:
    capacities = np.array([100_000] * 6, dtype=np.int64)
    hist = conditional_link_histograms(capacities, 600_000, np.random.default_rng(42))
    # P(k=1)/P(k=0) = 2(1-p) for every nonzero cap, up to sampling noise.
    ratios = hist[1:, 1] / hist[1:, 0]
    assert np.ptp(ratios) < 0.06
