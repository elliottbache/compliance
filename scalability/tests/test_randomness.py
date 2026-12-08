import numpy as np

from scalability.dataset_generator.randomness import (
    AttachmentStream,
    DatabaseStream,
    attachment_rng,
    database_rng,
)


def test_database_stream_reproducibility() -> None:
    first = database_rng(42, DatabaseStream.FINDINGS)
    second = database_rng(42, DatabaseStream.FINDINGS)
    np.testing.assert_array_equal(first.random(100), second.random(100))


def test_attachment_stream_reproducibility() -> None:
    first = attachment_rng(43, AttachmentStream.METADATA)
    second = attachment_rng(43, AttachmentStream.METADATA)
    np.testing.assert_array_equal(first.random(100), second.random(100))


def test_unrelated_stream_consumption_does_not_change_results() -> None:
    expected = database_rng(42, DatabaseStream.RAG).random(100)
    database_rng(42, DatabaseStream.AUDIT).random(10_000)
    actual = database_rng(42, DatabaseStream.RAG).random(100)
    np.testing.assert_array_equal(actual, expected)


def test_database_streams_are_distinct() -> None:
    samples = [database_rng(42, stream).bytes(32) for stream in DatabaseStream]
    assert len(set(samples)) == len(DatabaseStream)


def test_attachment_streams_are_distinct() -> None:
    samples = [attachment_rng(42, stream).bytes(32) for stream in AttachmentStream]
    assert len(set(samples)) == len(AttachmentStream)


def test_seed_domains_are_distinct_even_with_equal_seeds() -> None:
    db = database_rng(42, DatabaseStream.CLIENTS_SITES)
    attachment = attachment_rng(42, AttachmentStream.PAYLOADS)
    assert db.bytes(32) != attachment.bytes(32)


def test_changing_seed_changes_stream() -> None:
    first = database_rng(42, DatabaseStream.FINDINGS)
    second = database_rng(43, DatabaseStream.FINDINGS)
    assert first.bytes(32) != second.bytes(32)
