import pytest


@pytest.fixture(autouse=True)
def benchmark_database_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_DB", "compliance_benchmark")
