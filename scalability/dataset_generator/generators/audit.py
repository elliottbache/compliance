"""Generate representative historical audit rows, not a replay of past actions."""

import logging
from collections.abc import Iterator
from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.sql.elements import ColumnElement

from scalability.dataset_generator.config import GeneratorConfig
from scalability.dataset_generator.database import (
    BenchmarkDatabase,
    BenchmarkDatabaseError,
    open_benchmark_database,
)
from scalability.dataset_generator.randomness import DatabaseStream, database_rng

logger = logging.getLogger(__name__)


def _event_counts(config: GeneratorConfig, has_archived: bool) -> tuple[int, int, int]:
    """Approximate sizing mix: uploads, creations, archives; exact total."""
    c = config.counts
    total = c.historical_audit_events
    original_entities = (
        c.clients
        + c.sites
        + c.users
        + c.certifiers
        + c.regulations
        + c.rules
        + c.certifications
        + c.findings
    )
    # Weights of 4 and 5 encode one upload and 1.25 non-attachment events.
    denominator = 4 * c.attachments + 5 * original_entities
    uploads = (total * 4 * c.attachments + denominator // 2) // denominator
    remaining = total - uploads
    archives = (remaining + 2) // 5 if has_archived else 0
    return uploads, remaining - archives, archives


def _cycle_rows(
    database: BenchmarkDatabase,
    statement: Select[Any],
    key: ColumnElement[int],
    count: int,
    batch_size: int,
    start: int = 1,
) -> Iterator[tuple[Any, ...]]:
    """Visit eligible targets in key order, wrapping when more rows are needed."""
    cursor = start
    while count:
        rows = database.fetch_rows(
            statement.where(key >= cursor).order_by(key).limit(min(count, batch_size))
        )
        if not rows:
            if cursor == 1:
                raise BenchmarkDatabaseError("No eligible audit targets")
            cursor = 1
            continue
        yield from rows
        count -= len(rows)
        cursor = int(rows[-1][0]) + 1


def generate_audit(config: GeneratorConfig) -> dict[str, int]:
    """Populate the empty audit table using the existing controlled event types.

    Timestamps and upload sizes are representative, not reconstructed historical
    values. Creation contexts use existing target IDs; empty attachment lists
    represent findings created before evidence was linked. Existing archives
    provide archive reasons. Run with exclusive access to the benchmark database.
    """
    from compliance.db.models import (
        Attachment,
        AuditAction,
        AuditEvent,
        AuditTargetType,
        Certification,
        Finding,
        Role,
        User,
    )

    audit = AuditEvent.__table__
    users = User.__table__
    certifications = Certification.__table__
    findings = Finding.__table__
    attachments = Attachment.__table__
    c = config.counts
    total = c.historical_audit_events
    reference = datetime.combine(config.reference_date, time.min, tzinfo=UTC)
    rng = database_rng(config.database_seed, DatabaseStream.AUDIT)
    result: dict[str, int] = {"historical_audit_events": total}
    with open_benchmark_database([audit]) as database:
        if not total:
            return result
        for table, expected in (
            (users, c.users),
            (certifications, c.certifications),
            (findings, c.findings),
            (attachments, c.attachments),
        ):
            bounds = (expected, 1 if expected else None, expected or None)
            if database.fetch_rows(
                select(func.count(), func.min(table.c.id), func.max(table.c.id))
            ) != [bounds]:
                raise BenchmarkDatabaseError(
                    f"Unexpected prerequisite population: {table.name}"
                )
        admins = database.fetch_rows(
            select(users.c.id, users.c.email)
            .where(users.c.role == Role.ADMIN, users.c.is_active.is_(True))
            .limit(2)
        )
        if len(admins) != 1:
            raise BenchmarkDatabaseError("Expected one active benchmark administrator")
        admin_id, admin_email = admins[0]
        # Only existing archived certifications with a reason are eligible.
        archived = select(certifications.c.id, certifications.c.archive_reason).where(
            certifications.c.archived_at.is_not(None),
            certifications.c.archive_reason.is_not(None),
        )
        has_archived = bool(database.fetch_rows(archived.limit(1)))
        uploads, creations, archives = _event_counts(config, has_archived)
        inserted = 0
        generated = 0
        batch: list[dict[str, Any]] = []

        def emit(
            action: AuditAction,
            target_type: AuditTargetType,
            target_id: int,
            actor_id: int,
            actor_email: str,
            context: dict[str, Any],
        ) -> None:
            nonlocal inserted, generated
            generated += 1
            batch.append(
                {
                    "id": generated,
                    "actor_user_id": actor_id,
                    "actor_email": actor_email,
                    "action": action.value,
                    "target_type": target_type.value,
                    "target_id": str(target_id),
                    "created_at": reference,
                    "context": context,
                }
            )
            result[action.value] = result.get(action.value, 0) + 1
            if len(batch) == config.batch_size:
                inserted += database.insert_batch(audit, batch)
                batch.clear()
                logger.info("audit events: %s/%s inserted", inserted, total)

        # Assigned inspectors act on their own certifications. Joining only the
        # bounded current target page avoids per-event database queries.
        def evidence_statement(table: Any, *columns: Any) -> Select[Any]:
            return (
                select(table.c.id, users.c.id, users.c.email, *columns)
                .select_from(
                    table.join(
                        certifications, table.c.certification_id == certifications.c.id
                    ).join(users, certifications.c.inspector_id == users.c.id)
                )
                .where(users.c.role == Role.INSPECTOR, users.c.is_active.is_(True))
            )

        # Validate eligible actor population before any writes. All generated
        # certifications have an assigned active inspector.
        if c.certifications and database.fetch_rows(
            select(func.count())
            .select_from(
                certifications.join(users, certifications.c.inspector_id == users.c.id)
            )
            .where(users.c.role == Role.INSPECTOR, users.c.is_active.is_(True))
        ) != [(c.certifications,)]:
            raise BenchmarkDatabaseError(
                "Invalid certification inspector prerequisites"
            )

        if uploads:
            start = int(rng.integers(1, c.attachments + 1))
            for target, actor, email in _cycle_rows(
                database,
                evidence_statement(attachments),
                attachments.c.id,
                uploads,
                config.batch_size,
                start,
            ):
                emit(
                    AuditAction.ATTACHMENT_UPLOADED,
                    AuditTargetType.ATTACHMENT,
                    target,
                    actor,
                    email,
                    {"file_size": 5_000_000},
                )

        if creations and c.findings:
            start = int(rng.integers(1, c.findings + 1))
            statement = evidence_statement(
                findings, findings.c.certification_id, findings.c.rule_id
            )
            for target, actor, email, certification, rule in _cycle_rows(
                database,
                statement,
                findings.c.id,
                creations,
                config.batch_size,
                start,
            ):
                emit(
                    AuditAction.FINDING_CREATED,
                    AuditTargetType.FINDING,
                    target,
                    actor,
                    email,
                    {
                        "certification_id": certification,
                        "rule_id": rule,
                        "attachment_ids": [],
                    },
                )
        elif creations:
            # User-only or otherwise reduced experimental datasets may have no findings.
            for target, email, role in _cycle_rows(
                database,
                select(users.c.id, users.c.email, users.c.role),
                users.c.id,
                creations,
                config.batch_size,
            ):
                emit(
                    AuditAction.USER_CREATED,
                    AuditTargetType.USER,
                    target,
                    admin_id,
                    admin_email,
                    {"user_id": target, "email": email, "role": role.value},
                )

        for target, reason in _cycle_rows(
            database,
            archived,
            certifications.c.id,
            archives,
            config.batch_size,
        ):
            emit(
                AuditAction.CERTIFICATION_ARCHIVED,
                AuditTargetType.CERTIFICATION,
                target,
                admin_id,
                admin_email,
                {"archive_reason": reason},
            )

        if batch:
            inserted += database.insert_batch(audit, batch)
            logger.info("audit events: %s/%s inserted", inserted, total)
        if inserted != total or database.fetch_rows(
            select(func.count()).select_from(audit)
        ) != [(total,)]:
            raise RuntimeError(f"audit events: inserted {inserted}, expected {total}")
        database.synchronize_sequence(audit)
    return result
