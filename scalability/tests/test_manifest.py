"""Verify manifest names, reproducibility metadata and saved figures."""

import json
from datetime import UTC, datetime
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pytest

from scalability.dataset_generator import figures
from scalability.dataset_generator.config import load_config
from scalability.dataset_generator.figures import generate_figures
from scalability.dataset_generator.manifest import (
    attachment_manifest_mb,
    dataset_manifest,
    write_json,
)

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "development.yaml"


@pytest.mark.parametrize("mode", ["real", "simulated"])
@pytest.mark.parametrize("unit", ["bytes", "mb"])
def test_attachment_manifest_names(mode: str, unit: str) -> None:
    factor = 1 if unit == "bytes" else 1e6
    manifest = {
        "storage_mode": mode,
        "mapping_" + unit: 100 / factor,
        "base_collection_" + unit: 2_000_000 / factor,
        "physical_attachment_"
        + unit: (5_000_000 if mode == "real" else 2_000_000) / factor,
        "logical_" + unit: 3_000_000 / factor,
    }
    stats = {
        "logical_bytes": 3_000_000,
        "sampled_size_bytes": {"mean": 1_000_000},
        "realized_size_bytes": {"mean": 1_000_000},
        "sampled_quantile_bin_bytes": 100_000,
        "sampled_size_histogram": [3] + [0] * 999,
    }
    result = attachment_manifest_mb(manifest, stats)
    assert result["attachment_mapping_mb"] == 0.0001
    assert result["attachment_references_mb"] == 2
    assert result["attachments_mb"] == (3 if mode == "real" else 0)
    assert result["total_attachment_size_mb"] == 3
    assert result["sampled_size_mb"] == {"mean": 1}
    assert "logical_bytes" not in result and "logical_mb" not in result
    assert sum(result["sampled_size_histogram"]) == 3


def test_manifest_contains_configuration_and_hashes(tmp_path: Path) -> None:
    config = load_config(CONFIG).model_copy(update={"output_directory": tmp_path})
    directory = tmp_path / "datasets" / config.dataset_name
    directory.mkdir(parents=True)
    (tmp_path / "attachments").mkdir()
    for path in (
        tmp_path / "attachments/catalogue.json",
        directory / "attachment_manifest.json",
        directory / "attachment_mapping.npy",
    ):
        path.write_text("test")
    report = {
        "valid": True,
        "errors": [],
        "warnings": [],
        "record_counts": {},
        "relationship_distributions": {},
        "statistics": {},
        "storage_mb": {},
    }
    now = datetime.now(UTC)
    manifest = dataset_manifest(
        config,
        report,
        started_at=now,
        completed_at=now,
        generation_seconds=0,
        validation_seconds=0,
        figures=[],
    )
    assert manifest["stage_population_fractions"]["clients"] == 10 / 2250
    assert manifest["configuration"]["database_seed"] == config.database_seed
    assert len(manifest["attachment_artifacts"]) == 3
    assert all(len(entry["sha256"]) == 64 for entry in manifest["attachment_artifacts"])
    write_json(directory / "dataset_manifest.json", manifest)
    assert json.loads((directory / "dataset_manifest.json").read_text()) == manifest


@pytest.mark.parametrize("sampled", [True, False])
def test_distribution_figures(tmp_path: Path, sampled: bool) -> None:
    statistics = {
        "attachment_size_histogram_mb": {0.1: 2, 1.0: 3, 100.0: 1},
        "attachment_formats": {"pdf": 1, "jpeg": 2, "png": 1, "txt": 1, "docx": 1},
    }
    if sampled:
        statistics["sampled_attachment_size_histogram"] = [6] + [0] * 999
    report = {
        "relationship_distributions": {
            "findings_per_certification": {
                "histogram": {0: 2, 1: 3},
                "theoretical_probabilities": {0: 0.4, 1: 0.6},
            }
        },
        "statistics": statistics,
    }
    files = generate_figures(report, tmp_path)
    assert set(files) == {
        "figures/findings_per_certification.png",
        "figures/attachment_sizes.png",
        "figures/attachment_formats.png",
    }
    for file in files:
        assert (tmp_path / file).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_attachment_cdf_and_relationship_labels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def inspect_figure(fig, path: Path) -> None:
        try:
            ax = fig.axes[0]
            if path.name == "attachment_sizes.png":
                theoretical, sampled, realized = ax.lines
                for line in ax.lines:
                    y = line.get_ydata()
                    assert y[0] == 0 and y[-1] == 1
                    assert np.all(np.diff(y) >= 0)
                assert theoretical.get_label() == "Theoretical"
                assert sampled.get_label() == "Sampled (binned, n=6)"
                assert realized.get_label() == "Realized (n=6)"
                assert realized.get_drawstyle() == "steps-post"
                np.testing.assert_allclose(realized.get_xdata(), [0, 0.1, 1, 100, 100])
                np.testing.assert_allclose(
                    realized.get_ydata(), [0, 2 / 6, 5 / 6, 1, 1]
                )
                assert ax.get_ylabel() == "Cumulative probability"
            else:
                assert ax.get_xlabel() == "Findings per certification"
                assert "Realized (n=5)" in ax.get_legend_handles_labels()[1]
        finally:
            plt.close(fig)

    monkeypatch.setattr(figures, "_save", inspect_figure)
    report = {
        "relationship_distributions": {
            "findings_per_certification": {
                "histogram": {0: 2, 1: 3},
                "theoretical_probabilities": {0: 0.4, 1: 0.6},
            }
        },
        "statistics": {
            "attachment_size_histogram_mb": {0.1: 2, 1: 3, 100: 1},
            "sampled_attachment_size_histogram": [6] + [0] * 999,
        },
    }
    assert len(generate_figures(report, tmp_path)) == 2
