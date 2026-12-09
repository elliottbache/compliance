"""Independent validation checks using the application tables in a local adapter."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from sqlalchemy import Connection, Table, create_engine, select, text

from scalability.dataset_generator import database as db
from scalability.dataset_generator import validation as v
from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.generators import (
    audit,
    certifications_findings,
    certifiers,
    clients_sites,
    rag,
    regulations_rules,
    users,
)
from scalability.dataset_generator.generators.attachments import records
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


@pytest.fixture
def dataset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Connection, GeneratorConfig, dict[str, Table]]]:
    config = load_config(CONFIG).model_copy(
        update={"output_directory": tmp_path, "batch_size": 37}
    )
    tables = v._tables()
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.commit()
        tables["users"].metadata.create_all(connection)
        connection.commit()

        @contextmanager
        def local_writer(selected: list[Table]) -> Iterator[db.BenchmarkDatabase]:
            writer = db.BenchmarkDatabase(connection, frozenset(selected))
            with patch.object(writer, "synchronize_sequence"):
                yield writer

        for module in (
            clients_sites,
            certifiers,
            regulations_rules,
            certifications_findings,
            records,
            rag,
            audit,
        ):
            monkeypatch.setattr(module, "open_benchmark_database", local_writer)
        # Tiny file stand-ins are used to exercise mapping, digest and path checks;
        # real file encoding/format validation is covered by attachment-file tests.
        pool = tmp_path / "attachments"
        entries = []
        for fmt in FORMATS:
            for i, target in enumerate(target_sizes()):
                identifier = attachment_id(fmt, i)
                relative = relative_path(fmt, i)
                path = pool / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(identifier.encode("ascii"))
                entries.append(
                    AttachmentFile.model_construct(
                        format=fmt,
                        size_index=i,
                        variant=0,
                        payload_id=identifier,
                        path=relative,
                        mime_type=MIME_TYPES[fmt],
                        target_size_bytes=target,
                        actual_size_bytes=path.stat().st_size,
                        sha256=sha256_file(path),
                    )
                )
        catalogue = AttachmentCatalogue.model_construct(
            attachment_seed=config.attachment_seed, files=tuple(entries)
        )
        catalogue.save(pool)
        monkeypatch.setattr(records, "load_catalogue", lambda path: catalogue)
        monkeypatch.setattr(v, "load_catalogue", lambda path: catalogue)
        with connection.begin():
            connection.execute(
                tables["users"].insert(), list(users._user_rows(config, "synthetic"))
            )
        clients_sites.generate_clients_sites(config)
        certifiers.generate_certifiers(config)
        regulations_rules.generate_regulations_rules(config)
        certifications_findings.generate_certifications_findings(config)
        records.generate_attachment_records(config)
        rag.generate_rag(config)
        audit.generate_audit(config)
        yield connection, config, tables
    engine.dispose()


def test_read_only_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock

    monkeypatch.setenv(
        db.DATABASE_ENV,
        "postgresql+psycopg2://compliance_benchmark:test-only@127.0.0.1:5433/compliance_benchmark",
    )
    engine = MagicMock()
    connection = engine.connect.return_value.__enter__.return_value
    with (
        patch.object(db, "create_engine", return_value=engine) as create,
        patch.object(db, "_verify_target") as target,
        patch.object(db, "_verify_migrations") as migrations,
        patch.object(db, "_verify_empty_tables") as empty,
    ):
        with db.open_benchmark_reader() as reader:
            assert reader is connection
        assert create.call_args.kwargs["isolation_level"] == "REPEATABLE READ"
        assert str(connection.execute.call_args.args[0]) == "SET TRANSACTION READ ONLY"
        target.assert_called_once_with(connection)
        migrations.assert_called_once_with(connection)
        empty.assert_not_called()
        engine.dispose.assert_called_once()


def test_counts_histograms_and_business(
    dataset: tuple[Connection, GeneratorConfig, dict[str, Table]]
) -> None:
    connection, config, tables = dataset
    report = v._Report()
    v._counts(connection, tables, config, report)
    v._client_ids(connection, tables["clients"], config, report)
    v._relationships(connection, tables, config, report)
    v._business(connection, tables, config, report)
    assert report.finish()["errors"] == []
    assert (
        report.data["relationship_distributions"]["findings_per_certification"]["mean"]
        == 10
    )
    assert report.data["record_counts"]["audit_events"] == 5305
    assert (
        report.data["relationship_distributions"]["findings_per_certification"][
            "histogram"
        ].get(0, 0)
        > 0
    )
    json.dumps(report.data)


def test_detect_wrong_rule_and_dates(
    dataset: tuple[Connection, GeneratorConfig, dict[str, Table]]
) -> None:
    connection, config, tables = dataset
    f, c, r = (tables[key] for key in ("findings", "certifications", "rules"))
    cert_id, rule_id = connection.execute(
        select(f.c.certification_id, f.c.rule_id).limit(1)
    ).one()
    regulation = connection.execute(
        select(r.c.regulation_id).where(r.c.id == rule_id)
    ).scalar_one()
    other = connection.execute(
        select(r.c.id).where(r.c.regulation_id != regulation).limit(1)
    ).scalar_one()
    connection.execute(
        f.update().where(f.c.certification_id == cert_id).values(rule_id=other)
    )
    connection.execute(c.update().where(c.c.id == cert_id).values(inspection_date=None))
    report = v._Report()
    v._business(connection, tables, config, report)
    assert any("rule/regulation" in error for error in report.data["errors"])
    assert any("date/result" in error for error in report.data["errors"])


def test_rag_hash_and_vector_validation(
    dataset: tuple[Connection, GeneratorConfig, dict[str, Table]]
) -> None:
    connection, config, tables = dataset
    report = v._Report()
    v._rag(connection, tables, config, report)
    assert report.finish()["valid"]
    clauses, embeddings = tables["rag_clauses"], tables["rag_embeddings"]
    connection.execute(
        clauses.update().where(clauses.c.id == 1).values(text="Texto alterado")
    )
    connection.execute(
        embeddings.update().where(embeddings.c.id == 1).values(embedding=[0.0] * 768)
    )
    report = v._Report()
    v._rag(connection, tables, config, report)
    assert len(report.data["errors"]) == 3


def test_audit_context_validation(
    dataset: tuple[Connection, GeneratorConfig, dict[str, Table]]
) -> None:
    connection, config, tables = dataset
    report = v._Report()
    v._audit(connection, tables, config, report)
    assert report.finish()["valid"]
    table = tables["historical_audit_events"]
    connection.execute(
        table.update().where(table.c.id == 1).values(context={"unexpected": True})
    )
    report = v._Report()
    v._audit(connection, tables, config, report)
    assert not report.finish()["valid"]


def test_attachment_mapping_and_units(
    dataset: tuple[Connection, GeneratorConfig, dict[str, Table]]
) -> None:
    connection, config, tables = dataset
    report = v._Report()
    volumes = v._attachments(connection, tables["attachments"], config, report)
    assert report.finish()["valid"]
    assert volumes[2] == 0
    directory = config.output_directory / "datasets" / config.dataset_name
    manifest_path = directory / "attachment_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for old, new in (
        ("mapping", "attachment_mapping_mb"),
        ("base_collection", "attachment_references_mb"),
        ("logical", "total_attachment_size_mb"),
    ):
        manifest[old + "_bytes"] = round(manifest.pop(new) * 1e6)
    manifest["physical_attachment_bytes"] = (
        round(manifest.pop("attachments_mb") * 1e6) + manifest["base_collection_bytes"]
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    report = v._Report()
    assert v._attachments(connection, tables["attachments"], config, report) == volumes
    assert report.finish()["valid"]


def test_invalid_mapping_index(
    dataset: tuple[Connection, GeneratorConfig, dict[str, Table]]
) -> None:
    connection, config, tables = dataset
    path = (
        config.output_directory
        / "datasets"
        / config.dataset_name
        / "attachment_mapping.npy"
    )
    mapping = np.load(path, mmap_mode="r+")
    mapping[0] = 255
    mapping.flush()
    with pytest.raises(ValueError, match="invalid catalogue index"):
        v._attachments(connection, tables["attachments"], config, v._Report())


def test_real_copy_integrity_and_orphans(
    dataset: tuple[Connection, GeneratorConfig, dict[str, Table]]
) -> None:
    connection, config, tables = dataset
    config = config.model_copy(update={"storage_mode": "real"})
    directory = config.output_directory / "datasets" / config.dataset_name
    pool = config.output_directory / "attachments"
    storage = directory / "storage"
    storage.mkdir()
    catalogue = v.load_catalogue(pool)
    mapping = np.load(directory / "attachment_mapping.npy", mmap_mode="r")
    table = tables["attachments"]
    logical = 0
    for identifier, file_path in connection.execute(
        select(table.c.id, table.c.file_path)
    ):
        entry = catalogue.files[int(mapping[identifier - 1])]
        content = (pool / entry.path).read_bytes()
        Path(file_path).write_bytes(content)
        logical += len(content)
    manifest_path = directory / "attachment_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["storage_mode"] = "real"
    manifest["attachments_mb"] = logical / 1e6
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    report = v._Report()
    assert v._attachments(connection, table, config, report)[2] == logical
    assert report.finish()["valid"]
    first = next(storage.iterdir())
    first.write_bytes(b"corrupt")
    (storage / "orphan.txt").write_bytes(b"orphan")
    report = v._Report()
    v._attachments(connection, table, config, report)
    assert any("physical content" in error for error in report.data["errors"])
    assert any("directory entries" in error for error in report.data["errors"])


def test_storage_budget(
    dataset: tuple[Connection, GeneratorConfig, dict[str, Table]]
) -> None:
    from unittest.mock import MagicMock

    from scalability.dataset_generator.config import StorageLimits

    _, config, tables = dataset
    config = config.model_copy(
        update={"limits": StorageLimits(total_dataset_gb=1, database_gb=0.1)}
    )
    connection = MagicMock()
    connection.execute.return_value.scalar_one.return_value = 200_000_000
    report = v._Report()
    v._storage(connection, tables, config, report, (1000, 100, 0, 3000))
    assert report.data["storage_mb"]["database"] == 200
    assert report.data["storage_mb"]["total_attachment_size_mb"] == 0.003
    assert any("Database exceeds" in error for error in report.data["errors"])


def test_top_level_report(
    dataset: tuple[Connection, GeneratorConfig, dict[str, Table]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection, config, _ = dataset

    @contextmanager
    def local_reader() -> Iterator[Connection]:
        yield connection

    monkeypatch.setattr(v, "open_benchmark_reader", local_reader)
    # PostgreSQL catalogue/size queries are deliberately isolated in this test.
    monkeypatch.setattr(v, "_schema", lambda *args: True)
    monkeypatch.setattr(v, "_storage", lambda *args: None)
    report = v.validate_dataset(config)
    assert report["valid"]
    assert report["errors"] == []
    assert report["warnings"]  # stand-in files do not reproduce the target size
    json.dumps(report)
