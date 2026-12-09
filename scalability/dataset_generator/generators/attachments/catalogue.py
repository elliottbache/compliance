"""Catalogue of reusable physical attachment files (not logical records)."""

import hashlib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AttachmentFormat = Literal["pdf", "jpeg", "png", "txt", "docx"]
FORMATS: tuple[AttachmentFormat, ...] = ("pdf", "jpeg", "png", "txt", "docx")
MIME_TYPES = {
    "pdf": "application/pdf",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "txt": "text/plain",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
MAX_BYTES = 100_000_000
SIZE_TOLERANCE = 0.02
CATALOGUE_NAME = "catalogue.json"


def target_sizes() -> tuple[int, ...]:
    """Return the 32 nominal sizes in decimal bytes."""
    return tuple(min(round(100_000 * 1.25**i), MAX_BYTES) for i in range(32))


def attachment_id(fmt: AttachmentFormat, index: int, variant: int = 0) -> str:
    if not 0 <= index < len(target_sizes()) or not 0 <= variant <= 999:
        raise ValueError("Invalid attachment size index or variant")
    return f"{fmt}_{index:03d}_{variant:03d}"


def relative_path(fmt: AttachmentFormat, index: int, variant: int = 0) -> str:
    extension = "jpg" if fmt == "jpeg" else fmt
    return f"{fmt}/{attachment_id(fmt, index, variant)}.{extension}"


def size_is_valid(actual: int, target: int) -> bool:
    return 0 < actual <= MAX_BYTES and abs(actual - target) <= target * SIZE_TOLERANCE


def sha256_file(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class AttachmentFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    format: AttachmentFormat
    size_index: int = Field(ge=0, lt=32, strict=True)
    variant: int = Field(ge=0, le=999, strict=True)
    payload_id: str
    path: str
    mime_type: str
    target_size_bytes: int
    actual_size_bytes: int
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_entry(self) -> "AttachmentFile":
        if (
            self.payload_id != attachment_id(self.format, self.size_index, self.variant)
            or self.path != relative_path(self.format, self.size_index, self.variant)
            or self.mime_type != MIME_TYPES[self.format]
            or self.target_size_bytes != target_sizes()[self.size_index]
            or not size_is_valid(self.actual_size_bytes, self.target_size_bytes)
        ):
            raise ValueError("Inconsistent attachment catalogue entry")
        return self


class AttachmentCatalogue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    attachment_seed: int = Field(ge=0, strict=True)
    # Version 2 identifies the Spanish-content file collection.
    format_version: Literal[2] = 2
    files: tuple[AttachmentFile, ...]

    @model_validator(mode="after")
    def validate_entries(self) -> "AttachmentCatalogue":
        ids = {entry.payload_id for entry in self.files}
        hashes = {entry.sha256 for entry in self.files}
        if len(ids) != len(self.files) or len(hashes) != len(self.files):
            raise ValueError("Duplicate attachment identifiers or hashes")
        expected = {attachment_id(fmt, i) for fmt in FORMATS for i in range(32)}
        if {entry.payload_id for entry in self.files if entry.variant == 0} != expected:
            raise ValueError("Catalogue must contain all 160 base files")
        return self

    def nearest(self, fmt: AttachmentFormat, size_bytes: float) -> AttachmentFile:
        """Select nearest base file by actual size; smaller wins a tie."""
        if not 0 <= size_bytes <= MAX_BYTES:
            raise ValueError("Requested attachment size outside supported range")
        return min(
            (
                entry
                for entry in self.files
                if entry.format == fmt and entry.variant == 0
            ),
            key=lambda entry: (
                abs(entry.actual_size_bytes - size_bytes),
                entry.actual_size_bytes,
            ),
        )

    def verify(self, directory: Path) -> None:
        """Verify expected sizes and hashes before reusing a complete pool."""
        for entry in self.files:
            path = directory / entry.path
            if path.resolve().parent != (directory.resolve() / entry.format):
                raise ValueError(f"Unsafe attachment path: {entry.path}")
            if (
                path.stat().st_size != entry.actual_size_bytes
                or sha256_file(path) != entry.sha256
            ):
                raise ValueError(f"Attachment integrity failure: {entry.path}")

    def save(self, directory: Path) -> None:
        """Publish the catalogue only after all files have been validated."""
        temporary = directory / (CATALOGUE_NAME + ".tmp")
        temporary.write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8")
        temporary.replace(directory / CATALOGUE_NAME)


def load_catalogue(directory: Path) -> AttachmentCatalogue:
    return AttachmentCatalogue.model_validate_json(
        (directory / CATALOGUE_NAME).read_text(encoding="utf-8")
    )
