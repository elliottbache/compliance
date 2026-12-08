from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

from scalability.dataset_generator.config import RELATIONSHIPS, load_config
from scalability.dataset_generator.distributions import (
    build_cardinality_histogram,
    histogram_statistics,
    iter_cardinality_batches,
    negative_binomial_probabilities,
    reconcile_histogram,
    sample_attachment_sizes_mb,
    sites_per_client_probabilities,
)


@pytest.mark.parametrize(
    ("minimum", "maximum", "mean"),
    [(0, 56, 14), (0, 50, 10), (0, 100, 20), (1, 150, 30), (1, 500, 100), (2, 10, 3)],
)
def test_calibration(minimum: int, maximum: int, mean: float) -> None:
    probabilities = negative_binomial_probabilities(minimum, maximum, mean)
    values = np.arange(minimum, maximum + 1)
    assert len(probabilities) == maximum - minimum + 1
    assert np.all(probabilities >= 0)
    assert probabilities.sum() == pytest.approx(1)
    assert values @ probabilities == pytest.approx(mean, abs=1e-10)
    # Adjacent probabilities imply one constant negative-binomial parameter.
    k = np.arange(len(probabilities) - 1)
    ratios = probabilities[1:] / probabilities[:-1] * (k + 1) / (k + 2)
    np.testing.assert_allclose(ratios, ratios[0])
    assert 0 < ratios[0] < 1


@pytest.mark.parametrize(
    ("minimum", "maximum", "mean"),
    [(0, 50, 40), (0, 6, 4), (1, 5, 0), (0, 5, float("nan")), (5, 1, 5)],
)
def test_invalid_calibration(minimum: int, maximum: int, mean: float) -> None:
    with pytest.raises(ValueError):
        negative_binomial_probabilities(minimum, maximum, mean)


def test_minimum_and_fixed_cardinality() -> None:
    np.testing.assert_array_equal(negative_binomial_probabilities(0, 2, 0), [1, 0, 0])
    np.testing.assert_array_equal(negative_binomial_probabilities(1, 1, 1), [1])


def test_site_mixture() -> None:
    probabilities = sites_per_client_probabilities(1.1)
    assert probabilities[0] == pytest.approx(0.95)
    assert probabilities.sum() == pytest.approx(1)
    assert np.arange(1, 11) @ probabilities == pytest.approx(1.1)
    assert np.arange(2, 11) @ (probabilities[1:] / 0.05) == pytest.approx(3)


def test_all_single_site_clients() -> None:
    np.testing.assert_array_equal(sites_per_client_probabilities(1), [1] + [0] * 9)


@pytest.mark.parametrize("mean", [0.9, 1.02, 1.5])
def test_unsupported_site_mixture(mean: float) -> None:
    with pytest.raises(ValueError):
        sites_per_client_probabilities(mean)


@pytest.mark.parametrize("target", [0, 2, 5, 7, 10])
def test_reconciliation_in_both_directions(target: int) -> None:
    initial = np.array([1, 3, 1], dtype=np.int64)
    original = initial.copy()
    result = reconcile_histogram(initial, 0, target, np.random.default_rng(42))
    assert result.sum() == 5
    assert result @ np.arange(3) == target
    assert np.all(result >= 0)
    np.testing.assert_array_equal(initial, original)
    # Each unit changes two frequency bins, with possible cancellation.
    assert np.abs(result - initial).sum() <= 2 * abs(target - 5)


def test_reconciliation_with_shift() -> None:
    result = reconcile_histogram(np.array([2, 3]), 1, 10, np.random.default_rng(42))
    np.testing.assert_array_equal(result, [0, 5])


def test_impossible_reconciliation() -> None:
    with pytest.raises(ValueError, match="outside"):
        reconcile_histogram(np.array([1, 2]), 1, 10, np.random.default_rng(42))


@pytest.mark.parametrize("name", ["development", "medium", "large", "multinational"])
def test_all_configuration_histograms(name: str) -> None:
    path = Path(__file__).resolve().parents[1] / "configs" / f"{name}.yaml"
    config = load_config(path)
    rng = np.random.default_rng(config.database_seed)
    for relationship, (parent, child, minimum, maximum) in RELATIONSHIPS.items():
        if relationship == "finding_links_per_attachment":
            continue
        histogram = build_cardinality_histogram(
            relationship,
            getattr(config.counts, parent),
            getattr(config.counts, child),
            rng,
        )
        assert len(histogram) == maximum - minimum + 1
        assert histogram.sum() == getattr(config.counts, parent)
        assert histogram @ np.arange(minimum, maximum + 1) == getattr(
            config.counts, child
        )
        assert np.all(histogram >= 0)


def test_histogram_empty_parents() -> None:
    histogram = build_cardinality_histogram(
        "findings_per_certification", 0, 0, np.random.default_rng(42)
    )
    assert len(histogram) == 51
    assert histogram.sum() == 0


@pytest.mark.parametrize(
    ("relationship", "parents", "children"),
    [
        ("unknown", 1, 1),
        ("finding_links_per_attachment", 1, 1),
        ("findings_per_certification", 0, 1),
        ("findings_per_certification", 5, 200),
    ],
)
def test_invalid_relationship_counts(
    relationship: str, parents: int, children: int
) -> None:
    with pytest.raises(ValueError):
        build_cardinality_histogram(
            relationship, parents, children, np.random.default_rng(42)
        )


def test_histogram_reproducibility() -> None:
    first = build_cardinality_histogram(
        "findings_per_certification", 1000, 10000, np.random.default_rng(42)
    )
    second = build_cardinality_histogram(
        "findings_per_certification", 1000, 10000, np.random.default_rng(42)
    )
    np.testing.assert_array_equal(first, second)


@pytest.mark.parametrize("batch_size", [1, 3, 7, 30])
def test_batch_assignment_preserves_histogram(batch_size: int) -> None:
    histogram = np.array([2, 0, 8, 10], dtype=np.int64)
    original = histogram.copy()
    batches = list(
        iter_cardinality_batches(histogram, 1, batch_size, np.random.default_rng(42))
    )
    assert all(0 < len(batch) <= batch_size for batch in batches)
    actual = np.concatenate(batches)
    np.testing.assert_array_equal(np.bincount(actual - 1, minlength=4), original)
    np.testing.assert_array_equal(histogram, original)


def test_batch_assignment_reproducibility() -> None:
    histogram = np.array([20, 50, 30], dtype=np.int64)
    first = np.concatenate(
        list(iter_cardinality_batches(histogram, 0, 7, np.random.default_rng(42)))
    )
    second = np.concatenate(
        list(iter_cardinality_batches(histogram, 0, 7, np.random.default_rng(42)))
    )
    np.testing.assert_array_equal(first, second)


def test_empty_batch_assignment() -> None:
    batches = iter_cardinality_batches(
        np.zeros(3, dtype=np.int64), 0, 10, np.random.default_rng(42)
    )
    assert list(batches) == []


def test_invalid_batch_size() -> None:
    with pytest.raises(ValueError):
        next(iter_cardinality_batches(np.array([2]), 0, 0, np.random.default_rng(42)))


def test_large_population_guard() -> None:
    with pytest.raises(ValueError, match="one billion"):
        next(
            iter_cardinality_batches(
                np.array([10**9]), 0, 10, np.random.default_rng(42)
            )
        )


def test_histogram_statistics() -> None:
    result = histogram_statistics(np.array([0, 10, 8, 1, 1, 0]), 1)
    assert result == {
        "parents": 20,
        "children": 53,
        "minimum": 2,
        "mean": 2.65,
        "maximum": 5,
        "p50": 2,
        "p95": 4,
        "p99": 5,
    }


def test_empty_histogram_statistics() -> None:
    result = histogram_statistics(np.array([0, 0]), 0)
    assert result["parents"] == result["children"] == 0
    assert all(
        result[key] is None
        for key in ("minimum", "mean", "maximum", "p50", "p95", "p99")
    )


def test_attachment_sizes() -> None:
    samples = sample_attachment_sizes_mb(500_000, np.random.default_rng(42))
    assert len(samples) == 500_000
    assert np.all((samples > 0) & (samples < 100))
    assert samples.mean() == pytest.approx(5, abs=0.05)
    np.testing.assert_allclose(
        np.quantile(samples, [0.5, 0.95, 0.99]), [3.05, 15.77, 30.97], rtol=0.025
    )


def test_attachment_redraw_not_clipping() -> None:
    rng = MagicMock()
    rng.lognormal.side_effect = [
        np.array([120.0, 2.0, 150.0]),
        np.array([8.0, 110.0]),
        np.array([4.0]),
    ]
    np.testing.assert_array_equal(sample_attachment_sizes_mb(3, rng), [8, 2, 4])
    assert rng.lognormal.call_count == 3


def test_attachment_sampling_reproducible() -> None:
    np.testing.assert_array_equal(
        sample_attachment_sizes_mb(1000, np.random.default_rng(42)),
        sample_attachment_sizes_mb(1000, np.random.default_rng(42)),
    )


def test_empty_attachment_sample() -> None:
    assert sample_attachment_sizes_mb(0, np.random.default_rng(42)).size == 0


def test_negative_attachment_sample() -> None:
    with pytest.raises(ValueError):
        sample_attachment_sizes_mb(-1, np.random.default_rng(42))


def test_multinational_batch_assignment() -> None:
    rng = np.random.default_rng(42)
    histogram = build_cardinality_histogram(
        "findings_per_certification", 23_100_000, 231_000_000, rng
    )
    actual = np.zeros_like(histogram)
    for batch in iter_cardinality_batches(histogram, 0, 10_000, rng):
        assert len(batch) <= 10_000
        actual += np.bincount(batch, minlength=len(histogram))
    np.testing.assert_array_equal(actual, histogram)
