from pathlib import Path

import pytest
from pydantic import ValidationError

from scalability.dataset_generator.config import (
    EntityCounts,
    GeneratorConfig,
    load_config,
)

CONFIG_DIR = Path(__file__).resolve().parents[1] / "configs"


@pytest.fixture
def medium_config() -> GeneratorConfig:
    return load_config(CONFIG_DIR / "medium.yaml")


@pytest.mark.parametrize("name", ["development", "medium", "large", "multinational"])
def test_example_configurations(name: str) -> None:
    config = load_config(CONFIG_DIR / f"{name}.yaml")
    assert config.counts.inspectors < config.counts.users
    assert config.counts.relationship_means()["findings_per_certification"] == 10
    assert config.counts.relationship_means()["finding_links_per_attachment"] == 1.5


def test_counts_determine_means(medium_config: GeneratorConfig) -> None:
    data = medium_config.counts.model_dump()
    data["findings"] = 2 * data["findings"]
    counts = EntityCounts.model_validate(data)
    assert counts.relationship_means()["findings_per_certification"] == 20


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("clients", -1),
        ("clients", 1.5),
        ("clients", "2250"),
        ("clients", True),
        ("sites", 2249),
        ("sites", 22501),
        ("users", 75),
        ("inspectors", 0),
        ("certifiers", 0),
        ("rules", 149),
        ("findings", 34650 * 50 + 1),
        ("attachments", 34650 * 100 + 1),
        ("finding_attachment_links", 693000 * 5 + 1),
        ("rag_documents", 149),
        ("rag_clauses", 149),
        ("rag_embeddings", 14999),
    ],
)
def test_invalid_counts(
    medium_config: GeneratorConfig, field: str, value: object
) -> None:
    data = medium_config.counts.model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        EntityCounts.model_validate(data)


def test_links_require_available_findings(medium_config: GeneratorConfig) -> None:
    data = medium_config.counts.model_dump()
    data["findings"] = 0
    with pytest.raises(ValidationError, match="available findings"):
        EntityCounts.model_validate(data)


def test_zero_counts_for_unused_groups(medium_config: GeneratorConfig) -> None:
    data = dict.fromkeys(medium_config.counts.model_dump(), 0)
    data["users"] = 1  # Administrator is mandatory.
    counts = EntityCounts.model_validate(data)
    assert counts.relationship_means()["sites_per_client"] is None


def test_audit_events_can_be_omitted(medium_config: GeneratorConfig) -> None:
    data = medium_config.counts.model_dump()
    data["historical_audit_events"] = 0
    assert EntityCounts.model_validate(data).historical_audit_events == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("stage", "small"),
        ("database_seed", -1),
        ("attachment_seed", True),
        ("batch_size", 0),
        ("storage_mode", "other"),
        ("reference_date", "not-a-date"),
        ("dataset_name", "../production"),
        ("scale", 0.25),
        ("relationships", {}),
        ("limits", {"total_dataset_gb": 0}),
        ("limits", {"total_dataset_gb": 150, "database_gb": 200}),
    ],
)
def test_invalid_configuration(
    medium_config: GeneratorConfig, field: str, value: object
) -> None:
    data = medium_config.model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        GeneratorConfig.model_validate(data)


def test_missing_required_count(medium_config: GeneratorConfig) -> None:
    data = medium_config.counts.model_dump()
    del data["findings"]
    with pytest.raises(ValidationError):
        EntityCounts.model_validate(data)


def test_invalid_yaml(tmp_path: Path) -> None:
    import yaml

    path = tmp_path / "invalid.yaml"
    path.write_text("counts: [", encoding="utf-8")
    with pytest.raises(yaml.YAMLError):
        load_config(path)
