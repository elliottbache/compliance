"""Preliminary capacity estimates from the case study, not measured sizes."""

from scalability.dataset_generator.config import EntityCounts

# Mean bytes per row measured on the small existing database sample.
# Inspectors already occupy rows in users and must not be counted again.
MEAN_ROW_BYTES = {
    "clients": 85,
    "sites": 89,
    "users": 119,
    "certifiers": 63,
    "regulations": 137,
    "rules": 111,
    "certifications": 64,
    "findings": 75,
    "attachments": 131,
    "finding_attachment_links": 36,
    "historical_audit_events": 96,
    "rag_documents": 251,
    "rag_clauses": 1363,
    "rag_embeddings": 3208,
}


def estimate_database_bytes(counts: EntityCounts) -> int:
    """Apply the case study's provisional physical-overhead multiplier of two."""
    return 2 * sum(
        getattr(counts, field) * row_bytes
        for field, row_bytes in MEAN_ROW_BYTES.items()
    )
