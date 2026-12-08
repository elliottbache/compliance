from pathlib import Path

import pytest

from scalability.dataset_generator.config import load_config
from scalability.dataset_generator.sizing import estimate_database_bytes

CONFIG_DIR = Path(__file__).resolve().parents[1] / "configs"


@pytest.mark.parametrize(
    ("name", "expected_gb"),
    [("medium", 0.679), ("large", 18.099), ("multinational", 452.479)],
)
def test_case_study_estimates(name: str, expected_gb: float) -> None:
    counts = load_config(CONFIG_DIR / f"{name}.yaml").counts
    actual_gb = estimate_database_bytes(counts) / 1_000_000_000
    assert round(actual_gb, 3) == expected_gb
