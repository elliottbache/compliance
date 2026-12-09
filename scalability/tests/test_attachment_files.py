import hashlib
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from scalability.dataset_generator.config import StorageLimits, load_config
from scalability.dataset_generator.generators.attachments import files
from scalability.dataset_generator.generators.attachments.catalogue import (
    FORMATS,
    MAX_BYTES,
    MIME_TYPES,
    AttachmentCatalogue,
    AttachmentFile,
    AttachmentFormat,
    attachment_id,
    load_catalogue,
    relative_path,
    sha256_file,
    size_is_valid,
    target_sizes,
)

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "development.yaml"


def test_size_grid() -> None:
    sizes = target_sizes()
    assert len(sizes) == len(set(sizes)) == 32
    assert sizes[0] == 100_000
    assert sizes[-1] == MAX_BYTES
    assert sizes == tuple(sorted(sizes))
    assert sum(sizes) * 5 == pytest.approx(2.52e9, rel=0.01)


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("index", [0, 15])
def test_valid_file(tmp_path: Path, fmt: AttachmentFormat, index: int) -> None:
    entry = files.generate_attachment_file(tmp_path, fmt, index, 43)
    path = tmp_path / entry.path
    assert path.is_file()
    assert size_is_valid(path.stat().st_size, target_sizes()[index])
    assert sha256_file(path) == entry.sha256
    assert entry.mime_type == MIME_TYPES[fmt]
    assert files._mime_type(path) == MIME_TYPES[fmt]


@pytest.mark.parametrize("fmt", FORMATS)
def test_reproducibility_and_variant(tmp_path: Path, fmt: AttachmentFormat) -> None:
    a = files.generate_attachment_file(tmp_path / "a", fmt, 0, 43)
    b = files.generate_attachment_file(tmp_path / "b", fmt, 0, 43)
    c = files.generate_attachment_file(tmp_path / "a", fmt, 0, 43, variant=1)
    assert a == b
    assert c.sha256 != a.sha256
    assert c.payload_id != a.payload_id


def test_refuses_overwrite(tmp_path: Path) -> None:
    files.generate_attachment_file(tmp_path, "txt", 0, 43)
    with pytest.raises(FileExistsError):
        files.generate_attachment_file(tmp_path, "txt", 0, 43)


def test_wrong_format(tmp_path: Path) -> None:
    path = tmp_path / "wrong.png"
    path.write_text("x" * 100_000)
    with pytest.raises(ValueError, match="MIME"):
        files.validate_file(path, "png", 100_000)


def test_strict_maximum() -> None:
    assert size_is_valid(98_000_000, MAX_BYTES)
    assert not size_is_valid(MAX_BYTES + 1, MAX_BYTES)
    assert not size_is_valid(97_999_999, MAX_BYTES)


def _entry(fmt: AttachmentFormat, index: int) -> AttachmentFile:
    identifier = attachment_id(fmt, index)
    return AttachmentFile(
        format=fmt,
        size_index=index,
        variant=0,
        payload_id=identifier,
        path=relative_path(fmt, index),
        mime_type=MIME_TYPES[fmt],
        target_size_bytes=target_sizes()[index],
        actual_size_bytes=target_sizes()[index],
        sha256=hashlib.sha256(identifier.encode()).hexdigest(),
    )


@pytest.fixture
def catalogue() -> AttachmentCatalogue:
    return AttachmentCatalogue(
        attachment_seed=43,
        files=tuple(_entry(fmt, i) for fmt in FORMATS for i in range(32)),
    )


def test_catalogue_roundtrip(tmp_path: Path, catalogue: AttachmentCatalogue) -> None:
    catalogue.save(tmp_path)
    assert load_catalogue(tmp_path) == catalogue
    assert catalogue.nearest("pdf", 0).size_index == 0
    assert catalogue.nearest("jpeg", MAX_BYTES).size_index == 31
    assert catalogue.nearest("png", 120_000).size_index == 1
    assert catalogue.nearest("txt", 112_500).size_index == 0


def test_missing_or_duplicate_entry(catalogue: AttachmentCatalogue) -> None:
    with pytest.raises(ValidationError, match="160 base files"):
        AttachmentCatalogue(attachment_seed=43, files=catalogue.files[:-1])
    with pytest.raises(ValidationError, match="Duplicate"):
        AttachmentCatalogue(
            attachment_seed=43, files=catalogue.files + catalogue.files[:1]
        )


def test_unsafe_path() -> None:
    entry = _entry("pdf", 0).model_dump()
    entry["path"] = "../outside.pdf"
    with pytest.raises(ValidationError, match="Inconsistent"):
        AttachmentFile.model_validate(entry)


def test_tampering_detected(tmp_path: Path, catalogue: AttachmentCatalogue) -> None:
    entry = catalogue.files[0]
    path = tmp_path / entry.path
    path.parent.mkdir()
    path.write_bytes(b"x" * entry.actual_size_bytes)
    with pytest.raises(ValueError, match="integrity failure"):
        catalogue.verify(tmp_path)


def test_storage_limit(tmp_path: Path) -> None:
    config = load_config(CONFIG).model_copy(
        update={
            "output_directory": tmp_path,
            "limits": StorageLimits(total_dataset_gb=1),
        }
    )
    with pytest.raises(ValueError, match="storage limit"):
        files.generate_attachment_files(config)
    assert not (tmp_path / "attachments").exists()


def test_pool_publication_and_reuse(
    tmp_path: Path, catalogue: AttachmentCatalogue
) -> None:
    config = load_config(CONFIG).model_copy(update={"output_directory": tmp_path})
    with patch.object(
        files, "generate_attachment_file", side_effect=catalogue.files
    ) as generate:
        assert files.generate_attachment_files(config) == catalogue
        assert generate.call_count == 160
    with patch.object(AttachmentCatalogue, "verify") as verify:
        assert files.generate_attachment_files(config) == catalogue
        verify.assert_called_once()
    with pytest.raises(ValueError, match="different seed"):
        files.generate_attachment_files(
            config.model_copy(update={"attachment_seed": 44})
        )


def test_generation_failure_does_not_publish(tmp_path: Path) -> None:
    config = load_config(CONFIG).model_copy(update={"output_directory": tmp_path})
    with (
        patch.object(
            files, "generate_attachment_file", side_effect=ValueError("failed")
        ),
        pytest.raises(ValueError, match="failed"),
    ):
        files.generate_attachment_files(config)
    assert not (tmp_path / "attachments").exists()
    assert not list(tmp_path.iterdir())


def test_output_directory() -> None:
    assert load_config(CONFIG).output_directory == Path(
        "scalability/dataset_generator/output"
    )
