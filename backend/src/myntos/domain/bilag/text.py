"""Getting the text out of an uploaded PDF.

Kept apart from bilag interpretation (in the optional ``myntos-ki`` plugin) because the two fail
in different ways and for different reasons. This module deals with a file
format (a PDF may be encrypted, damaged or built entirely out of scanned
images), while interpretation deals with what an invoice *says*. Splitting them
means the reading heuristics can be tested on plain strings, with no PDF in
sight.

Nothing here raises. A document we cannot read is not a rejected upload: the
user is allowed to attach it and fill the form in by hand, so the caller gets a
result that says "no text" and passes that on as an explanation.

Two bounds, because the bytes come from outside: at most
:data:`MAX_PAGES` pages are read and at most :data:`MAX_TEXT_CHARS` characters
are returned. An invoice states its total on the first page; a thousand-page
PDF is either a mistake or an attempt to spend our CPU.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import zlib
from dataclasses import dataclass
from io import SEEK_END, BytesIO
from typing import BinaryIO, Final

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from myntos.domain._concurrency import make_loop_semaphore

logger = logging.getLogger(__name__)

MAX_PAGES = 5
MAX_TEXT_CHARS = 200_000
_MAX_STDIN_PDF_BYTES: Final = 200 * 1024 * 1024
_CHILD_ADDRESS_SPACE: Final = 1024 * 1024 * 1024
_CHILD_TIMEOUT_SECONDS: Final = 15.0
_MAX_TEXT_STDOUT_BYTES: Final = 4 * 1024 * 1024
_CHILD_CONCURRENCY: Final = 2
_children, _limiter = make_loop_semaphore(_CHILD_CONCURRENCY)


@dataclass(frozen=True)
class ExtractedText:
    """The text of a document, and why there might not be any."""

    text: str
    page_count: int
    # What the file says about itself, from the PDF's own metadata. A webshop
    # receipt often prints its own name nowhere in the body and carries it here
    # instead: "Order details | eBay" is the only place in an eBay order
    # confirmation that the word "eBay" occurs as text at all. Worth as much as
    # a whole page of the body to whoever has to work out who sold this.
    title: str | None = None
    # Password-protected, and not with the empty password. Nothing to read.
    encrypted: bool = False
    # Malformed enough that pypdf gave up. Distinguished from "no text" because
    # it is worth a different sentence to the user.
    unreadable: bool = False

    @property
    def is_empty(self) -> bool:
        return not self.text.strip()


def extract_text_stream(stream: BinaryIO, *, max_pages: int = MAX_PAGES) -> ExtractedText:
    """Read the text layer directly from a seekable PDF binary stream."""
    page_limit = max(1, max_pages)
    try:
        reader = PdfReader(stream, strict=False)
        # An empty user password is common in invoices that are "protected" only
        # against editing; anything else is genuinely closed to us.
        if reader.is_encrypted and reader.decrypt("") == 0:
            return ExtractedText(text="", page_count=0, encrypted=True)
        pages = reader.pages[:page_limit]
        parts = [page.extract_text() or "" for page in pages]
        page_count = len(reader.pages)
        title = _title(reader)
    except (
        PyPdfError,
        ValueError,
        OSError,
        RecursionError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        OverflowError,
        ZeroDivisionError,
        zlib.error,
    ):
        # Damaged, truncated or hostile. Logged rather than raised: the upload
        # itself is still a valid PDF as far as the archive is concerned.
        logger.info("could not extract text from an uploaded PDF", exc_info=True)
        return ExtractedText(text="", page_count=0, unreadable=True)

    return ExtractedText(text="\n".join(parts)[:MAX_TEXT_CHARS], page_count=page_count, title=title)


def extract_text(content: bytes, *, max_pages: int = MAX_PAGES) -> ExtractedText:
    """Read the text layer of ``content``.

    A PDF produced by an accounting system carries its text as text and comes
    out of here in full. A photographed or scanned receipt carries pixels and
    comes out empty, which is the honest answer, not an error, since OCR is
    not something this system does.
    """
    return extract_text_stream(BytesIO(content), max_pages=max_pages)


# A PDF title is written by whoever produced the file, so it is treated like any
# other untrusted string: collapsed, bounded, and discarded when it is one of the
# placeholders a word processor leaves behind.
MAX_TITLE_CHARS = 200
_USELESS_TITLES = frozenset(
    {"untitled", "uten navn", "document", "dokument", "microsoft word", "pdf", "print"}
)


def _title(reader: PdfReader) -> str | None:
    """The document's own title, when it has one worth having."""
    try:
        raw = reader.metadata.title if reader.metadata is not None else None
    except (PyPdfError, ValueError, KeyError, AttributeError):
        return None
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split())[:MAX_TITLE_CHARS]
    if len(cleaned) < 3 or cleaned.casefold() in _USELESS_TITLES:
        return None
    return cleaned


async def extract_text_isolated(content: bytes, *, max_pages: int = MAX_PAGES) -> ExtractedText:
    """Extract PDF text in a memory- and time-bounded child interpreter.

    Untrusted PDFs (from uploads or inbound email) can trigger parser infinite
    loops or memory spikes in ``pypdf``; isolating the parse in a short-lived
    child process with ``RLIMIT_AS`` and a strict timeout prevents a single
    malformed file from freezing or OOM-killing the shared API process.
    """
    if not content or len(content) > _MAX_STDIN_PDF_BYTES:
        return ExtractedText(text="", page_count=0, unreadable=True)
    page_limit = max(1, max_pages)
    cmd = [sys.executable, "-I", "-m", "myntos.domain.bilag.text"]
    if page_limit != MAX_PAGES:
        cmd.append(str(page_limit))
    from myntos.core.media_subprocess import (
        SubprocessOutputLimitError,
        communicate_bounded,
        safe_media_subprocess_env,
    )

    async with _limiter():
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=safe_media_subprocess_env(),
        )
        try:
            stdout, stderr = await communicate_bounded(
                process,
                content,
                timeout_seconds=_CHILD_TIMEOUT_SECONDS,
                max_stdout_bytes=_MAX_TEXT_STDOUT_BYTES,
            )
        except TimeoutError:
            logger.warning("PDF text extraction timed out in isolated child process")
            return ExtractedText(text="", page_count=0, unreadable=True)
        except SubprocessOutputLimitError:
            logger.warning("PDF text extraction exceeded stdout ceiling in isolated child process")
            return ExtractedText(text="", page_count=0, unreadable=True)
    if process.returncode != 0 or not stdout:
        logger.info(
            "PDF text extraction failed in child (exit %s, %s)",
            process.returncode,
            stderr.decode(errors="replace").strip()[:80],
        )
        return ExtractedText(text="", page_count=0, unreadable=True)
    try:
        payload = json.loads(stdout.decode("utf-8"))
        return ExtractedText(
            text=str(payload.get("text", ""))[:MAX_TEXT_CHARS],
            page_count=int(payload.get("page_count", 0)),
            title=payload.get("title") if isinstance(payload.get("title"), str) else None,
            encrypted=bool(payload.get("encrypted", False)),
            unreadable=bool(payload.get("unreadable", False)),
        )
    except (ValueError, TypeError):
        return ExtractedText(text="", page_count=0, unreadable=True)


def _main() -> int:
    """Child-process entry point: read PDF bytes on stdin, write JSON to stdout."""
    from myntos.core.media_subprocess import apply_media_worker_limits

    max_pages = MAX_PAGES
    if len(sys.argv) >= 2:
        try:
            max_pages = max(1, int(sys.argv[1]))
        except ValueError:
            max_pages = MAX_PAGES
    apply_media_worker_limits(_CHILD_ADDRESS_SPACE, cpu_seconds=int(_CHILD_TIMEOUT_SECONDS))
    try:
        stdin_buf = sys.stdin.buffer
        if stdin_buf.seekable():
            stdin_buf.seek(0, SEEK_END)
            if stdin_buf.tell() > _MAX_STDIN_PDF_BYTES:
                result = ExtractedText(text="", page_count=0, unreadable=True)
            else:
                stdin_buf.seek(0)
                result = extract_text_stream(stdin_buf, max_pages=max_pages)
        else:
            raw = stdin_buf.read(_MAX_STDIN_PDF_BYTES + 1)
            if len(raw) > _MAX_STDIN_PDF_BYTES:
                result = ExtractedText(text="", page_count=0, unreadable=True)
            else:
                result = extract_text(raw, max_pages=max_pages)
    except Exception as error:
        print(type(error).__name__, file=sys.stderr)
        return 1
    out = json.dumps(
        {
            "text": result.text,
            "page_count": result.page_count,
            "title": result.title,
            "encrypted": result.encrypted,
            "unreadable": result.unreadable,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    sys.stdout.buffer.write(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
