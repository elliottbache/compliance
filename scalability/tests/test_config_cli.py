from pathlib import Path

import pytest

from scalability.dataset_generator.__main__ import main

CONFIG_DIR = Path(__file__).resolve().parents[1] / "configs"


def test_config_inspection(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--config", str(CONFIG_DIR / "medium.yaml")]) == 0
    captured = capsys.readouterr()
    assert "findings: 346,500" in captured.out
    assert "Estimated database size: 0.679 GB" in captured.out
    assert "No data generated" in captured.out
    assert not captured.err


def test_oversized_estimate_warns(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--config", str(CONFIG_DIR / "multinational.yaml")]) == 0
    assert "WARNING" in capsys.readouterr().err


def test_missing_configuration_file(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--config", str(tmp_path / "missing.yaml")])
    assert exc.value.code == 2
