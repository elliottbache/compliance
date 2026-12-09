"""Validate the persisted initial dataset without replaying generation.

Run with exclusive access to the dataset and attachment filesystem. PostgreSQL
checks use one read-only snapshot. Expensive row checks use bounded keyset pages.
This is not a post-workload correctness verifier.
"""

import json
import logging
import math
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from pydantic import ValidationError
from sqlalchemy import (
    CheckConstraint,
    Connection,
    Select,
    Table,
    UniqueConstraint,
    case,
    func,
    inspect,
    or_,
    select,
    text,
)
from sqlalchemy.sql.elements import ColumnElement

from scalability.dataset_generator.config import RELATIONSHIPS, GeneratorConfig
from scalability.dataset_generator.database import open_benchmark_reader
from scalability.dataset_generator.distributions import (
    negative_binomial_probabilities,
    sites_per_client_probabilities,
)
from scalability.dataset_generator.generators.attachments.catalogue import (
    CATALOGUE_NAME,
    FORMATS,
    AttachmentCatalogue,
    load_catalogue,
    sha256_file,
)

logger = logging.getLogger(__name__)
MB = 1_000_000
GB = 1_000_000_000
VECTOR_DIMENSIONS = 768
VECTOR_MODEL = "nomic-embed-text"


def _tables() -> dict[str, Table]:
    from compliance.db.models import (
        Attachment,
        AuditEvent,
        Certification,
        Certifier,
        Client,
        Finding,
        FindingAttachment,
        RagClause,
        RagClauseEmbedding,
        RagDocument,
        Regulation,
        Rule,
        Site,
        User,
    )

    return {
        "clients": Client.__table__,
        "sites": Site.__table__,
        "users": User.__table__,
        "certifiers": Certifier.__table__,
        "regulations": Regulation.__table__,
        "rules": Rule.__table__,
        "certifications": Certification.__table__,
        "findings": Finding.__table__,
        "attachments": Attachment.__table__,
        "finding_attachment_links": FindingAttachment.__table__,
        "historical_audit_events": AuditEvent.__table__,
        "rag_documents": RagDocument.__table__,
        "rag_clauses": RagClause.__table__,
        "rag_embeddings": RagClauseEmbedding.__table__,
    }


class _Report:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {
            "valid": False,
            "errors": [],
            "warnings": [],
            "record_counts": {},
            "relationship_distributions": {},
            "statistics": {},
            "storage_mb": {},
        }

    def require(self, condition: bool, message: str) -> None:
        if not condition:
            self.data["errors"].append(message)

    def warn(self, message: str) -> None:
        self.data["warnings"].append(message)

    def finish(self) -> dict[str, Any]:
        self.data["valid"] = not self.data["errors"]
        return self.data


def _scalar(connection: Connection, statement: Select[Any]) -> Any:
    return connection.execute(statement).scalar_one()


def _check_rows(
    connection: Connection,
    report: _Report,
    source: Any,
    condition: ColumnElement[bool],
    label: str,
) -> None:
    count = int(
        _scalar(connection, select(func.count()).select_from(source).where(condition))
    )
    report.require(count == 0, f"{label}: {count} invalid rows")


def _pages(
    connection: Connection,
    statement: Select[Any],
    key: ColumnElement[int],
    batch_size: int,
) -> Iterator[list[Any]]:
    """Keyset pagination with a single strictly increasing integer key."""
    last = 0
    while True:
        rows = list(
            connection.execute(
                statement.where(key > last).order_by(key).limit(batch_size)
            ).mappings()
        )
        if not rows:
            return
        yield rows
        last = int(rows[-1]["id"])


def _schema(connection: Connection, tables: dict[str, Table], report: _Report) -> bool:
    """Verify live constraints against ORM column signatures and check validation."""
    inspector = inspect(connection)
    before = len(report.data["errors"])
    for table in tables.values():
        name = table.name
        if not inspector.has_table(name, schema="public"):
            report.require(False, f"Missing table: {name}")
            continue
        columns = {
            col["name"]: col for col in inspector.get_columns(name, schema="public")
        }
        for col in table.columns:
            report.require(col.name in columns, f"Missing column: {name}.{col.name}")
            if col.name in columns and not col.nullable:
                report.require(
                    not columns[col.name]["nullable"],
                    f"Missing NOT NULL: {name}.{col.name}",
                )
        actual_pk = inspector.get_pk_constraint(name, schema="public")[
            "constrained_columns"
        ]
        report.require(
            tuple(actual_pk or []) == tuple(col.name for col in table.primary_key),
            f"Primary key mismatch: {name}",
        )
        unique = {
            frozenset(item["column_names"])
            for item in inspector.get_unique_constraints(name, schema="public")
        }
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint):
                report.require(
                    frozenset(col.name for col in constraint.columns) in unique,
                    f"Missing unique constraint: {name}.{constraint.name}",
                )
            elif isinstance(constraint, CheckConstraint):
                checks = inspector.get_check_constraints(name, schema="public")
                # Naming conventions can add a table prefix to explicit names.
                expected = str(constraint.name)
                report.require(
                    any(
                        str(item["name"]) == expected
                        or str(item["name"]).endswith("_" + expected)
                        for item in checks
                    ),
                    f"Missing check constraint: {name}.{expected}",
                )
        actual_fks = {
            (
                tuple(item["constrained_columns"]),
                item["referred_table"],
                tuple(item["referred_columns"]),
                item["referred_schema"] or "public",
            )
            for item in inspector.get_foreign_keys(name, schema="public")
        }
        for fk in table.foreign_key_constraints:
            elements = list(fk.elements)
            signature = (
                tuple(el.parent.name for el in elements),
                elements[0].column.table.name,
                tuple(el.column.name for el in elements),
                elements[0].column.table.schema or "public",
            )
            report.require(
                signature in actual_fks, f"Missing foreign key: {name}.{fk.name}"
            )
        bad = (
            connection.execute(
                text(
                    """
            SELECT conname FROM pg_constraint
            WHERE conrelid = to_regclass(:relation) AND NOT convalidated
        """
                ),
                {"relation": f"public.{name}"},
            )
            .scalars()
            .all()
        )
        report.require(not bad, f"Unvalidated constraints: {name}: {bad}")
    return len(report.data["errors"]) == before


def _counts(
    connection: Connection,
    tables: dict[str, Table],
    config: GeneratorConfig,
    report: _Report,
) -> None:
    for field, table in tables.items():
        expected = getattr(config.counts, field)
        if "id" in table.c and len(table.primary_key.columns) == 1:
            count, first, last = connection.execute(
                select(func.count(), func.min(table.c.id), func.max(table.c.id))
            ).one()
            report.require(
                (
                    (first, last) == (1, expected)
                    if expected
                    else first is None and last is None
                ),
                f"{table.name}: nonsequential ID bounds",
            )
        else:
            count = _scalar(connection, select(func.count()).select_from(table))
        report.data["record_counts"][table.name] = int(count)
        report.require(
            count == expected, f"{table.name}: expected {expected}, found {count}"
        )


def _client_ids(
    connection: Connection, table: Table, config: GeneratorConfig, report: _Report
) -> None:
    last = ""
    serial = invalid = 0
    while True:
        values = (
            connection.execute(
                select(table.c.nif)
                .where(table.c.nif > last)
                .order_by(table.c.nif)
                .limit(config.batch_size)
            )
            .scalars()
            .all()
        )
        if not values:
            break
        for value in values:
            serial += 1
            digits = f"{serial:07d}"
            checksum = sum(
                sum(int(ch) for ch in str(int(digit) * (2 if i % 2 == 0 else 1)))
                for i, digit in enumerate(digits)
            )
            invalid += int(value != f"B{digits}{(-checksum) % 10}")
        last = values[-1]
    report.require(
        serial == config.counts.clients and invalid == 0,
        f"Client NIF sequence/checksum: {invalid} invalid",
    )


def _histogram(
    connection: Connection, parent: Table, child: Table, parent_key: str, child_key: str
) -> dict[int, int]:
    # Count the nullable right-hand key, not COUNT(*), to include zero-child parents.
    key = parent.c[parent_key]
    fk = child.c[child_key]
    groups = (
        select(key, func.count(fk).label("cardinality"))
        .select_from(parent.outerjoin(child, key == fk))
        .group_by(key)
        .subquery()
    )
    return {
        int(k): int(n)
        for k, n in connection.execute(
            select(groups.c.cardinality, func.count()).group_by(groups.c.cardinality)
        )
    }


def _summary(histogram: dict[int, int]) -> dict[str, Any]:
    n = sum(histogram.values())
    total = sum(k * v for k, v in histogram.items())
    result: dict[str, Any] = {
        "parents": n,
        "children": total,
        "minimum": min(histogram, default=None),
        "maximum": max(histogram, default=None),
        "mean": total / n if n else None,
        "histogram": dict(sorted(histogram.items())),
    }
    for p in (50, 95, 99):
        rank = (p * n + 99) // 100
        cumulative = 0
        result[f"p{p}"] = None
        for k, v in sorted(histogram.items()):
            cumulative += v
            if cumulative >= rank and n:
                result[f"p{p}"] = k
                break
    return result


def _share(report: _Report, label: str, observed: int, n: int, expected: float) -> None:
    if n:
        rate = observed / n
        # Descriptive, deliberately generous threshold; not a hypothesis test.
        tolerance = max(0.02, 4 * math.sqrt(expected * (1 - expected) / n))
        if abs(rate - expected) > tolerance:
            report.warn(
                f"{label}: observed {rate:.3%}, expected approximately {expected:.3%}"
            )


def _conditional_links(
    connection: Connection,
    tables: dict[str, Table],
    config: GeneratorConfig,
    report: _Report,
) -> dict[int, int]:
    """Measure link counts by the number of available same-certification findings."""
    attachments = tables["attachments"]
    findings = tables["findings"]
    links = tables["finding_attachment_links"]
    a, f, link = attachments.c, findings.c, links.c
    available = (
        select(f.certification_id, func.count().label("n"))
        .group_by(f.certification_id)
        .subquery()
    )
    assigned = (
        select(link.attachment_id, func.count().label("n"))
        .group_by(link.attachment_id)
        .subquery()
    )
    finding_count = func.coalesce(available.c.n, 0)
    cap = case((finding_count > 5, 5), else_=finding_count)
    actual = func.coalesce(assigned.c.n, 0)
    source = attachments.outerjoin(
        available, a.certification_id == available.c.certification_id
    ).outerjoin(assigned, a.id == assigned.c.attachment_id)
    matrix = [[0] * 6 for _ in range(6)]
    histogram: dict[int, int] = {}
    invalid = 0
    for capacity, count, frequency in connection.execute(
        select(cap, actual, func.count()).select_from(source).group_by(cap, actual)
    ):
        capacity, count, frequency = int(capacity), int(count), int(frequency)
        histogram[count] = histogram.get(count, 0) + frequency
        if 0 <= count <= capacity <= 5:
            matrix[capacity][count] = frequency
        else:
            invalid += frequency
    report.require(
        not invalid, f"Finding links exceed available findings: {invalid} attachments"
    )
    capacities = np.asarray(matrix, dtype=np.int64).sum(axis=1)
    report.data["statistics"]["conditional_link_histogram"] = matrix
    n = config.counts.attachments
    if n and not invalid and int(capacities.sum()) == n:
        target_mean = config.counts.finding_attachment_links / n
        # Compare with the theoretical conditional mixture, not a resampled dataset.
        low, high = 0.0, 1.0
        values = np.arange(6, dtype=np.float64)
        expected = np.zeros(6, dtype=np.float64)
        for _ in range(64):
            p = (low + high) / 2
            expected.fill(0)
            for k, frequency in enumerate(capacities):
                weights = (values[: k + 1] + 1) * (1 - p) ** values[: k + 1]
                expected[: k + 1] += (int(frequency) / n) * weights / weights.sum()
            mean = float(values @ expected)
            if abs(mean - target_mean) <= 1e-12:
                break
            if mean > target_mean:
                low = p
            else:
                high = p
        report.data["statistics"]["conditional_link_theoretical_probabilities"] = {
            k: float(value) for k, value in enumerate(expected)
        }
        observed_cdf = np.cumsum([histogram.get(k, 0) / n for k in range(6)])
        distance = float(np.max(np.abs(np.cumsum(expected) - observed_cdf)))
        report.data["statistics"]["conditional_link_maximum_cdf_difference"] = distance
        if distance > max(0.05, 2 / math.sqrt(n)):
            report.warn(
                f"Finding-link conditional distribution differs from target (CDF {distance:.3f})"
            )
    return histogram


def _relationships(
    connection: Connection,
    tables: dict[str, Table],
    config: GeneratorConfig,
    report: _Report,
) -> None:
    keys = {
        "sites_per_client": ("nif", "nif"),
        "certifications_per_site": ("id", "site_id"),
        "findings_per_certification": ("id", "certification_id"),
        "attachments_per_certification": ("id", "certification_id"),
        "finding_links_per_attachment": ("id", "attachment_id"),
        "rules_per_regulation": ("id", "regulation_id"),
        "documents_per_regulation": ("id", "id"),
        "clauses_per_document": ("id", "document_id"),
        "embeddings_per_clause": ("id", "clause_id"),
    }
    for name, (parent, child, minimum, maximum) in RELATIONSHIPS.items():
        logger.info("Validating relationship %s", name)
        hist = (
            _conditional_links(connection, tables, config, report)
            if name == "finding_links_per_attachment"
            else _histogram(connection, tables[parent], tables[child], *keys[name])
        )
        stats = _summary(hist)
        n, m = getattr(config.counts, parent), getattr(config.counts, child)
        report.require(
            stats["parents"] == n and stats["children"] == m,
            f"{name}: aggregate relationship count mismatch",
        )
        report.require(
            all(minimum <= k <= maximum for k in hist), f"{name}: cardinality bounds"
        )
        if n and name != "finding_links_per_attachment":
            try:
                probabilities = (
                    sites_per_client_probabilities(m / n)
                    if name == "sites_per_client"
                    else negative_binomial_probabilities(minimum, maximum, m / n)
                )
                stats["theoretical_probabilities"] = {
                    minimum + k: float(value) for k, value in enumerate(probabilities)
                }
                expected = np.cumsum(probabilities)
                observed = np.cumsum(
                    [hist.get(k, 0) / n for k in range(minimum, maximum + 1)]
                )
                distance = float(np.max(np.abs(expected - observed)))
                stats["maximum_cdf_difference"] = distance
                stats["theoretical_quantiles"] = {
                    f"p{p}": min(
                        maximum, minimum + int(np.searchsorted(expected, p / 100))
                    )
                    for p in (50, 95, 99)
                }
                if distance > max(0.05, 2 / math.sqrt(n)):
                    report.warn(
                        f"{name}: realized distribution differs from target (CDF {distance:.3f})"
                    )
            except ValueError as exc:
                report.warn(f"{name}: theoretical comparison unavailable: {exc}")
        if name == "finding_links_per_attachment":
            stats["theoretical_probabilities"] = report.data["statistics"].get(
                "conditional_link_theoretical_probabilities", {}
            )
        if name == "sites_per_client" and n:
            stats["single_site_share"] = hist.get(1, 0) / n
            if math.isclose(m / n, 1.1):
                _share(report, name + " single-site share", hist.get(1, 0), n, 0.95)
        report.data["relationship_distributions"][name] = stats


def _reference(config: GeneratorConfig) -> datetime:
    return datetime.combine(config.reference_date, time.min, tzinfo=UTC)


def _retention(config: GeneratorConfig) -> date:
    ref = config.reference_date
    return ref.replace(
        year=ref.year - 7, day=28 if (ref.month, ref.day) == (2, 29) else ref.day
    )


def _business(
    connection: Connection,
    tables: dict[str, Table],
    config: GeneratorConfig,
    report: _Report,
) -> None:
    from compliance.db.models import Role

    users, certifications, findings, rules, attachments = (
        tables[key]
        for key in ("users", "certifications", "findings", "rules", "attachments")
    )
    u, c, f, r, a = (
        table.c for table in (users, certifications, findings, rules, attachments)
    )
    counts = config.counts
    remaining = counts.users - counts.inspectors - 1
    reviewers = (3 * remaining + 2) // 4
    expected_roles = {
        Role.ADMIN: 1,
        Role.INSPECTOR: counts.inspectors,
        Role.REVIEWER: reviewers,
        Role.VIEWER: remaining - reviewers,
    }
    actual = dict(
        connection.execute(select(u.role, func.count()).group_by(u.role)).all()
    )
    report.require(
        all(actual.get(role, 0) == n for role, n in expected_roles.items()),
        "Unexpected user role populations",
    )
    report.require(sum(actual.values()) == counts.users, "Unexpected user count")
    report.data["statistics"]["roles"] = {
        role.value: int(actual.get(role, 0)) for role in expected_roles
    }
    _check_rows(connection, report, users, u.is_active.is_not(True), "Inactive users")
    _check_rows(
        connection,
        report,
        certifications.outerjoin(users, c.inspector_id == u.id),
        or_(u.id.is_(None), u.role != Role.INSPECTOR, u.is_active.is_not(True)),
        "Certification inspector",
    )
    links = tables["finding_attachment_links"]
    link = links.c
    _check_rows(
        connection,
        report,
        links.join(findings, link.finding_id == f.id).join(
            attachments, link.attachment_id == a.id
        ),
        or_(
            link.certification_id != f.certification_id,
            link.certification_id != a.certification_id,
        ),
        "Cross-certification attachment link",
    )
    _check_rows(
        connection,
        report,
        findings.join(certifications, f.certification_id == c.id).join(
            rules, f.rule_id == r.id
        ),
        c.regulation_id != r.regulation_id,
        "Finding rule/regulation mismatch",
    )
    pool_size = max(1, (3 * counts.certifiers + 5) // 10) if counts.certifiers else 0
    pools = (
        select(c.regulation_id, func.count(func.distinct(c.certifier_id)).label("n"))
        .group_by(c.regulation_id)
        .subquery()
    )
    _check_rows(
        connection, report, pools, pools.c.n > pool_size, "Certifier pool exceeds limit"
    )
    # Parent and child archive state must match, including NULL-safe reason comparison.
    for table, columns in ((findings, f), (attachments, a)):
        _check_rows(
            connection,
            report,
            table.join(certifications, columns.certification_id == c.id),
            or_(
                columns.archived_at.is_distinct_from(c.archived_at),
                columns.archive_reason.is_distinct_from(c.archive_reason),
            ),
            f"{table.name}: inherited archive state",
        )
    reference = _reference(config)
    start = _retention(config)
    archive_before = start.replace(year=start.year + 1)
    for field in (
        "clients",
        "sites",
        "certifiers",
        "regulations",
        "rules",
        "certifications",
    ):
        table = tables[field]
        col = table.c
        _check_rows(
            connection,
            report,
            table,
            or_(
                (col.archived_at.is_(None)) != (col.archive_reason.is_(None)),
                col.archived_at.is_not(None) & (col.archived_at != reference),
            ),
            f"{field}: invalid archive fields",
        )
        if field in ("clients", "sites"):
            cutoff = getattr(counts, field) // 10
            if field == "clients":
                # Generated NIFs start with B followed by a seven-digit sequence.
                archived_expected = col.nif < f"B{cutoff + 1:07d}"
            else:
                archived_expected = col.id <= cutoff
            _check_rows(
                connection,
                report,
                table,
                archived_expected != col.archived_at.is_not(None),
                f"{field}: archive selection",
            )
        elif field == "certifications":
            _check_rows(
                connection,
                report,
                table,
                (col.inspection_date < archive_before) != col.archived_at.is_not(None),
                "Certification archive selection",
            )
        else:
            _check_rows(
                connection,
                report,
                table,
                col.archived_at.is_not(None),
                f"{field}: unexpected archive",
            )
    threshold = config.reference_date - timedelta(days=14)
    _check_rows(
        connection,
        report,
        certifications,
        or_(
            c.inspection_date.is_(None),
            c.inspection_date < start,
            c.inspection_date >= config.reference_date,
            ((c.inspection_date >= threshold) != c.resolution_date.is_(None)),
            c.resolution_date.is_(None) != c.result.is_(None),
            c.resolution_date.is_not(None) & ~c.result.in_(["Pass", "Fail"]),
        ),
        "Certification date/result state",
    )
    if connection.dialect.name == "postgresql":
        _check_rows(
            connection,
            report,
            certifications,
            c.resolution_date.is_not(None)
            & (c.resolution_date != c.inspection_date + 14),
            "Certification resolution interval",
        )
        # Compare UTC dates rather than using the session's local timezone.
        upload_day = func.date(func.timezone("UTC", a.uploaded_at))
    else:
        # Portable test adapter; production reader accepts PostgreSQL only.
        _check_rows(
            connection,
            report,
            certifications,
            c.resolution_date.is_not(None)
            & (
                func.julianday(c.resolution_date) - func.julianday(c.inspection_date)
                != 14
            ),
            "Certification resolution interval",
        )
        upload_day = func.date(a.uploaded_at)
    _check_rows(
        connection,
        report,
        attachments.join(certifications, a.certification_id == c.id),
        or_(
            a.uploaded_at.is_(None),
            a.uploaded_at > reference,
            upload_day < c.inspection_date,
            c.resolution_date.is_not(None) & (upload_day > c.resolution_date),
            a.archived_at.is_not(None) & (a.uploaded_at > a.archived_at),
            a.file_name.is_(None),
            a.file_path.is_(None),
            a.description.is_(None),
        ),
        "Attachment metadata or upload date",
    )
    result_counts = dict(
        connection.execute(select(c.result, func.count()).group_by(c.result)).all()
    )
    passed = result_counts.get("Pass", 0)
    closed = passed + result_counts.get("Fail", 0)
    report.data["statistics"]["closed_certification_pass_share"] = (
        passed / closed if closed else None
    )
    _share(report, "Closed certification pass share", passed, closed, 0.95)
    # Equal-duration bins over the actual retention window, with expected share
    # proportional to the number of days in each bin.
    days = (config.reference_date - start).days
    intervals = [
        (
            start + timedelta(days=days * index // 7),
            start + timedelta(days=days * (index + 1) // 7),
        )
        for index in range(7)
    ]
    frequencies = connection.execute(
        select(
            *(
                func.count().filter(
                    c.inspection_date >= lower, c.inspection_date < upper
                )
                for lower, upper in intervals
            )
        ).select_from(certifications)
    ).one()
    bins = []
    for index, ((lower, upper), n) in enumerate(
        zip(intervals, frequencies, strict=True)
    ):
        bins.append(
            {
                "from": lower.isoformat(),
                "to_exclusive": upper.isoformat(),
                "count": int(n),
            }
        )
        _share(
            report,
            f"Certification date bin {index+1}",
            int(n),
            counts.certifications,
            (upper - lower).days / days,
        )
    report.data["statistics"]["certification_date_bins"] = bins


def _rag(
    connection: Connection,
    tables: dict[str, Table],
    config: GeneratorConfig,
    report: _Report,
) -> None:
    from compliance.db.models import RagClause, RagDocument
    from compliance.llm.rag.embedding_input import build_clause_embedding_input_hash
    from compliance.llm.rag.extract_clauses import build_content_hash

    documents, regulations, clauses, embeddings = (
        tables[key]
        for key in ("rag_documents", "regulations", "rag_clauses", "rag_embeddings")
    )
    d, r, c, e = (table.c for table in (documents, regulations, clauses, embeddings))
    _check_rows(
        connection,
        report,
        documents.join(regulations, d.id == r.id),
        or_(
            d.title != r.title,
            d.effective_date != r.published_date,
            d.source_kind != "public_regulation",
            d.jurisdiction != "ES",
            d.status != "active",
            d.source_url.is_not(None),
        ),
        "RAG document metadata",
    )
    _check_rows(
        connection,
        report,
        documents,
        d.updated_at.is_distinct_from(
            datetime.combine(_retention(config), time.min, tzinfo=UTC)
        ),
        "RAG document update date",
    )
    _check_rows(
        connection,
        report,
        embeddings,
        or_(
            e.id != e.clause_id,
            e.dimensions != VECTOR_DIMENSIONS,
            e.embedding_model != VECTOR_MODEL,
            e.embedded_at != _reference(config),
        ),
        "Embedding metadata",
    )
    postgres = connection.dialect.name == "postgresql"
    if postgres:
        norm = func.vector_norm(e.embedding)
        _check_rows(
            connection,
            report,
            embeddings,
            or_(
                func.vector_dims(e.embedding) != VECTOR_DIMENSIONS,
                norm < 1 - 1e-5,
                norm > 1 + 1e-5,
            ),
            "Embedding dimensions or norm",
        )
    # Transfer text and hashes, but not vectors in production. Reuse the canonical
    # application hash functions, not the generator's text or vector algorithms.
    fields = ("citation_ref", "title", "path_text", "text")
    statement = select(
        *c,
        *(column.label(f"ragdoc_{column.name}") for column in d),
        e.input_hash,
        *([] if postgres else [e.embedding]),
    ).select_from(
        clauses.join(documents, c.document_id == d.id).join(
            embeddings, c.id == e.clause_id
        )
    )
    bad_content = bad_input = bad_vectors = seen = 0
    for rows in _pages(connection, statement, c.id, min(config.batch_size, 2000)):
        for row in rows:
            seen += 1
            values = {key: row[key] for key in fields}
            if row["content_hash"] != build_content_hash(**values):
                bad_content += 1
            document = RagDocument(
                **{column.name: row[f"ragdoc_{column.name}"] for column in d}
            )
            clause = RagClause(**{column.name: row[column.name] for column in c})
            if row["input_hash"] != build_clause_embedding_input_hash(document, clause):
                bad_input += 1
            if not postgres:
                vector = np.asarray(row["embedding"], dtype=np.float64)
                if (
                    vector.shape != (VECTOR_DIMENSIONS,)
                    or not np.isfinite(vector).all()
                    or abs(float(np.linalg.norm(vector)) - 1) > 1e-5
                ):
                    bad_vectors += 1
    report.require(seen == config.counts.rag_clauses, "Incomplete RAG hash scan")
    report.require(not bad_content, f"RAG content hashes: {bad_content} invalid")
    report.require(not bad_input, f"RAG embedding input hashes: {bad_input} invalid")
    report.require(not bad_vectors, f"RAG vectors: {bad_vectors} invalid")


def _audit(
    connection: Connection,
    tables: dict[str, Table],
    config: GeneratorConfig,
    report: _Report,
) -> None:
    """Check only event kinds produced by the initial historical generator."""
    from compliance.db.models import Role

    audit, users, certifications, findings, attachments = (
        tables[key]
        for key in (
            "historical_audit_events",
            "users",
            "certifications",
            "findings",
            "attachments",
        )
    )
    a, u, c, f, t = (
        table.c for table in (audit, users, certifications, findings, attachments)
    )
    actors = users.alias("actors")
    actor = actors.c
    _check_rows(
        connection,
        report,
        audit.outerjoin(actors, a.actor_user_id == actor.id),
        or_(
            actor.id.is_(None),
            a.actor_email.is_distinct_from(actor.email),
            a.created_at != _reference(config),
        ),
        "Historical audit actor/timestamp",
    )
    specs = {
        "attachment.uploaded": (
            "attachment",
            select(t.id, c.inspector_id).select_from(
                attachments.join(certifications, t.certification_id == c.id)
            ),
            t.id,
        ),
        "finding.created": (
            "finding",
            select(f.id, c.inspector_id, f.certification_id, f.rule_id).select_from(
                findings.join(certifications, f.certification_id == c.id)
            ),
            f.id,
        ),
        "certification.archived": (
            "certification",
            select(c.id, c.archive_reason, c.archived_at),
            c.id,
        ),
        "user.created": ("user", select(u.id, u.email, u.role), u.id),
    }
    admin = _scalar(connection, select(func.min(u.id)).where(u.role == Role.ADMIN))
    invalid = 0
    for rows in _pages(
        connection,
        select(a.id, a.action, a.target_type, a.target_id, a.actor_user_id, a.context),
        a.id,
        config.batch_size,
    ):
        ids: dict[str, set[int]] = {action: set() for action in specs}
        parsed = []
        for row in rows:
            action = row["action"]
            target = row["target_id"]
            if (
                action not in specs
                or not isinstance(target, str)
                or not target.isascii()
                or not target.isdecimal()
                or len(target) > 10
            ):
                invalid += 1
                continue
            number = int(target)
            if not 1 <= number <= 2_147_483_647 or str(number) != target:
                invalid += 1
                continue
            ids[action].add(number)
            parsed.append((row, action, number))
        targets = {}
        for action, numbers in ids.items():
            _, statement, key = specs[action]
            # Bound parameters even when the configured insertion batch is large.
            entries: dict[int, Any] = {}
            values = list(numbers)
            for i in range(0, len(values), 2000):
                entries.update(
                    {
                        int(row[0]): tuple(row[1:])
                        for row in connection.execute(
                            statement.where(key.in_(values[i : i + 2000]))
                        )
                    }
                )
            targets[action] = entries
        for row, action, number in parsed:
            target_data = targets[action].get(number)
            if target_data is None or row["target_type"] != specs[action][0]:
                invalid += 1
                continue
            context = row["context"]
            actor_id = row["actor_user_id"]
            if action == "attachment.uploaded":
                valid = actor_id == target_data[0] and context == {
                    "file_size": 5_000_000
                }
            elif action == "finding.created":
                valid = actor_id == target_data[0] and context == {
                    "certification_id": target_data[1],
                    "rule_id": target_data[2],
                    "attachment_ids": [],
                }
            elif action == "certification.archived":
                valid = (
                    actor_id == admin
                    and target_data[1] is not None
                    and context == {"archive_reason": target_data[0]}
                )
            else:
                valid = actor_id == admin and context == {
                    "user_id": number,
                    "email": target_data[0],
                    "role": target_data[1].value,
                }
            invalid += int(not valid)
    report.require(not invalid, f"Historical audit targets/context: {invalid} invalid")
    report.data["statistics"]["audit_actions"] = dict(
        connection.execute(select(a.action, func.count()).group_by(a.action)).all()
    )


def _size_matches(
    manifest: dict[str, Any], byte_key: str, mb_key: str, size: int
) -> bool:
    """Accept the original byte manifest or the user's decimal-MB revision."""
    if byte_key in manifest:
        return manifest[byte_key] == size
    value = manifest.get(mb_key)
    return isinstance(value, (int, float)) and math.isclose(
        value, size / MB, rel_tol=0, abs_tol=0.0005
    )


def _file_statistics(
    frequencies: NDArray[np.int64], sizes: list[int]
) -> dict[str, Any]:
    histogram: dict[int, int] = {}
    for size, n in zip(sizes, frequencies, strict=True):
        if n:
            histogram[size] = histogram.get(size, 0) + int(n)
    stats = _summary(histogram)
    return {
        key: value / MB if value is not None else None
        for key, value in stats.items()
        if key in ("minimum", "maximum", "mean", "p50", "p95", "p99")
    }


def _attachments(
    connection: Connection, table: Table, config: GeneratorConfig, report: _Report
) -> tuple[int, int, int, int]:
    """Return reference, mapping, independent-copy and logical byte counts."""
    pool = config.output_directory / "attachments"
    directory = config.output_directory / "datasets" / config.dataset_name
    storage = directory / "storage"
    mapping_path = directory / "attachment_mapping.npy"
    manifest_path = directory / "attachment_manifest.json"
    if pool.is_symlink() or storage.is_symlink():
        raise ValueError("Unsafe attachment storage directory")
    try:
        catalogue = load_catalogue(pool)
    except ValidationError:
        # Step 11 changed only the catalogue version for Spanish content.
        # Validate a legacy collection in memory for development diagnostics;
        # never rewrite it or permit the generator to reuse it as a new pool.
        raw = json.loads((pool / CATALOGUE_NAME).read_text(encoding="utf-8"))
        if raw.get("format_version") != 1:
            raise
        catalogue = AttachmentCatalogue.model_validate({**raw, "format_version": 2})
        report.warn(
            "Legacy attachment catalogue v1: regenerate Spanish files before benchmarks"
        )
    else:
        if catalogue.format_version == 1:
            report.warn(
                "Legacy attachment catalogue v1: regenerate Spanish files before benchmarks"
            )
    catalogue.verify(pool)
    expected_paths = {entry.path for entry in catalogue.files} | {CATALOGUE_NAME}
    actual_paths = {
        path.relative_to(pool).as_posix()
        for path in pool.rglob("*")
        if path.is_file() or path.is_symlink()
    }
    report.require(
        actual_paths == expected_paths,
        "Unexpected or missing reference collection files",
    )
    report.require(
        not any(path.is_symlink() for path in pool.rglob("*")),
        "Symlink in reference collection",
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report.require(
        not (directory / ".attachments_incomplete").exists(),
        "Incomplete attachment generation marker",
    )
    expected = {
        "dataset_name": config.dataset_name,
        "attachment_seed": config.attachment_seed,
        "database_seed": config.database_seed,
        "reference_date": config.reference_date.isoformat(),
        "batch_size": config.batch_size,
        "storage_mode": config.storage_mode,
        "attachment_count": config.counts.attachments,
        "finding_attachment_link_count": config.counts.finding_attachment_links,
        "mapping_dtype": "uint8",
        "attachment_id_start": 1,
        "catalogue_sha256": sha256_file(pool / CATALOGUE_NAME),
        "mapping_sha256": sha256_file(mapping_path),
    }
    for key, value in expected.items():
        report.require(
            manifest.get(key) == value, f"Attachment manifest mismatch: {key}"
        )
    report.require(
        catalogue.attachment_seed == config.attachment_seed,
        "Attachment catalogue seed mismatch",
    )
    report.require(
        len(catalogue.files) == 160, "Expected the initial 160-file catalogue"
    )
    mapping = np.load(mapping_path, mmap_mode="r", allow_pickle=False)
    if mapping.shape != (config.counts.attachments,) or mapping.dtype != np.uint8:
        raise ValueError("Invalid attachment mapping shape or dtype")
    frequencies = np.zeros(len(catalogue.files), dtype=np.int64)
    for start in range(0, len(mapping), config.batch_size):
        batch = mapping[start : start + config.batch_size]
        if np.any(batch >= len(catalogue.files)):
            raise ValueError("Attachment mapping contains invalid catalogue index")
        frequencies += np.bincount(batch, minlength=len(frequencies))
    sizes = [entry.actual_size_bytes for entry in catalogue.files]
    logical = sum(int(n) * size for n, size in zip(frequencies, sizes, strict=True))
    report.require(
        manifest.get("file_counts") == frequencies.tolist(),
        "Attachment file frequencies mismatch",
    )
    format_counts = {
        fmt: sum(
            int(n)
            for n, entry in zip(frequencies, catalogue.files, strict=True)
            if entry.format == fmt
        )
        for fmt in FORMATS
    }
    report.require(
        manifest.get("format_counts") == format_counts,
        "Attachment format frequencies mismatch",
    )
    n = len(mapping)
    for fmt, expected_share in zip(FORMATS, (0.2, 0.3, 0.3, 0.1, 0.1), strict=True):
        _share(
            report, f"Attachment format {fmt}", format_counts[fmt], n, expected_share
        )
    stats = _file_statistics(frequencies, sizes)
    reported_stats = manifest.get(
        "realized_size_bytes", manifest.get("realized_size_mb")
    )
    multiplier = MB if "realized_size_bytes" in manifest else 1
    for key, value in stats.items():
        recorded = reported_stats.get(key) if isinstance(reported_stats, dict) else None
        if value is None:
            same = (
                recorded is None
                and isinstance(reported_stats, dict)
                and key in reported_stats
            )
        else:
            same = isinstance(recorded, (int, float)) and math.isclose(
                recorded / multiplier, value, rel_tol=0, abs_tol=0.0005
            )
        report.require(same, f"Attachment manifest realized statistic mismatch: {key}")
    size_histogram: dict[float, int] = {}
    for size, frequency in zip(sizes, frequencies, strict=True):
        if frequency:
            key = size / MB
            size_histogram[key] = size_histogram.get(key, 0) + int(frequency)
    report.data["statistics"]["attachment_size_histogram_mb"] = size_histogram
    sampled = manifest.get("sampled_size_histogram")
    if sampled is None:
        report.warn("Sampled attachment size histogram unavailable in legacy manifest")
    elif (
        isinstance(sampled, list)
        and len(sampled) == 1000
        and all(type(value) is int and value >= 0 for value in sampled)
        and sum(sampled) == n
    ):
        report.data["statistics"]["sampled_attachment_size_histogram"] = sampled
    else:
        report.require(False, "Invalid sampled attachment size histogram")
    report.data["statistics"]["attachment_sizes_mb"] = stats
    report.data["statistics"]["attachment_formats"] = format_counts
    if n and abs(logical / n / MB - 5) > max(0.25, 4 * 6.3 / math.sqrt(n)):
        report.warn("Realized attachment mean size differs from target 5 MB")
    reference_bytes = sum(sizes)
    mapping_bytes = mapping_path.stat().st_size
    # Compare independently measured volumes, accepting both existing manifest units.
    if "total_attachment_size_mb" in manifest:
        for key, size in (
            ("attachment_mapping_mb", mapping_bytes),
            ("attachment_references_mb", reference_bytes),
            ("total_attachment_size_mb", logical),
            ("attachments_mb", logical if config.storage_mode == "real" else 0),
        ):
            report.require(
                _size_matches(manifest, "", key, size),
                f"Attachment manifest mismatch: {key}",
            )
    else:
        for bkey, mkey, size in (
            ("mapping_bytes", "mapping_mb", mapping_bytes),
            ("base_collection_bytes", "base_collection_mb", reference_bytes),
            ("logical_bytes", "logical_mb", logical),
            (
                "physical_attachment_bytes",
                "physical_attachment_mb",
                reference_bytes + (logical if config.storage_mode == "real" else 0),
            ),
        ):
            report.require(
                _size_matches(manifest, bkey, mkey, size),
                f"Attachment manifest mismatch: {bkey}",
            )
    bad_metadata = bad_files = seen = copy_bytes = 0
    for rows in _pages(
        connection,
        select(table.c.id, table.c.file_name, table.c.file_path),
        table.c.id,
        config.batch_size,
    ):
        for row in rows:
            identifier = row["id"]
            if not 1 <= identifier <= n:
                bad_metadata += 1
                continue
            seen += 1
            entry = catalogue.files[int(mapping[identifier - 1])]
            # English prefix is permitted only to validate an existing pre-translation dataset.
            names = (
                f"evidencia_inspeccion_{identifier:09d}",
                f"inspection_evidence_{identifier:09d}",
            )
            name = row["file_name"]
            if name not in names:
                bad_metadata += 1
                continue
            path = storage / (name + Path(entry.path).suffix)
            if row["file_path"] != path.as_posix():
                bad_metadata += 1
                continue
            if config.storage_mode == "real":
                if path.is_symlink() or not path.is_file():
                    bad_files += 1
                else:
                    info = path.stat()
                    copy_bytes += info.st_size
                    if (
                        info.st_nlink != 1
                        or info.st_size != entry.actual_size_bytes
                        or sha256_file(path) != entry.sha256
                    ):
                        bad_files += 1
    report.require(seen == n, "Incomplete attachment database mapping scan")
    report.require(
        not bad_metadata, f"Attachment file names/paths: {bad_metadata} invalid"
    )
    report.require(not bad_files, f"Attachment physical content: {bad_files} invalid")
    # Each record has exactly one expected unique destination. If all expected
    # paths exist, equality of directory entry count excludes orphan files.
    if config.storage_mode == "real":
        report.require(
            storage.is_dir() and not storage.is_symlink(),
            "Missing/unsafe real storage directory",
        )
        if storage.is_dir():
            entries = sum(1 for _ in storage.iterdir())
            report.require(
                entries == n,
                f"Real storage directory entries: expected {n}, found {entries}",
            )
        report.require(
            copy_bytes == logical, "Real copy volume differs from logical volume"
        )
    else:
        report.require(
            not storage.exists(), "Unexpected individual storage in simulated mode"
        )
    return reference_bytes, mapping_bytes, copy_bytes, logical


def _storage(
    connection: Connection,
    tables: dict[str, Table],
    config: GeneratorConfig,
    report: _Report,
    volumes: tuple[int, int, int, int],
) -> None:
    reference, mapping, copies, logical = volumes
    database = int(
        connection.execute(
            text("SELECT pg_database_size(current_database())")
        ).scalar_one()
    )
    table_sizes = {
        table.name: int(
            connection.execute(
                text("SELECT pg_total_relation_size(CAST(:relation AS regclass))"),
                {"relation": f"public.{table.name}"},
            ).scalar_one()
        )
        / MB
        for table in tables.values()
    }
    directory = config.output_directory / "datasets" / config.dataset_name
    metadata = (
        config.output_directory / "attachments" / CATALOGUE_NAME
    ).stat().st_size + (directory / "attachment_manifest.json").stat().st_size
    total = database + reference + mapping + copies + metadata
    report.data["storage_mb"] = {
        "database": database / MB,
        "tables_including_indexes": table_sizes,
        "attachment_references_mb": reference / MB,
        "attachment_mapping_mb": mapping / MB,
        "attachment_catalogue_and_manifest": metadata / MB,
        "attachments_mb": copies / MB,
        "total_attachment_size_mb": logical / MB,
        "total_physical_dataset": total / MB,
    }
    limits = config.limits
    report.require(
        total <= limits.total_dataset_gb * GB,
        "Physical dataset exceeds total storage allocation",
    )
    if limits.database_gb is not None:
        report.require(
            database <= limits.database_gb * GB, "Database exceeds storage allocation"
        )
    if limits.attachment_storage_gb is not None:
        report.require(
            reference + copies <= limits.attachment_storage_gb * GB,
            "Attachments exceed storage allocation",
        )


def validate_dataset(config: GeneratorConfig) -> dict[str, Any]:
    """Return a JSON-serializable validation report; never modify DB or files.

    Safety/connection/query failures propagate; data integrity failures are
    reported as errors. Statistical expectations produce warnings. The caller
    must treat an invalid report or exception as a failed validation.
    """
    report = _Report()
    tables = _tables()
    with open_benchmark_reader() as connection:
        if not _schema(connection, tables, report):
            return report.finish()
        logger.info("Validating counts and structural integrity")
        _counts(connection, tables, config, report)
        _client_ids(connection, tables["clients"], config, report)
        _relationships(connection, tables, config, report)
        _business(connection, tables, config, report)
        logger.info("Validating RAG metadata and hashes")
        _rag(connection, tables, config, report)
        logger.info("Validating historical audit events")
        _audit(connection, tables, config, report)
        logger.info("Validating attachment storage")
        try:
            volumes = _attachments(connection, tables["attachments"], config, report)
        except (OSError, ValueError, KeyError, TypeError, EOFError) as exc:
            report.require(False, f"Attachment storage validation failed: {exc}")
        else:
            _storage(connection, tables, config, report, volumes)
    return report.finish()
