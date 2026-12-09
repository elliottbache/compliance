"""Verify historical audit generation against the application's actual models."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy import Table, create_engine, select, text

from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.database import (
    BenchmarkDatabase,
    BenchmarkDatabaseError,
)
from scalability.dataset_generator.generators import audit

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "development.yaml"


@pytest.fixture
def config() -> GeneratorConfig:
    return load_config(CONFIG).model_copy(update={"batch_size": 17})


def _run(
    config: GeneratorConfig,
    *,
    archived: bool = True,
    missing: bool = False,
    preexisting: bool = False,
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    from compliance.db.models import (
        Attachment,
        AuditEvent,
        Certification,
        Certifier,
        Client,
        Finding,
        Regulation,
        Role,
        Rule,
        Site,
        User,
    )

    c = config.counts
    reference = datetime.combine(config.reference_date, time.min, tzinfo=UTC)
    models = (
        User,
        Client,
        Site,
        Certifier,
        Regulation,
        Rule,
        Certification,
        Finding,
        Attachment,
        AuditEvent,
    )
    tables = [model.__table__ for model in models]
    target = AuditEvent.__table__
    engine = create_engine("sqlite://")
    try:
        with engine.connect() as connection:
            connection.execute(text("PRAGMA foreign_keys=ON"))
            connection.commit()
            target.metadata.create_all(connection, tables=tables)
            connection.commit()
            users = [
                {
                    "id": i,
                    "email": f"user{i}@example.com",
                    "full_name": "Usuario",
                    "hashed_password": "synthetic",
                    "created_at": reference,
                    "role": (
                        Role.ADMIN
                        if i == 1
                        else (Role.INSPECTOR if i <= c.inspectors + 1 else Role.VIEWER)
                    ),
                    "is_active": True,
                }
                for i in range(1, c.users + 1)
            ]
            with connection.begin():
                connection.execute(User.__table__.insert(), users)
                seeds = (
                    (
                        Client,
                        [
                            {
                                "nif": f"B{i:08d}",
                                "company_name": f"Empresa {i}",
                                "contact_name": "Contacto",
                            }
                            for i in range(1, c.clients + 1)
                        ],
                    ),
                    (
                        Site,
                        [
                            {
                                "id": i,
                                "nif": "B00000001",
                                "city": "Madrid",
                                "postal_code": 28001,
                                "street": "Calle Mayor",
                            }
                            for i in range(1, c.sites + 1)
                        ],
                    ),
                    (
                        Certifier,
                        [
                            {"id": i, "organization_name": f"Organismo {i}"}
                            for i in range(1, c.certifiers + 1)
                        ],
                    ),
                    (
                        Regulation,
                        [
                            {
                                "id": i,
                                "title": f"Reglamento {i}",
                                "description": "Texto",
                                "published_date": config.reference_date,
                            }
                            for i in range(1, c.regulations + 1)
                        ],
                    ),
                    (
                        Rule,
                        [
                            {
                                "id": i,
                                "regulation_id": 1,
                                "rule_index": str(i),
                                "description": "Norma",
                            }
                            for i in range(1, c.rules + 1)
                        ],
                    ),
                    (
                        Certification,
                        [
                            {
                                "id": i,
                                "certifier_id": 1,
                                "regulation_id": 1,
                                "site_id": 1,
                                "inspector_id": 2 + (i - 1) % c.inspectors,
                                "archived_at": (
                                    reference if archived and i == 1 else None
                                ),
                                "archive_reason": (
                                    "Fin de actividad" if archived and i == 1 else None
                                ),
                            }
                            for i in range(1, c.certifications + 1)
                        ],
                    ),
                    (
                        Finding,
                        [
                            {
                                "id": i,
                                "certification_id": 1 + (i - 1) % c.certifications,
                                "rule_id": 1,
                                "finding": "Observación",
                            }
                            for i in range(1, c.findings + 1)
                        ],
                    ),
                    (
                        Attachment,
                        [
                            {
                                "id": i,
                                "certification_id": 1 + (i - 1) % c.certifications,
                            }
                            for i in range(1, c.attachments + 1 - int(missing))
                        ],
                    ),
                )
                for model, rows in seeds:
                    if rows:
                        connection.execute(model.__table__.insert(), rows)
                if preexisting:
                    connection.execute(
                        target.insert(),
                        {
                            "id": 1,
                            "action": "login.success",
                            "target_type": "auth",
                            "created_at": reference,
                            "context": {},
                        },
                    )

            @contextmanager
            def local_writer(selected: list[Table]) -> Iterator[BenchmarkDatabase]:
                assert selected == [target]
                with connection.begin():
                    if connection.execute(select(target.c.id).limit(1)).first():
                        raise BenchmarkDatabaseError("Target table not empty")
                writer = BenchmarkDatabase(connection, frozenset(selected))
                with patch.object(writer, "synchronize_sequence") as sync:
                    yield writer
                    if c.historical_audit_events:
                        sync.assert_called_once_with(target)
                    else:
                        sync.assert_not_called()

            with patch.object(audit, "open_benchmark_database", local_writer):
                stats = audit.generate_audit(config)
            rows = [
                dict(row)
                for row in connection.execute(
                    select(target).order_by(target.c.id)
                ).mappings()
            ]
            for row in rows:
                assert row["actor_email"] == users[row["actor_user_id"] - 1]["email"]
                assert row["created_at"].replace(tzinfo=UTC) == reference
                target_id = int(row["target_id"])
                if row["action"] == "attachment.uploaded":
                    assert 1 <= target_id <= c.attachments
                    assert row["target_type"] == "attachment"
                    assert row["context"] == {"file_size": 5_000_000}
                    cert_id = 1 + (target_id - 1) % c.certifications
                    assert row["actor_user_id"] == 2 + (cert_id - 1) % c.inspectors
                elif row["action"] == "finding.created":
                    assert 1 <= target_id <= c.findings
                    assert row["target_type"] == "finding"
                    cert_id = 1 + (target_id - 1) % c.certifications
                    assert row["context"] == {
                        "certification_id": cert_id,
                        "rule_id": 1,
                        "attachment_ids": [],
                    }
                    assert row["actor_user_id"] == 2 + (cert_id - 1) % c.inspectors
                elif row["action"] == "certification.archived":
                    assert archived and target_id == 1
                    assert row["target_type"] == "certification"
                    assert row["context"] == {"archive_reason": "Fin de actividad"}
                    assert row["actor_user_id"] == 1
                else:
                    assert row["action"] == "user.created"
                    assert row["target_type"] == "user"
                    assert row["context"] == {
                        "user_id": target_id,
                        "email": users[target_id - 1]["email"],
                        "role": users[target_id - 1]["role"].value,
                    }
            return stats, rows
    finally:
        engine.dispose()


def test_development_audit(config: GeneratorConfig) -> None:
    stats, rows = _run(config)
    assert len(rows) == stats["historical_audit_events"] == 5305
    assert [row["id"] for row in rows] == list(range(1, 5306))
    assert Counter(row["action"] for row in rows) == {
        k: v for k, v in stats.items() if k != "historical_audit_events"
    }
    assert len({row["action"] for row in rows}) == 3


def test_reproducibility(config: GeneratorConfig) -> None:
    assert _run(config) == _run(config)


def test_no_archives(config: GeneratorConfig) -> None:
    stats, rows = _run(config, archived=False)
    assert len(rows) == 5305
    assert "certification.archived" not in stats


def test_zero_events(config: GeneratorConfig) -> None:
    zero = config.model_copy(
        update={
            "counts": config.counts.model_copy(update={"historical_audit_events": 0})
        }
    )
    assert _run(zero) == ({"historical_audit_events": 0}, [])


def test_user_only(config: GeneratorConfig) -> None:
    counts = dict.fromkeys(config.counts.model_dump(), 0)
    counts.update(users=2, historical_audit_events=5)
    reduced = GeneratorConfig.model_validate({**config.model_dump(), "counts": counts})
    stats, rows = _run(reduced)
    assert len(rows) == stats["user.created"] == 5


def test_missing_prerequisite(config: GeneratorConfig) -> None:
    with pytest.raises(BenchmarkDatabaseError, match="prerequisite population"):
        _run(config, missing=True)


def test_nonempty_table(config: GeneratorConfig) -> None:
    with pytest.raises(BenchmarkDatabaseError, match="not empty"):
        _run(config, preexisting=True)
