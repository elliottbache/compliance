"""Fixed statistical methodology for synthetic benchmark datasets."""

import math
from collections.abc import Iterator

import numpy as np
from numpy.random import Generator
from numpy.typing import NDArray

from scalability.dataset_generator.config import RELATIONSHIPS

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

LOGNORMAL_MU = 1.115611601739
LOGNORMAL_SIGMA = 1.0
MAX_ATTACHMENT_MB = 100.0
SINGLE_SITE_SHARE = 0.95


def negative_binomial_probabilities(
    minimum: int, maximum: int, target_mean: float
) -> FloatArray:
    """Calibrate the shifted, truncated negative binomial (r=2).

    Index i represents cardinality minimum + i. The upper limiting mean
    at p=0 is not attainable for a nondegenerate negative binomial.
    """
    if minimum < 0 or maximum < minimum or not math.isfinite(target_mean):
        raise ValueError("Invalid cardinality bounds or mean")
    if target_mean < minimum:
        raise ValueError(f"Target mean {target_mean} is below minimum {minimum}")
    if target_mean == minimum:
        probabilities = np.zeros(maximum - minimum + 1, dtype=np.float64)
        probabilities[0] = 1.0
        return probabilities

    limiting_mean = minimum + 2 * (maximum - minimum) / 3
    if target_mean >= limiting_mean:
        raise ValueError(
            f"Target mean {target_mean} is not attainable: upper limiting "
            f"mean is {limiting_mean:.10g} for bounds [{minimum}, {maximum}], r=2"
        )

    k = np.arange(maximum - minimum + 1, dtype=np.float64)
    # p**2 cancels when normalizing; omitting it avoids underflow near p=0.
    low, high = 0.0, 1.0
    for _ in range(64):
        p = (low + high) / 2
        weights = (k + 1) * (1 - p) ** k
        probabilities = weights / weights.sum()
        mean = minimum + float(k @ probabilities)
        if abs(mean - target_mean) <= 1e-12:
            return probabilities
        if mean > target_mean:
            low = p
        else:
            high = p

    if not math.isclose(mean, target_mean, rel_tol=0, abs_tol=1e-10):
        raise ValueError(f"Could not calibrate target mean {target_mean}")
    return probabilities


def sites_per_client_probabilities(target_mean: float) -> FloatArray:
    """95% single-site clients; calibrate the remaining tail on 2-10 sites."""
    if not math.isfinite(target_mean):
        raise ValueError("Invalid sites_per_client mean")
    # An explicitly all-single-site population is the deterministic endpoint.
    if target_mean == 1:
        return negative_binomial_probabilities(1, 10, 1)
    tail_share = 1 - SINGLE_SITE_SHARE
    tail_mean = (target_mean - SINGLE_SITE_SHARE) / tail_share
    if math.isclose(tail_mean, 2, rel_tol=0, abs_tol=1e-12):
        tail_mean = 2.0
    tail = negative_binomial_probabilities(2, 10, tail_mean)
    return np.concatenate(([SINGLE_SITE_SHARE], tail_share * tail))


def reconcile_histogram(
    histogram: IntArray, minimum: int, target_total: int, rng: Generator
) -> IntArray:
    """Return a corrected copy using random eligible one-child adjustments.

    Each step chooses a uniformly random eligible parent, represented by
    its frequency bin. Parent count stays fixed; each step changes the
    aggregate child count by exactly one.
    """
    if minimum < 0 or histogram.ndim != 1 or not histogram.size:
        raise ValueError("Invalid cardinality histogram")
    if not np.issubdtype(histogram.dtype, np.integer) or np.any(histogram < 0):
        raise ValueError("Histogram frequencies must be non-negative integers")
    counts = histogram.astype(np.int64, copy=True)
    parents = int(counts.sum())
    maximum = minimum + len(counts) - 1
    if not parents * minimum <= target_total <= parents * maximum:
        raise ValueError("Target total is outside the cardinality bounds")

    current = int(counts @ np.arange(minimum, maximum + 1, dtype=np.int64))
    delta = target_total - current
    direction = 1 if delta > 0 else -1
    for _ in range(abs(delta)):
        eligible = counts[:-1] if direction == 1 else counts[1:]
        # Sample a parent uniformly, not a frequency bin uniformly.
        cumulative = np.cumsum(eligible)
        draw = rng.integers(int(cumulative[-1]))
        source = int(np.searchsorted(cumulative, draw, side="right"))
        if direction == -1:
            source += 1
        counts[source] -= 1
        counts[source + direction] += 1

    return counts


def build_cardinality_histogram(
    relationship: str, parent_count: int, child_count: int, rng: Generator
) -> IntArray:
    """Sample and reconcile a relationship using fixed case study bounds.

    Finding links need certification-specific capacity and are handled
    separately by conditional_link_histograms().
    """
    if relationship not in RELATIONSHIPS:
        raise ValueError(f"Unknown relationship: {relationship}")
    if relationship == "finding_links_per_attachment":
        raise ValueError("Finding links require certification-specific calibration")
    _, _, minimum, maximum = RELATIONSHIPS[relationship]
    if parent_count < 0 or not (
        parent_count * minimum <= child_count <= parent_count * maximum
    ):
        raise ValueError(f"{relationship}: infeasible parent/child counts")
    if parent_count == 0:
        return np.zeros(maximum - minimum + 1, dtype=np.int64)

    target_mean = child_count / parent_count
    try:
        if relationship == "sites_per_client":
            probabilities = sites_per_client_probabilities(target_mean)
        else:
            probabilities = negative_binomial_probabilities(
                minimum, maximum, target_mean
            )
    except ValueError as exc:
        raise ValueError(f"{relationship}: {exc}") from exc

    frequencies = rng.multinomial(parent_count, probabilities)
    return reconcile_histogram(frequencies, minimum, child_count, rng)


def iter_cardinality_batches(
    histogram: IntArray, minimum: int, batch_size: int, rng: Generator
) -> Iterator[IntArray]:
    """Assign remaining frequencies randomly to parents in bounded batches.

    A multivariate hypergeometric draw selects counts without replacement;
    shuffling the expanded batch randomizes the order within that batch.
    The input histogram remains unchanged for subsequent reporting.
    """
    if batch_size <= 0 or minimum < 0 or histogram.ndim != 1 or not histogram.size:
        raise ValueError("Invalid batch size, cardinality minimum or histogram")
    if not np.issubdtype(histogram.dtype, np.integer) or np.any(histogram < 0):
        raise ValueError("Histogram frequencies must be non-negative integers")
    remaining = histogram.astype(np.int64, copy=True)
    total = int(remaining.sum())
    if total >= 10**9:
        raise ValueError(
            "Histogram population must be below one billion for batched sampling"
        )
    values = np.arange(minimum, minimum + len(remaining), dtype=np.int64)
    while total:
        size = min(batch_size, total)
        selected = rng.multivariate_hypergeometric(remaining, size, method="marginals")
        batch = np.repeat(values, selected)
        rng.shuffle(batch)
        remaining -= selected
        total -= size
        yield batch


def sample_attachment_sizes_mb(size: int, rng: Generator) -> FloatArray:
    """Sample the right-truncated log-normal; redraw rather than clip."""
    if size < 0:
        raise ValueError("Sample size must be non-negative")
    samples = rng.lognormal(LOGNORMAL_MU, LOGNORMAL_SIGMA, size=size)
    rejected = samples > MAX_ATTACHMENT_MB
    while np.any(rejected):
        samples[rejected] = rng.lognormal(
            LOGNORMAL_MU, LOGNORMAL_SIGMA, size=int(rejected.sum())
        )
        rejected = samples > MAX_ATTACHMENT_MB
    return samples


def histogram_statistics(
    histogram: IntArray, minimum: int
) -> dict[str, int | float | None]:
    """Summarize cardinalities without expanding them; nearest-rank quantiles."""
    if minimum < 0 or histogram.ndim != 1 or not histogram.size:
        raise ValueError("Invalid cardinality histogram")
    if not np.issubdtype(histogram.dtype, np.integer) or np.any(histogram < 0):
        raise ValueError("Histogram frequencies must be non-negative integers")
    parents = int(histogram.sum())
    values = np.arange(minimum, minimum + len(histogram), dtype=np.int64)
    children = int(histogram @ values)
    result: dict[str, int | float | None] = {
        "parents": parents,
        "children": children,
        "minimum": None,
        "mean": None,
        "maximum": None,
        "p50": None,
        "p95": None,
        "p99": None,
    }
    if parents:
        occupied = np.flatnonzero(histogram)
        cumulative = np.cumsum(histogram)
        result.update(
            minimum=minimum + int(occupied[0]),
            maximum=minimum + int(occupied[-1]),
            mean=children / parents,
        )
        for percentile in (50, 95, 99):
            rank = (percentile * parents + 99) // 100
            result[f"p{percentile}"] = minimum + int(np.searchsorted(cumulative, rank))
    return result


def conditional_link_histograms(
    capacity_counts: IntArray, target_total: int, rng: Generator
) -> IntArray:
    """Calibrate one r=2 NB parameter across capacities 0-5, then reconcile.

    Row c contains the frequencies of 0..c links for attachments with cap c.
    Corrections select eligible attachments uniformly across all categories.
    """
    if (
        capacity_counts.shape != (6,)
        or not np.issubdtype(capacity_counts.dtype, np.integer)
        or np.any(capacity_counts < 0)
    ):
        raise ValueError("Expected six nonnegative integer capacity counts")
    n = int(capacity_counts.sum())
    k = np.arange(6, dtype=np.int64)
    capacity = int(capacity_counts @ k)
    if target_total < 0 or target_total > capacity:
        raise ValueError("Finding links exceed available capacity")
    hist = np.zeros((6, 6), dtype=np.int64)
    if target_total == 0:
        hist[:, 0] = capacity_counts
        return hist
    if 3 * target_total >= 2 * capacity:
        raise ValueError("Finding-link mean exceeds attainable truncated NB range")
    target_mean = target_total / n
    low, high = 0.0, 1.0
    probabilities: list[FloatArray] = []
    for _ in range(64):
        p = (low + high) / 2
        probabilities = []
        mean = 0.0
        for c in range(6):
            values = k[: c + 1]
            weights = (values + 1) * (1 - p) ** values
            probs = weights / weights.sum()
            probabilities.append(probs)
            mean += int(capacity_counts[c]) / n * float(values @ probs)
        if abs(mean - target_mean) <= 1e-12:
            break
        if mean > target_mean:
            low = p
        else:
            high = p
    for c, probs in enumerate(probabilities):
        hist[c, : c + 1] = rng.multinomial(int(capacity_counts[c]), probs)
    delta = target_total - int(hist.sum(axis=0) @ k)
    direction = 1 if delta > 0 else -1
    eligible = [
        (c, j) for c in range(6) for j in range(c + 1) if 0 <= j + direction <= c
    ]
    for _ in range(abs(delta)):
        cumulative = np.cumsum([hist[c, j] for c, j in eligible])
        index = int(
            np.searchsorted(cumulative, rng.integers(int(cumulative[-1])), side="right")
        )
        c, j = eligible[index]
        hist[c, j] -= 1
        hist[c, j + direction] += 1
    return hist
