"""Plot persisted dataset distributions without replaying generation."""

import math
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from scalability.dataset_generator.distributions import (
    LOGNORMAL_MU,
    LOGNORMAL_SIGMA,
    MAX_ATTACHMENT_MB,
)
from scalability.dataset_generator.generators.attachments.catalogue import (
    FORMATS,
)


def _save(fig: Any, path: Path) -> None:
    try:
        fig.tight_layout()
        fig.savefig(path, dpi=150)
    finally:
        plt.close(fig)


def generate_figures(report: dict[str, Any], directory: Path) -> list[str]:
    """Write comparison figures from available validated observations."""
    output = directory / "figures"
    if output.is_symlink():
        raise ValueError("Unsafe figures directory")
    output.mkdir(exist_ok=True)
    names: list[str] = []
    for name, stats in report["relationship_distributions"].items():
        if name in ("documents_per_regulation", "embeddings_per_clause"):
            continue
        hist = {int(key): value for key, value in stats["histogram"].items()}
        population = sum(hist.values())
        if not population:
            continue
        expected = stats.get("theoretical_probabilities")
        target = {int(key): value for key, value in (expected or {}).items()}
        x = sorted(hist.keys() | target.keys())
        fig, ax = plt.subplots(figsize=(8, 4))
        ax.bar(
            x,
            [hist.get(k, 0) / population for k in x],
            alpha=0.55,
            label=f"Realized (n={population:,})",
        )
        if target:
            ax.plot(
                x, [target.get(k, 0) for k in x], label="Theoretical", linewidth=1.6
            )
        relationship = name.replace("_", " ").capitalize()
        ax.set(title=relationship, xlabel=relationship, ylabel="Probability")
        ax.legend()
        filename = name + ".png"
        _save(fig, output / filename)
        names.append("figures/" + filename)
    statistics = report["statistics"]
    sizes = statistics.get("attachment_size_histogram_mb", {})
    population = sum(sizes.values())
    if population:
        # Theoretical CDF of the right-truncated continuous log-normal.
        x = np.concatenate(([0.0], np.geomspace(0.001, MAX_ATTACHMENT_MB, 1000)))
        cdf = np.array(
            [
                (
                    0.0
                    if value == 0
                    else 0.5
                    * (
                        1
                        + math.erf(
                            (math.log(value) - LOGNORMAL_MU)
                            / (LOGNORMAL_SIGMA * math.sqrt(2))
                        )
                    )
                )
                for value in x
            ]
        )
        fig, ax = plt.subplots(figsize=(9, 4.5))
        ax.plot(x, cdf / cdf[-1], label="Theoretical")
        sampled = statistics.get("sampled_attachment_size_histogram")
        if sampled is not None and sum(sampled):
            # The sampled histogram only retains counts in 0.1 MB bins.
            edges = np.linspace(0, MAX_ATTACHMENT_MB, len(sampled) + 1)
            cumulative = np.concatenate(([0.0], np.cumsum(sampled) / sum(sampled)))
            ax.step(
                edges,
                cumulative,
                where="post",
                alpha=0.8,
                label=f"Sampled (binned, n={sum(sampled):,})",
            )
        # The realized histogram retains exact catalogue sizes, so no binning
        # is needed. A right-continuous step includes the mass at each size.
        observed = sorted((float(key), count) for key, count in sizes.items() if count)
        observed_x = [0.0, *(size for size, _ in observed), MAX_ATTACHMENT_MB]
        observed_y = np.concatenate(
            (
                [0.0],
                np.cumsum([count for _, count in observed]) / population,
                [1.0],
            )
        )
        ax.step(
            observed_x,
            observed_y,
            where="post",
            alpha=0.8,
            label=f"Realized (n={population:,})",
        )
        ax.set(
            title="Attachment sizes (CDF)",
            xlabel="Size (MB)",
            ylabel="Cumulative probability",
            ylim=(0, 1.02),
        )
        ax.set_xscale("symlog", linthresh=0.1)
        ax.set_xlim(0, MAX_ATTACHMENT_MB)
        ax.legend()
        _save(fig, output / "attachment_sizes.png")
        names.append("figures/attachment_sizes.png")
    formats = statistics.get("attachment_formats", {})
    if sum(formats.values()):
        x = np.arange(len(FORMATS))
        fig, ax = plt.subplots(figsize=(7, 4))
        ax.bar(x - 0.18, (0.2, 0.3, 0.3, 0.1, 0.1), width=0.36, label="Theoretical")
        ax.bar(
            x + 0.18,
            [formats[fmt] / sum(formats.values()) for fmt in FORMATS],
            width=0.36,
            label=f"Realized (n={sum(formats.values()):,})",
        )
        ax.set_xticks(x, [fmt.upper() for fmt in FORMATS])
        ax.set(ylabel="Probability", title="Attachment formats")
        ax.legend()
        _save(fig, output / "attachment_formats.png")
        names.append("figures/attachment_formats.png")
    return names
