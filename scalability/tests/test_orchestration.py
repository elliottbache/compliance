"""Test CLI orchestration, failure markers and explicitly confirmed cleanup."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Column, Integer, MetaData, Table

from scalability.dataset_generator import cleanup
from scalability.dataset_generator import orchestration as runner
from scalability.dataset_generator.__main__ import main
from scalability.dataset_generator.config import GeneratorConfig, load_config
from scalability.dataset_generator.database import BenchmarkDatabaseError

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "development.yaml"


@pytest.fixture
def config(tmp_path: Path) -> GeneratorConfig:
    return load_config(CONFIG).model_copy(update={"output_directory": tmp_path})


def _report(valid: bool = True) -> dict:
    return {
        "valid": valid,
        "errors": [] if valid else ["failed"],
        "warnings": [],
        "record_counts": {},
        "relationship_distributions": {},
        "statistics": {},
        "storage_mb": {},
    }


@pytest.fixture
def stages(config: GeneratorConfig, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    events: list[str] = []
    directory = config.output_directory / "datasets" / config.dataset_name
    monkeypatch.setattr(runner, "preflight", lambda c: directory)
    for module, name in (
        (runner.files, "generate_attachment_files"),
        (runner.clients_sites, "generate_clients_sites"),
        (runner.users, "generate_users"),
        (runner.certifiers, "generate_certifiers"),
        (runner.regulations_rules, "generate_regulations_rules"),
        (runner.certifications_findings, "generate_certifications_findings"),
        (runner.records, "generate_attachment_records"),
        (runner.rag, "generate_rag"),
        (runner.audit, "generate_audit"),
    ):

        def generate(c: GeneratorConfig, label: str = name) -> None:
            assert c == config
            assert (directory / runner.MARKER).is_file()
            events.append(label)

        monkeypatch.setattr(module, name, generate)
    monkeypatch.setattr(runner, "validate_dataset", lambda c: _report())
    monkeypatch.setattr(runner, "generate_figures", lambda *args: [])
    monkeypatch.setattr(
        runner, "dataset_manifest", lambda *args, **kwargs: {"complete": True}
    )
    return events


def test_generation_order_and_publication(
    config: GeneratorConfig, stages: list[str]
) -> None:
    assert runner.generate_dataset(config)["valid"]
    assert stages == [
        "generate_attachment_files",
        "generate_clients_sites",
        "generate_users",
        "generate_certifiers",
        "generate_regulations_rules",
        "generate_certifications_findings",
        "generate_attachment_records",
        "generate_rag",
        "generate_audit",
    ]
    directory = config.output_directory / "datasets" / config.dataset_name
    assert not (directory / runner.MARKER).exists()
    assert json.loads((directory / "dataset_manifest.json").read_text()) == {
        "complete": True
    }
    assert json.loads((directory / "validation_report.json").read_text())["valid"]


def test_failed_validation_retains_marker(
    config: GeneratorConfig, stages: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "validate_dataset", lambda c: _report(False))
    assert not runner.generate_dataset(config)["valid"]
    directory = config.output_directory / "datasets" / config.dataset_name
    assert (directory / runner.MARKER).exists()
    assert not (directory / "dataset_manifest.json").exists()
    assert not json.loads((directory / "validation_report.json").read_text())["valid"]


def test_generation_exception_retains_marker(
    config: GeneratorConfig, stages: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(c: GeneratorConfig) -> None:
        raise RuntimeError("interrupted")

    monkeypatch.setattr(runner.users, "generate_users", fail)
    with pytest.raises(RuntimeError, match="interrupted"):
        runner.generate_dataset(config)
    assert stages == ["generate_attachment_files", "generate_clients_sites"]
    assert (
        config.output_directory / "datasets" / config.dataset_name / runner.MARKER
    ).exists()


def test_preflight_refuses_existing_output(
    config: GeneratorConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "managed_output", lambda root: root)
    (config.output_directory / "datasets" / "other").mkdir(parents=True)
    with pytest.raises(FileExistsError, match="--clean"):
        runner.preflight(config)


def test_preflight_checks_database_before_writes(
    config: GeneratorConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "managed_output", lambda root: root)
    connection = MagicMock()
    connection.execute.return_value.first.side_effect = [None, (1,)]
    metadata = MetaData()
    monkeypatch.setattr(
        runner,
        "_tables",
        lambda: {
            name: Table(name, metadata, Column("id", Integer, primary_key=True))
            for name in ("one", "two")
        },
    )

    @contextmanager
    def reader() -> Iterator:
        yield connection

    monkeypatch.setattr(runner, "open_benchmark_reader", reader)
    with pytest.raises(BenchmarkDatabaseError, match="two"):
        runner.preflight(config)
    assert not (config.output_directory / "datasets").exists()


@pytest.fixture
def clean_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[MagicMock, Path]:
    datasets = tmp_path / "datasets"
    datasets.mkdir()
    (datasets / "old").mkdir()
    (datasets / "old" / runner.MARKER).touch()
    references = tmp_path / "attachments"
    references.mkdir()
    (references / "catalogue.json").write_text("preserved")
    monkeypatch.setattr(cleanup, "cleanup_output", lambda config=None: tmp_path)
    monkeypatch.setattr(cleanup.db, "_get_database_url", lambda: "mock")
    monkeypatch.setattr(cleanup.db, "_verify_target", MagicMock())
    monkeypatch.setattr(cleanup.db, "_verify_migrations", MagicMock())
    engine = MagicMock()
    monkeypatch.setattr(cleanup, "create_engine", lambda *args, **kwargs: engine)
    monkeypatch.setattr(
        cleanup,
        "_cleanup_plan",
        lambda c: (['public."users"'], [("public.users_id_seq", 1)]),
    )
    return engine.connect.return_value.__enter__.return_value, tmp_path


def test_clean_cancellation_preserves_data(
    clean_target: tuple[MagicMock, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    connection, root = clean_target
    monkeypatch.setattr("builtins.input", lambda prompt: "no")
    assert not cleanup.clean_dataset()
    connection.execute.assert_not_called()
    assert (root / "datasets" / "old").exists()


def test_clean_truncates_and_preserves_references(
    clean_target: tuple[MagicMock, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    connection, root = clean_target
    monkeypatch.setattr("builtins.input", lambda prompt: "CLEAN")
    assert cleanup.clean_dataset()
    statements = [str(call.args[0]) for call in connection.execute.call_args_list]
    assert statements[1] == 'TRUNCATE public."users" CONTINUE IDENTITY RESTRICT'
    assert "setval" in statements[2]
    assert connection.execute.call_args_list[2].args[1] == {
        "name": "public.users_id_seq",
        "start": 1,
    }
    assert not (root / "datasets").exists()
    assert (root / "attachments" / "catalogue.json").read_text() == "preserved"


def test_clean_db_failure_preserves_output(
    clean_target: tuple[MagicMock, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    connection, root = clean_target
    monkeypatch.setattr("builtins.input", lambda prompt: "CLEAN")
    connection.execute.side_effect = RuntimeError("locked")
    with pytest.raises(RuntimeError, match="locked"):
        cleanup.clean_dataset()
    assert (root / "datasets").exists()


def test_cleanup_requires_truncate_privilege(monkeypatch: pytest.MonkeyPatch) -> None:
    table = Table("users", MetaData(), Column("id", Integer, primary_key=True))
    monkeypatch.setattr(cleanup, "_tables", lambda: {"users": table})
    connection = MagicMock()
    connection.execute.return_value.scalar_one.return_value = False
    with pytest.raises(BenchmarkDatabaseError, match="TRUNCATE"):
        cleanup._cleanup_plan(connection)


@pytest.mark.parametrize(
    "args", [["--generate"], ["--validate"], ["--clean", "--generate"]]
)
def test_cli_rejects_ambiguous_commands(args: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2


def test_clean_requires_no_config(monkeypatch: pytest.MonkeyPatch) -> None:
    clean = MagicMock(return_value=True)
    monkeypatch.setattr(cleanup, "clean_dataset", clean)
    assert main(["--clean"]) == 0
    clean.assert_called_once_with()


def test_validate_existing_does_not_replace_manifest(
    config: GeneratorConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "managed_output", lambda root: root)
    directory = config.output_directory / "datasets" / config.dataset_name
    directory.mkdir(parents=True)
    manifest = directory / "dataset_manifest.json"
    manifest.write_text("original")
    monkeypatch.setattr(runner, "validate_dataset", lambda c: _report())
    monkeypatch.setattr(runner, "generate_figures", lambda *args: [])
    assert runner.validate_existing(config)["valid"]
    assert manifest.read_text() == "original"


def test_clean_accepts_explicit_config(monkeypatch: pytest.MonkeyPatch) -> None:
    clean = MagicMock(return_value=True)
    monkeypatch.setattr(cleanup, "clean_dataset", clean)
    assert main(["--clean", "--config", str(CONFIG)]) == 0
    clean.assert_called_once_with(load_config(CONFIG))


def test_common_configured_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yaml

    configs = tmp_path / "configs"
    configs.mkdir()
    root = tmp_path / "custom" / "output"
    config = load_config(CONFIG).model_dump(mode="json")
    config["output_directory"] = str(root)
    (configs / "one.yaml").write_text(yaml.safe_dump(config))
    (configs / "two.yml").write_text(yaml.safe_dump(config))
    monkeypatch.setattr(cleanup, "CONFIG_DIRECTORY", configs)
    assert cleanup.cleanup_output() == root
    config["output_directory"] = str(tmp_path / "other")
    (configs / "two.yml").write_text(yaml.safe_dump(config))
    with pytest.raises(ValueError, match="different output directories"):
        cleanup.cleanup_output()
    assert cleanup.cleanup_output(load_config(configs / "one.yaml")) == root


def test_missing_configs_refuses_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cleanup, "CONFIG_DIRECTORY", tmp_path)
    with pytest.raises(ValueError, match="No dataset configurations"):
        cleanup.cleanup_output()


def test_custom_output_and_unsafe_paths(tmp_path: Path) -> None:
    root = tmp_path / "custom" / "output"
    assert cleanup.managed_output(root) == root
    root.mkdir(parents=True)
    link = tmp_path / "alias"
    link.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError, match="Unsafe output"):
        cleanup.managed_output(link / "nested")
    (root / "datasets").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="Unsafe output"):
        cleanup.managed_output(root)
    with pytest.raises(ValueError, match="Unsafe output"):
        cleanup.managed_output(Path.cwd())


def test_preflight_supports_nonexistent_custom_root(
    config: GeneratorConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    root = config.output_directory / "new" / "nested"
    config = config.model_copy(update={"output_directory": root})
    connection = MagicMock()
    connection.execute.return_value.first.return_value = None

    @contextmanager
    def reader() -> Iterator:
        yield connection

    monkeypatch.setattr(runner, "open_benchmark_reader", reader)
    monkeypatch.setattr(runner, "_tables", lambda: {})
    disk = MagicMock(return_value=SimpleNamespace(free=200_000_000_000))
    monkeypatch.setattr(runner.shutil, "disk_usage", disk)
    assert runner.preflight(config) == root / "datasets" / config.dataset_name
    disk.assert_called_once_with(root.parent.parent)
    assert not root.exists()
