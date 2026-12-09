"""Keep user-facing content Spanish and attachment paths ASCII."""

from pathlib import Path

import pytest
from docx import Document
from pydantic import ValidationError
from pypdf import PdfReader

from scalability.dataset_generator.generators.attachments import files, records
from scalability.dataset_generator.generators.attachments.catalogue import (
    AttachmentCatalogue,
    AttachmentFormat,
    relative_path,
)
from scalability.dataset_generator.generators.certifications_findings import (
    FINDING_DESCRIPTIONS,
)
from scalability.dataset_generator.generators.regulations_rules import RULE_DESCRIPTIONS


def test_translated_templates() -> None:
    assert RULE_DESCRIPTIONS[0].startswith("Los equipos deberán")
    assert FINDING_DESCRIPTIONS[0][0].startswith("Se detectaron")
    assert records.DESCRIPTIONS[1] == "Documentación justificativa de la inspección"
    assert all(relative_path(fmt, 0).isascii() for fmt in files.FORMATS)


@pytest.mark.parametrize("offset", range(4))
def test_text_utf8_exact_byte_length(tmp_path: Path, offset: int) -> None:
    path = tmp_path / "informe.txt"
    # Exercise cuts both inside and outside multibyte accented characters.
    paragraph = files.REPORT_TEXT.encode("utf-8")
    identifier = "txt_000_000"
    header = f"Informe de inspección sintético {identifier}\n".encode()
    target = len(header) + len(paragraph) + paragraph.index("ó".encode()) + offset
    files._write_text(path, target, identifier)
    assert path.stat().st_size == target
    assert path.read_text(encoding="utf-8").startswith(
        "Informe de inspección sintético"
    )


@pytest.mark.parametrize("fmt", ["txt", "pdf", "docx"])
def test_spanish_report(tmp_path: Path, fmt: AttachmentFormat) -> None:
    entry = files.generate_attachment_file(tmp_path, fmt, 0, 43)
    path = tmp_path / entry.path
    if fmt == "txt":
        content = path.read_text(encoding="utf-8")
    elif fmt == "pdf":
        content = PdfReader(path).pages[0].extract_text()
    else:
        content = "\n".join(p.text for p in Document(path).paragraphs)
    assert "inspección" in content
    assert "The inspection" not in content
    assert entry.path.isascii()


def test_previous_catalogue_version_rejected() -> None:
    with pytest.raises(ValidationError, match="format_version"):
        AttachmentCatalogue.model_validate(
            {"format_version": 1, "attachment_seed": 43, "files": []}
        )
