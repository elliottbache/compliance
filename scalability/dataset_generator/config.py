"""Configuration and structural checks for synthetic benchmark datasets."""

from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

Count = Annotated[int, Field(strict=True, ge=0)]
PositiveCount = Annotated[int, Field(strict=True, gt=0)]
PositiveGB = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]

# Parent count field, child count field, minimum and maximum children per parent.
# These bounds are fixed by the case study, not configurable experiment inputs.
RELATIONSHIPS = {
    "sites_per_client": ("clients", "sites", 1, 10),
    "certifications_per_site": ("sites", "certifications", 0, 56),
    "findings_per_certification": ("certifications", "findings", 0, 50),
    "attachments_per_certification": ("certifications", "attachments", 0, 100),
    "finding_links_per_attachment": ("attachments", "finding_attachment_links", 0, 5),
    "rules_per_regulation": ("regulations", "rules", 1, 150),
    "documents_per_regulation": ("regulations", "rag_documents", 1, 1),
    "clauses_per_document": ("rag_documents", "rag_clauses", 1, 500),
    "embeddings_per_clause": ("rag_clauses", "rag_embeddings", 1, 1),
}


class EntityCounts(BaseModel):
    """Explicit aggregate counts; inspectors are a subset of users."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    clients: Count
    sites: Count
    users: PositiveCount
    inspectors: Count
    certifiers: Count
    regulations: Count
    rules: Count
    certifications: Count
    findings: Count
    attachments: Count
    finding_attachment_links: Count
    historical_audit_events: Count
    rag_documents: Count
    rag_clauses: Count
    rag_embeddings: Count

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.inspectors + 1 > self.users:
            raise ValueError("users must include all inspectors and one administrator")

        for name, (parent, child, minimum, maximum) in RELATIONSHIPS.items():
            parent_count = getattr(self, parent)
            child_count = getattr(self, child)
            lower = parent_count * minimum
            upper = parent_count * maximum
            if not lower <= child_count <= upper:
                raise ValueError(
                    f"{name}: {child} must be between {lower} and {upper} "
                    f"for {parent_count} {parent}; received {child_count}"
                )

        if self.certifications and not (
            self.inspectors and self.certifiers and self.regulations
        ):
            raise ValueError(
                "certifications require inspectors, certifiers and regulations"
            )

        # A given finding can be linked to at most 100 attachments, since
        # all links stay within one certification and pairs must be distinct.
        if self.finding_attachment_links > 100 * self.findings:
            raise ValueError("finding_attachment_links exceed available findings")

        return self

    def relationship_means(self) -> dict[str, float | None]:
        """Return required aggregate means; undefined if no parents exist."""
        means: dict[str, float | None] = {}
        for name, (parent, child, _, _) in RELATIONSHIPS.items():
            parent_count = getattr(self, parent)
            means[name] = getattr(self, child) / parent_count if parent_count else None
        return means


class StorageLimits(BaseModel):
    """Decimal GB; optional component allocations for individual experiments."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    total_dataset_gb: PositiveGB = 150
    database_gb: PositiveGB | None = None
    attachment_storage_gb: PositiveGB | None = None

    @model_validator(mode="after")
    def validate_limits(self) -> Self:
        for name in ("database_gb", "attachment_storage_gb"):
            limit = getattr(self, name)
            if limit is not None and limit > self.total_dataset_gb:
                raise ValueError(f"{name} cannot exceed total_dataset_gb")
        return self


class GeneratorConfig(BaseModel):
    """Inputs that actually vary between dataset generation runs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset_name: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")]
    stage: Literal["medium", "large", "multinational"]
    reference_date: date
    database_seed: Count
    attachment_seed: Count
    counts: EntityCounts
    batch_size: PositiveCount = 10_000
    storage_mode: Literal["real", "simulated"]
    limits: StorageLimits = Field(default_factory=StorageLimits)
    output_directory: Path = Path("scalability/dataset_generator/output")


def load_config(path: Path) -> GeneratorConfig:
    """Read and validate a YAML configuration without performing any writes."""
    with path.open(encoding="utf-8") as file:
        return GeneratorConfig.model_validate(yaml.safe_load(file))
