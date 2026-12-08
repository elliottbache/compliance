"""Independent, reproducible random streams for synthetic data generation."""

from enum import IntEnum

import numpy as np
from numpy.random import Generator, SeedSequence


class DatabaseStream(IntEnum):
    """Stable stream identifiers; do not renumber existing members."""

    CLIENTS_SITES = 1
    USERS = 2
    CERTIFIERS = 3
    REGULATIONS_RULES = 4
    CERTIFICATIONS = 5
    FINDINGS = 6
    AUDIT = 7
    RAG = 8


class AttachmentStream(IntEnum):
    """Stable identifiers within the separate attachment seed domain."""

    PAYLOADS = 1
    METADATA = 2
    FINDING_LINKS = 3


def database_rng(seed: int, stream: DatabaseStream) -> Generator:
    """Create a fresh database stream; retain it throughout generation."""
    return np.random.default_rng(SeedSequence(seed, spawn_key=(0, int(stream))))


def attachment_rng(seed: int, stream: AttachmentStream) -> Generator:
    """Create a fresh attachment stream, even if both master seeds match."""
    return np.random.default_rng(SeedSequence(seed, spawn_key=(1, int(stream))))
