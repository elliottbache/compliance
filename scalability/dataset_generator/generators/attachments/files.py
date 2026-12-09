"""Generate and validate the physical files used by attachment benchmarks."""

import logging
import math
import shutil
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

import numpy as np
from docx import Document
from docx.shared import Inches
from PIL import Image, PngImagePlugin
from pypdf import PdfReader
from reportlab import rl_config
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from scalability.dataset_generator.config import GeneratorConfig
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
from scalability.dataset_generator.randomness import AttachmentStream, attachment_rng

LOGGER = logging.getLogger(__name__)
MAX_ATTEMPTS = 8
REPORT_TEXT = (
    "La inspección incluyó comprobaciones del estado de la instalación, "
    "la identificación de los equipos y los registros de mantenimiento "
    "disponibles. Se documentaron las observaciones para su revisión posterior. "
    "Las medidas correctoras y sus evidencias deberán registrarse antes de "
    "la próxima inspección.\n"
)


def _image(path: Path, fmt: str, pixels: int, seed: int, identifier: str) -> None:
    width = max(8, round(math.sqrt(pixels) / 8) * 8)
    height = max(1, round(pixels / width))
    rng = np.random.default_rng(seed)
    rgb = rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
    with Image.fromarray(rgb) as image:
        if fmt == "jpeg":
            image.save(
                path,
                format="JPEG",
                quality=95,
                subsampling=0,
                comment=identifier.encode("ascii"),
            )
        else:
            info = PngImagePlugin.PngInfo()
            info.add_text("Identificador del informe", identifier)
            image.save(path, format="PNG", pnginfo=info, compress_level=1)


def _write_text(path: Path, target: int, identifier: str) -> None:
    header = f"Informe de inspección sintético {identifier}\n".encode()
    paragraph = REPORT_TEXT.encode("utf-8")
    remaining = target - len(header)
    with path.open("wb") as file:
        file.write(header)
        block = paragraph * 1024
        while remaining >= len(block):
            file.write(block)
            remaining -= len(block)
        count, tail = divmod(remaining, len(paragraph))
        file.write(paragraph * count)
        # Do not split a multibyte UTF-8 character at the size boundary.
        final = paragraph[:tail].decode("utf-8", errors="ignore").encode("utf-8")
        file.write(final.ljust(tail, b" "))


def _normalize_docx(source: Path, target: Path) -> None:
    """Normalize ZIP timestamps and ensure DOCX MIME recognition."""
    priority = [
        "[Content_Types].xml",
        "_rels/.rels",
        "word/document.xml",
    ]

    with ZipFile(source) as original, ZipFile(target, "w") as normalized:
        names = priority + [
            name for name in original.namelist() if name not in priority
        ]

        for name in names:
            entry = original.getinfo(name)

            info = ZipInfo(
                entry.filename,
                date_time=(2000, 1, 1, 0, 0, 0),
            )
            info.compress_type = entry.compress_type
            info.external_attr = entry.external_attr

            with original.open(entry) as reader, normalized.open(info, "w") as writer:
                shutil.copyfileobj(reader, writer, length=1024 * 1024)


def _write_document(
    path: Path, fmt: str, pixels: int, pages: int, seed: int, identifier: str
) -> None:
    """Use distinct JPEG evidence images and a small report section per page."""
    with TemporaryDirectory(dir=path.parent) as temp:
        directory = Path(temp)
        seeds = np.random.SeedSequence(seed).generate_state(pages)
        if fmt == "pdf":
            report = canvas.Canvas(
                str(path), pagesize=A4, invariant=1, pageCompression=1
            )
            report.setTitle(f"Informe de inspección sintético {identifier}")
            report.setAuthor("Prueba de escalabilidad")
        else:
            document = Document()
            props = document.core_properties
            props.title = f"Informe de inspección sintético {identifier}"
            props.author = "Prueba de escalabilidad"
            props.created = props.modified = datetime(2000, 1, 1, tzinfo=UTC)
        for i, image_seed in enumerate(seeds):
            image_path = directory / f"image_{i}.jpg"
            _image(
                image_path,
                "jpeg",
                max(1, pixels // pages),
                int(image_seed),
                f"Evidencia {i:03d}",
            )
            if fmt == "pdf":
                report.setFont("Helvetica-Bold", 14)
                report.drawString(
                    48, 790, f"Informe de inspección sintético {identifier}"
                )
                report.setFont("Helvetica", 10)
                text = report.beginText(48, 760)
                for line in (
                    "La inspección incluyó comprobaciones del estado de la instalación.",
                    "Se verificó la identificación de los equipos.",
                    "Las observaciones se documentaron para su revisión posterior.",
                    "La imagen representa una evidencia fotográfica sintética.",
                ):
                    text.textLine(line)
                report.drawText(text)
                with image_path.open("rb") as image_file:
                    report.drawImage(
                        ImageReader(image_file), 48, 180, width=490, height=490
                    )
                report.showPage()
            else:
                if i:
                    document.add_page_break()
                document.add_heading(f"Informe de inspección {identifier}", level=1)
                document.add_paragraph(REPORT_TEXT)
                document.add_picture(str(image_path), width=Inches(5.5))
        if fmt == "pdf":
            report.save()
        else:
            raw = directory / "raw.docx"
            document.save(raw)
            _normalize_docx(raw, path)


def _mime_type(path: Path) -> str:
    # Already a dependency of the production backend (requires system libmagic).
    import magic

    return str(magic.from_file(str(path), mime=True))


def validate_file(path: Path, fmt: AttachmentFormat, target: int) -> None:
    """Check actual MIME, size and independently parse the format."""
    if not size_is_valid(path.stat().st_size, target):
        raise ValueError(f"Attachment size outside tolerance: {path.name}")
    actual_mime = _mime_type(path)
    expected_mime = MIME_TYPES[fmt]

    if actual_mime != expected_mime:
        raise ValueError(
            f"Unexpected MIME type for {path.name}: "
            f"expected {expected_mime}, detected {actual_mime}"
        )
    if fmt in ("jpeg", "png"):
        expected = fmt.upper()
        with Image.open(path) as image:
            if image.format != expected:
                raise ValueError(f"Unexpected image format: {path.name}")
            image.verify()
        with Image.open(path) as image:
            image.load()
    elif fmt == "pdf":
        with path.open("rb") as file:
            reader = PdfReader(file, strict=True)
            if not reader.pages:
                raise ValueError("Empty PDF")
            for page in reader.pages:
                page.extract_text()
                # Decode page content and image streams, not just the PDF header.
                for obj in page["/Resources"]["/XObject"].values():
                    with Image.open(BytesIO(obj.get_object().get_data())) as image:
                        image.verify()
    elif fmt == "docx":
        with ZipFile(path) as archive:
            if archive.testzip() is not None:
                raise ValueError("Corrupt DOCX archive")
        document = Document(path)
        if not document.paragraphs or not document.inline_shapes:
            raise ValueError("Empty synthetic DOCX")
    else:
        with path.open(encoding="utf-8") as file:
            while file.read(1024 * 1024):
                pass


def generate_attachment_file(
    directory: Path, fmt: AttachmentFormat, size_index: int, seed: int, variant: int = 0
) -> AttachmentFile:
    """Create one base file or identifier variant without overwriting existing files.

    The content seed is independent of the variant. Variants change a fixed-length
    report identifier (or image metadata) while retaining the same pixel stream.
    """
    identifier = attachment_id(fmt, size_index, variant)
    relative = relative_path(fmt, size_index, variant)
    target = target_sizes()[size_index]
    path = directory / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(path)
    # A stable per-format/per-size seed allows independent file regeneration.
    rng = attachment_rng(seed, AttachmentStream.PAYLOADS)
    seeds = rng.integers(0, 2**63, size=(len(FORMATS), 32), dtype=np.int64)
    content_seed = int(seeds[FORMATS.index(fmt), size_index])
    # Leave a little margin at the strict upper bound.
    aim = target if target < MAX_BYTES else int(target * 0.99)
    pages = max(1, math.ceil(target / 8_000_000))
    if fmt == "png":
        pixels = round(aim / 3)
    elif fmt == "jpeg":
        pixels = round(aim / 2.45)
    else:
        overhead = 38_000 if fmt == "docx" else 2_500
        pixels = max(1, round((aim - overhead) / 2.45))
    with TemporaryDirectory(dir=path.parent) as temp:
        candidate = Path(temp) / path.name
        for _ in range(MAX_ATTEMPTS):
            if fmt == "txt":
                _write_text(candidate, target, identifier)
            elif fmt in ("jpeg", "png"):
                _image(candidate, fmt, pixels, content_seed, identifier)
            elif fmt == "pdf":
                # Store JPEG streams directly, avoiding slow ASCII85 expansion.
                # The generator is sequential; restore ReportLab global settings.
                previous = rl_config.useA85
                try:
                    rl_config.useA85 = 0
                    _write_document(
                        candidate, fmt, pixels, pages, content_seed, identifier
                    )
                finally:
                    rl_config.useA85 = previous
            else:
                _write_document(candidate, fmt, pixels, pages, content_seed, identifier)
            actual = candidate.stat().st_size
            if size_is_valid(actual, target):
                validate_file(candidate, fmt, target)
                entry = AttachmentFile(
                    format=fmt,
                    size_index=size_index,
                    variant=variant,
                    payload_id=identifier,
                    path=relative,
                    mime_type=MIME_TYPES[fmt],
                    target_size_bytes=target,
                    actual_size_bytes=actual,
                    sha256=sha256_file(candidate),
                )
                candidate.replace(path)
                return entry
            # Content size is approximately proportional to pixel count. For
            # small documents account for fixed archive overhead explicitly.
            fixed = 36_000 if fmt == "docx" else 0
            pixels = max(1, round(pixels * (aim - fixed) / max(1, actual - fixed)))
        raise ValueError(
            f"Unable to generate {identifier} within size tolerance "
            f"after {MAX_ATTEMPTS} attempts"
        )


def generate_attachment_files(config: GeneratorConfig) -> AttachmentCatalogue:
    """Generate or verify/reuse the complete base pool; never overwrite it."""
    root = config.output_directory
    root.mkdir(parents=True, exist_ok=True)
    directory = root / "attachments"
    limit = min(
        config.limits.total_dataset_gb,
        config.limits.attachment_storage_gb or config.limits.total_dataset_gb,
    )
    if directory.exists():
        catalogue = load_catalogue(directory)
        if catalogue.attachment_seed != config.attachment_seed:
            raise ValueError("Existing attachment pool has a different seed")
        existing_bytes = sum(entry.actual_size_bytes for entry in catalogue.files)
        if existing_bytes > limit * 1_000_000_000:
            raise ValueError(
                "Existing attachment pool exceeds configured storage limit"
            )
        catalogue.verify(directory)
        return catalogue
    upper = len(FORMATS) * sum(
        min(MAX_BYTES, math.ceil(size * 1.02)) for size in target_sizes()
    )
    if upper > limit * 1_000_000_000:
        raise ValueError("Base attachment pool exceeds configured storage limit")
    # Reserve additional scratch space for encoding and document normalization.
    if shutil.disk_usage(root).free < upper + 500_000_000:
        raise ValueError(
            "Insufficient disk space for attachment pool and temporary files"
        )
    with TemporaryDirectory(dir=root, prefix=".attachments-") as temp:
        staging = Path(temp) / "attachments"
        staging.mkdir()
        entries = []
        for fmt in FORMATS:
            for index in range(len(target_sizes())):
                entry = generate_attachment_file(
                    staging, fmt, index, config.attachment_seed
                )
                entries.append(entry)
                LOGGER.info(
                    "Attachment files: %s/160 (%s)", len(entries), entry.payload_id
                )
        catalogue = AttachmentCatalogue(
            attachment_seed=config.attachment_seed, files=tuple(entries)
        )
        catalogue.save(staging)
        staging.rename(directory)
    return catalogue
