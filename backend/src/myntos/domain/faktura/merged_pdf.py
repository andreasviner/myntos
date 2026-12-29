"""On-demand merging of a sales invoice PDF with its visual supplementary attachments.

Builds a single downloadable PDF in memory without mutating the immutable
archived invoice PDF in the bilag archive (bokføringsloven § 13). PDF
attachments are validated via ``pypdf``; JPEG/PNG/WebP images are EXIF-oriented,
flattened onto white RGB (stripping metadata), and fitted within A4 margins via
Pillow inside a bounded child process (SEC-28). Non-visual, encrypted, corrupt,
or over-limit files are skipped cleanly. Zero heavy imports at module scope.
"""

from __future__ import annotations

import asyncio
import io
import logging
import struct
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from myntos.domain._concurrency import make_loop_semaphore

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from myntos.domain.faktura.models import SalesDocument
    from myntos.domain.ledger.models import Company
    from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

PDF_CONTENT_TYPE: Final = "application/pdf"
IMAGE_ATTACHMENT_TYPES: Final = frozenset({"image/jpeg", "image/png", "image/webp"})
MERGEABLE_ATTACHMENT_TYPES: Final = frozenset({PDF_CONTENT_TYPE, *IMAGE_ATTACHMENT_TYPES})
_ALLOWED_IMAGE_FORMATS: Final = frozenset({"JPEG", "PNG", "WEBP"})
A4_WIDTH_PT: Final = 595.28
A4_HEIGHT_PT: Final = 841.89
IMAGE_PAGE_MARGIN_PT: Final = 36.0
MAX_TOTAL_MERGED_PAGES: Final = 200
MAX_IMAGE_PIXELS: Final = 50_000_000
MAX_IMAGE_EDGE_PX: Final = 20_000
MAX_ATTACHMENT_BYTES: Final = 10 * 1024 * 1024
_MAX_A4_IMAGE_BOX: Final = (2180, 3208)  # 300 DPI for A4 printable box (523.28 x 769.89 pt)
_CHILD_ADDRESS_SPACE: Final = 2 * 1024 * 1024 * 1024
_CHILD_TIMEOUT_SECONDS: Final = 20.0
_CHILD_CONCURRENCY: Final = 2
_MAX_IMAGE_PDF_BYTES: Final = 8 * 1024 * 1024
_MAX_STAGED_PDF_BYTES: Final = 16 * 1024 * 1024
_MAX_TOTAL_STAGED_BYTES: Final = 40 * 1024 * 1024
_MAX_MERGED_PDF_BYTES: Final = 48 * 1024 * 1024
_FORBIDDEN_PDF_ANNOT_SUBTYPES: Final = frozenset(
    {"/Widget", "/Screen", "/RichMedia", "/FileAttachment", "/Movie", "/Sound", "/3D"}
)
_SAFE_PDF_URI_SCHEMES: Final = ("http://", "https://", "mailto:")
_CHILD_SEMAPHORES, _child_semaphore = make_loop_semaphore(_CHILD_CONCURRENCY)


@dataclass(frozen=True)
class MergedInvoicePdf:
    """Result of combining an invoice PDF with its visual supplementary attachments."""

    pdf_bytes: bytes
    included_count: int
    skipped_filenames: tuple[str, ...]


def _normalize_media_type(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def _pdf_num(value: float) -> bytes:
    return (f"{value:.2f}".rstrip("0").rstrip(".") or "0").encode("ascii")


def _dims_valid(w: int, h: int, max_pixels: int) -> bool:
    return 0 < w <= MAX_IMAGE_EDGE_PX and 0 < h <= MAX_IMAGE_EDGE_PX and w * h <= max_pixels


def _jpeg_to_a4_pdf(jpeg_bytes: bytes, *, width_px: int, height_px: int) -> bytes:
    """Wrap a baseline RGB JPEG in a single A4 PDF page with clean margins."""
    max_w, max_h = (
        A4_WIDTH_PT - 2.0 * IMAGE_PAGE_MARGIN_PT,
        A4_HEIGHT_PT - 2.0 * IMAGE_PAGE_MARGIN_PT,
    )
    scale = min(max_w / width_px, max_h / height_px, 1.0)
    dw, dh = width_px * scale, height_px * scale
    ox, oy = (A4_WIDTH_PT - dw) / 2.0, (A4_HEIGHT_PT - dh) / 2.0
    stream = b"q %s 0 0 %s %s %s cm /Im1 Do Q" % (
        _pdf_num(dw),
        _pdf_num(dh),
        _pdf_num(ox),
        _pdf_num(oy),
    )
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] "
        b"/Resources << /XObject << /Im1 5 0 R >> >> /Contents 4 0 R >>"
        % (_pdf_num(A4_WIDTH_PT), _pdf_num(A4_HEIGHT_PT)),
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
        b"/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n%s\nendstream"
        % (width_px, height_px, len(jpeg_bytes), jpeg_bytes),
    )
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref = len(out)
    rows = "".join(f"{off:010d} 00000 n \n" for off in offsets)
    out.extend(
        f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{rows}"
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def image_bytes_to_a4_pdf(content: bytes, *, max_pixels: int = MAX_IMAGE_PIXELS) -> bytes:
    """Decode JPEG/PNG/WebP bytes safely and render them onto one A4 PDF page."""
    if not content or len(content) > MAX_ATTACHMENT_BYTES:
        raise ValueError("image payload empty or exceeds byte limit")
    from PIL import Image, ImageOps

    previous_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with Image.open(io.BytesIO(content)) as source:
            if source.format not in _ALLOWED_IMAGE_FORMATS:
                raise ValueError(f"unsupported image format: {source.format!r}")
            if not _dims_valid(*source.size, max_pixels):
                raise ValueError("image dimensions exceed safety bounds")
            upright = ImageOps.exif_transpose(source)
            if not _dims_valid(upright.width, upright.height, max_pixels):
                raise ValueError("transposed image dimensions exceed safety bounds")
            upright.thumbnail(_MAX_A4_IMAGE_BOX, Image.Resampling.LANCZOS)
            with_alpha = upright.convert("RGBA")
            # Fresh white RGB canvas strips EXIF/GPS/XMP/ICC and flattens RGBA/P/LA cleanly.
            clean = Image.new("RGB", with_alpha.size, (255, 255, 255))
            clean.paste(with_alpha, mask=with_alpha.getchannel("A"))
            out_w, out_h = clean.size
        jpeg_buf = io.BytesIO()
        clean.save(jpeg_buf, format="JPEG", quality=88, progressive=False, optimize=True)
        return _jpeg_to_a4_pdf(jpeg_buf.getvalue(), width_px=out_w, height_px=out_h)
    finally:
        Image.MAX_IMAGE_PIXELS = previous_limit


def _sanitize_staged_page(page: object) -> None:
    """Strip active scripts, auto-run actions, and unsafe annotations from an untrusted PDF page.

    Untrusted PDF attachments (for example subcontractor timesheets) are merged
    into Myntos-issued invoice PDFs and opened in local/browser PDF viewers
    where PDF JavaScript or Launch actions execute outside web CSP. Removing
    page-level ``/AA``, active annotation subtypes (``/Widget``, ``/RichMedia``,
    ``/FileAttachment``, ``/Screen``, ``/Movie``, ``/Sound``, ``/3D``),
    annotation ``/AA``, chained ``/Next`` actions, and any non-safe ``/A``
    action (keeping only ``/GoTo`` and ``http(s)://`` / ``mailto:`` ``/URI``)
    eliminates executable payloads while preserving static content and markups.
    """
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject

    if not isinstance(page, DictionaryObject):
        return
    page.pop(NameObject("/AA"), None)
    raw_annots = page.get(NameObject("/Annots"))
    if raw_annots is None:
        return
    annots_obj = raw_annots.get_object()
    if not isinstance(annots_obj, list):
        page.pop(NameObject("/Annots"), None)
        return

    kept: list[object] = []
    for item in annots_obj:
        annot = item.get_object()
        if not isinstance(annot, DictionaryObject):
            continue
        subtype = str(annot.get(NameObject("/Subtype"), ""))
        if subtype in _FORBIDDEN_PDF_ANNOT_SUBTYPES:
            continue
        annot.pop(NameObject("/AA"), None)
        raw_action = annot.get(NameObject("/A"))
        stripped_action = False
        if raw_action is not None:
            action = raw_action.get_object()
            safe_action = False
            if isinstance(action, DictionaryObject):
                action.pop(NameObject("/Next"), None)
                action_type = str(action.get(NameObject("/S"), ""))
                if action_type == "/GoTo":
                    safe_action = True
                elif action_type == "/URI":
                    uri_obj = action.get(NameObject("/URI"))
                    uri_val = str(uri_obj.get_object() if uri_obj is not None else "")
                    safe_action = uri_val.strip().lower().startswith(_SAFE_PDF_URI_SCHEMES)
            if not safe_action:
                annot.pop(NameObject("/A"), None)
                stripped_action = True
        if subtype == "/Link" and stripped_action and NameObject("/Dest") not in annot:
            continue
        kept.append(item)

    if kept:
        page[NameObject("/Annots")] = ArrayObject(kept)
    else:
        page.pop(NameObject("/Annots"), None)


def _validate_and_stage_pdf(content: bytes, *, remaining_pages: int) -> tuple[bytes, int] | None:
    """Validate and re-serialise a PDF attachment so corrupt objects never poison the merge."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PyPdfError

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    parse_errs = (PyPdfError, ValueError, TypeError, KeyError, AttributeError, OSError)
    struct_errs = (RecursionError, IndexError, OverflowError, NotImplementedError)
    try:
        reader = PdfReader(io.BytesIO(content), strict=False)
        if reader.is_encrypted:
            return None
        page_count = len(reader.pages)
        if page_count <= 0 or page_count > remaining_pages:
            return None
        staging = PdfWriter()
        for page in reader.pages:
            added = staging.add_page(page)
            _sanitize_staged_page(added)
        staged_buf = io.BytesIO()
        staging.write(staged_buf)
        return staged_buf.getvalue(), page_count
    except (*parse_errs, *struct_errs):
        return None


async def _run_media_child(
    *extra_args: str,
    stdin_bytes: bytes,
    max_stdout_bytes: int,
    label: str,
) -> bytes | None:
    """Execute a bounded media-worker child process with RLIMIT_AS and output caps (SEC-28)."""
    from myntos.core.media_subprocess import (
        SubprocessOutputLimitError,
        communicate_bounded,
        safe_media_subprocess_env,
    )

    cmd = (sys.executable, "-I", "-m", "myntos.domain.faktura.merged_pdf", *extra_args)
    pipe = asyncio.subprocess.PIPE
    async with _child_semaphore():
        process = await asyncio.create_subprocess_exec(
            *cmd, stdin=pipe, stdout=pipe, stderr=pipe, env=safe_media_subprocess_env()
        )
        try:
            stdout, stderr = await communicate_bounded(
                process,
                stdin_bytes,
                timeout_seconds=_CHILD_TIMEOUT_SECONDS,
                max_stdout_bytes=max_stdout_bytes,
            )
        except (TimeoutError, SubprocessOutputLimitError):
            logger.warning("Invoice attachment %s child timed out or exceeded cap", label)
            return None
    if process.returncode != 0 or not stdout:
        err = stderr.decode(errors="replace").strip()[:80]
        logger.warning(
            "Skipping unreadable invoice attachment during %s (exit %s, %s)",
            label,
            process.returncode,
            err,
        )
        return None
    return stdout


async def _convert_image_isolated(content: bytes) -> bytes | None:
    """Convert an untrusted image attachment to a 1-page A4 PDF in a bounded child (SEC-28)."""
    stdout = await _run_media_child(
        stdin_bytes=content,
        max_stdout_bytes=_MAX_IMAGE_PDF_BYTES,
        label="image-to-pdf",
    )
    if stdout is None or not stdout.startswith(b"%PDF-"):
        return None
    return stdout


async def _stage_pdf_isolated(content: bytes, *, remaining_pages: int) -> tuple[bytes, int] | None:
    """Validate and re-serialise an untrusted PDF attachment in a bounded child (SEC-28)."""
    if remaining_pages <= 0 or not content or len(content) > MAX_ATTACHMENT_BYTES:
        return None
    stdout = await _run_media_child(
        "--stage-pdf",
        str(remaining_pages),
        stdin_bytes=content,
        max_stdout_bytes=_MAX_STAGED_PDF_BYTES + 4,
        label="pdf-stage",
    )
    if stdout is None or len(stdout) <= 4:
        return None
    (page_count,) = struct.unpack(">I", stdout[:4])
    staged_pdf = stdout[4:]
    if page_count <= 0 or page_count > remaining_pages or not staged_pdf.startswith(b"%PDF-"):
        return None
    return staged_pdf, page_count


def _pack_pdf_frames(pdf_parts: Sequence[bytes]) -> bytes:
    out = bytearray(struct.pack(">I", len(pdf_parts)))
    for part in pdf_parts:
        out.extend(struct.pack(">I", len(part)))
        out.extend(part)
    return bytes(out)


def _concat_pdf_frames(payload: bytes) -> bytes:
    """Append length-framed validated PDFs inside the isolated child worker."""
    from pypdf import PdfReader, PdfWriter

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    if len(payload) < 4:
        raise ValueError("empty concat payload")
    (count,) = struct.unpack(">I", payload[:4])
    offset = 4
    writer = PdfWriter()
    for _ in range(count):
        if offset + 4 > len(payload):
            raise ValueError("truncated pdf frame length")
        (size,) = struct.unpack(">I", payload[offset : offset + 4])
        offset += 4
        if size <= 0 or offset + size > len(payload):
            raise ValueError("truncated pdf frame body")
        part_reader = PdfReader(io.BytesIO(payload[offset : offset + size]), strict=False)
        for page in part_reader.pages:
            writer.add_page(page)
        offset += size
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


async def _concat_pdfs_isolated(pdf_parts: Sequence[bytes]) -> bytes | None:
    """Combine trusted invoice PDF with child-staged PDFs in a bounded child (SEC-28)."""
    stdout = await _run_media_child(
        "--concat-pdfs",
        stdin_bytes=_pack_pdf_frames(pdf_parts),
        max_stdout_bytes=_MAX_MERGED_PDF_BYTES,
        label="pdf-concat",
    )
    if stdout is None or not stdout.startswith(b"%PDF-"):
        return None
    return stdout


def _count_trusted_pdf_pages(invoice_pdf: bytes) -> int:
    """Count pages on Myntos's own freshly rendered invoice PDF."""
    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    return len(PdfReader(io.BytesIO(invoice_pdf), strict=False).pages)


def merged_filename_for(document: SalesDocument) -> str:
    """Return a clean filename for the combined invoice + attachments PDF download."""
    if (getattr(document, "language", None) or "").strip().lower() == "en":
        kind = "credit-note" if document.is_credit_note else "invoice"
        return f"{kind}-{document.document_number or 'draft'}-with-attachments.pdf"
    kind = "kreditnota" if document.is_credit_note else "faktura"
    return f"{kind}-{document.document_number or 'utkast'}-med-vedlegg.pdf"


async def build_merged_invoice_pdf(
    db: AsyncSession, storage: DocumentStorage, *, company: Company, document: SalesDocument
) -> MergedInvoicePdf:
    """Build an on-demand merged PDF of ``document`` followed by its visual attachments.

    Every untrusted attachment (both images and PDFs) is decoded/staged and
    finally concatenated inside resource-bounded child processes (SEC-28),
    reading one blob from storage at a time so neither Pillow nor ``pypdf``
    parses untrusted bytes in the main API process.
    """
    from myntos.core.clock import as_utc
    from myntos.db.session import release_db_before_io
    from myntos.domain.faktura import logo as logo_service
    from myntos.domain.faktura import pdf as faktura_pdf
    from myntos.domain.faktura import portal as portal_service
    from myntos.storage.base import ObjectNotFoundError

    extras = await portal_service.list_extra_attachments(
        db, company=company, document_pk=document.id
    )
    ordered = sorted(extras, key=lambda item: (as_utc(item.created_at), item.id))
    await release_db_before_io(db)
    logo = await logo_service.load_logo(storage, company=company)
    invoice_pdf = faktura_pdf.render(
        document,
        logo=logo,
        attachment_names=[item.filename for item in ordered],
        is_test=bool(getattr(company, "is_test", False)),
    )
    if not ordered:
        return MergedInvoicePdf(invoice_pdf, 0, ())

    total_pages = _count_trusted_pdf_pages(invoice_pdf)
    staged_pdfs: list[bytes] = []
    staged_bytes = len(invoice_pdf)
    skipped: list[str] = []

    for item in ordered:
        media_type = _normalize_media_type(item.content_type)
        remaining = MAX_TOTAL_MERGED_PAGES - total_pages
        if (
            media_type not in MERGEABLE_ATTACHMENT_TYPES
            or item.size_bytes <= 0
            or item.size_bytes > MAX_ATTACHMENT_BYTES
            or remaining <= 0
        ):
            skipped.append(item.filename)
            continue
        try:
            raw = await storage.load(item.storage_key)
        except ObjectNotFoundError:
            logger.warning("Skipping missing invoice attachment blob %s during PDF merge", item.id)
            skipped.append(item.filename)
            continue
        if not raw or len(raw) > MAX_ATTACHMENT_BYTES:
            skipped.append(item.filename)
            continue

        if media_type in IMAGE_ATTACHMENT_TYPES:
            converted = await _convert_image_isolated(raw)
            del raw
            if converted is None or staged_bytes + len(converted) > _MAX_TOTAL_STAGED_BYTES:
                skipped.append(item.filename)
                continue
            staged_pdfs.append(converted)
            staged_bytes += len(converted)
            total_pages += 1
        else:
            staged = await _stage_pdf_isolated(raw, remaining_pages=remaining)
            del raw
            if staged is None or staged_bytes + len(staged[0]) > _MAX_TOTAL_STAGED_BYTES:
                skipped.append(item.filename)
                continue
            staged_pdfs.append(staged[0])
            staged_bytes += len(staged[0])
            total_pages += staged[1]

    if not staged_pdfs:
        return MergedInvoicePdf(invoice_pdf, 0, tuple(skipped))

    merged_bytes = await _concat_pdfs_isolated([invoice_pdf, *staged_pdfs])
    if merged_bytes is None:
        return MergedInvoicePdf(invoice_pdf, 0, tuple(item.filename for item in ordered))
    return MergedInvoicePdf(merged_bytes, len(staged_pdfs), tuple(skipped))


def _main() -> int:
    """Child-process entrypoint for isolated image conversion, PDF staging, and concat."""
    from myntos.core.media_subprocess import apply_media_worker_limits

    apply_media_worker_limits(_CHILD_ADDRESS_SPACE, cpu_seconds=int(_CHILD_TIMEOUT_SECONDS))
    try:
        args = sys.argv[1:]
        max_stdin = (
            _MAX_TOTAL_STAGED_BYTES + 4096
            if (args and args[0] == "--concat-pdfs")
            else MAX_ATTACHMENT_BYTES
        )
        raw = sys.stdin.buffer.read(max_stdin + 1)
        if not raw or len(raw) > max_stdin:
            return 1
        if args and args[0] == "--stage-pdf":
            if len(args) != 2:
                raise ValueError("missing remaining_pages argument")
            remaining_pages = int(args[1])
            if remaining_pages <= 0:
                return 1
            staged = _validate_and_stage_pdf(raw, remaining_pages=remaining_pages)
            if staged is None:
                return 1
            staged_bytes, page_count = staged
            sys.stdout.buffer.write(struct.pack(">I", page_count) + staged_bytes)
        elif args and args[0] == "--concat-pdfs":
            sys.stdout.buffer.write(_concat_pdf_frames(raw))
        else:
            sys.stdout.buffer.write(image_bytes_to_a4_pdf(raw))
    except Exception as error:
        print(type(error).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
