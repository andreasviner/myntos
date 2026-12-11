"""Altinn 3 binary attachment validation, filename sanitization, and deduplication.

Altinn 3 apps enforce strict rules on binary attachments (``binaerVedlegg``,
``skattemelding-vedlegg``, ``Vedlegg``):

- Every uploaded file within an instance must carry a unique filename in its
  ``Content-Disposition`` header (collisions are rejected with HTTP 400).
- Control characters, path separators, and unsafe header characters must be
  stripped; non-ASCII Norwegian filenames are encoded with RFC 5987
  (``filename*=UTF-8''...``) alongside an ASCII fallback.
- Extensions and MIME types must be on the app's allow-list.
- Individual files are capped at 25 MB by default, and attachment counts are
  capped per app (57 for MVA, 50 for skattemelding, 20 for årsregnskap).

Checking all of these up front prevents partial uploads from stranding a live
Altinn instance halfway through a batch.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from urllib.parse import quote

DEFAULT_MAX_ATTACHMENTS = 57
DEFAULT_MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024

DEFAULT_ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".xml", ".csv", ".xlsx"}
)
DEFAULT_ALLOWED_MIME_TYPES: frozenset[str] = frozenset(
    {
        "application/pdf",
        "image/png",
        "image/jpeg",
        "application/xml",
        "text/xml",
        "text/csv",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }
)

_MIME_TO_EXTENSION: dict[str, str] = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "application/xml": ".xml",
    "text/xml": ".xml",
    "text/csv": ".csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}

_EXTENSION_TO_MIMES: dict[str, frozenset[str]] = {
    ".pdf": frozenset({"application/pdf"}),
    ".png": frozenset({"image/png"}),
    ".jpg": frozenset({"image/jpeg"}),
    ".jpeg": frozenset({"image/jpeg"}),
    ".xml": frozenset({"application/xml", "text/xml"}),
    ".csv": frozenset({"text/csv", "text/plain"}),
    ".xlsx": frozenset({"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}),
}

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9æøåÆØÅ._ -]+")
_MULTI_SPACE = re.compile(r"\s+")
_TOKEN_FILENAME = re.compile(r"^[A-Za-z0-9._-]+$")
_ASCII_SAFE = re.compile(r"[^A-Za-z0-9._ -]+")


class AltinnAttachmentError(ValueError):
    """One or more attachments violate Altinn 3 upload rules."""


@dataclass(frozen=True)
class AttachmentRules:
    """Per-app limits and allow-lists for Altinn 3 binary attachments."""

    max_count: int = DEFAULT_MAX_ATTACHMENTS
    max_bytes_per_file: int = DEFAULT_MAX_ATTACHMENT_BYTES
    allowed_extensions: frozenset[str] = DEFAULT_ALLOWED_EXTENSIONS
    allowed_mime_types: frozenset[str] = DEFAULT_ALLOWED_MIME_TYPES
    reserved_filenames: frozenset[str] = frozenset()


DEFAULT_ALTINN_RULES = AttachmentRules()

MVA_ATTACHMENT_RULES = AttachmentRules(
    max_count=57,
    max_bytes_per_file=25 * 1024 * 1024,
    allowed_extensions=DEFAULT_ALLOWED_EXTENSIONS,
    allowed_mime_types=DEFAULT_ALLOWED_MIME_TYPES,
    reserved_filenames=frozenset({"konvolutt.xml", "mva-melding.xml"}),
)

SKATTEMELDING_ATTACHMENT_RULES = AttachmentRules(
    max_count=50,
    max_bytes_per_file=25 * 1024 * 1024,
    allowed_extensions=frozenset({".pdf"}),
    allowed_mime_types=frozenset({"application/pdf"}),
    reserved_filenames=frozenset({"skattemelding.xml"}),
)

AARSREGNSKAP_ATTACHMENT_RULES = AttachmentRules(
    max_count=20,
    max_bytes_per_file=25 * 1024 * 1024,
    allowed_extensions=frozenset({".pdf", ".xml", ".png", ".jpg", ".jpeg"}),
    allowed_mime_types=frozenset(
        {"application/pdf", "application/xml", "text/xml", "image/png", "image/jpeg"}
    ),
    reserved_filenames=frozenset({"hovedskjema.xml", "selskapsregnskap.xml"}),
)


@dataclass(frozen=True)
class PreparedAttachment:
    """An attachment validated and assigned a unique, safe filename."""

    filename: str
    content: bytes
    content_type: str


def normalize_media_type(content_type: str) -> str:
    """Strip parameters (e.g. ``; charset=utf-8``) and lowercase a MIME type."""
    return content_type.split(";", maxsplit=1)[0].strip().lower()


def _split_extension(filename: str) -> tuple[str, str]:
    """Split ``name.ext`` into ``(stem, .ext)`` where ``.ext`` is lowercased."""
    dot = filename.rfind(".")
    if dot <= 0 or dot == len(filename) - 1:
        return filename, ""
    return filename[:dot], filename[dot:].lower()


def sanitize_filename(
    filename: str,
    *,
    content_type: str | None = None,
    max_length: int = 120,
) -> str:
    """Return a clean filename free of path separators and control characters.

    Preserves Norwegian letters (``æøåÆØÅ``) so users recognize uploaded bilag
    in Altinn's portal, while removing directory traversal segments, control
    bytes, quotes, and newlines. Appends a matching extension from
    ``content_type`` if the filename lacks one.
    """
    base = filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    base = _CONTROL_CHARS.sub("", base)
    base = _UNSAFE_CHARS.sub("_", base)
    base = _MULTI_SPACE.sub(" ", base).strip(" .")

    media = normalize_media_type(content_type) if content_type else ""
    inferred_ext = _MIME_TO_EXTENSION.get(media, "")

    if not base or base in {".", ".."}:
        return f"vedlegg{inferred_ext}"

    stem, ext = _split_extension(base)
    if not ext and inferred_ext:
        ext = inferred_ext
    stem = stem.strip(" .") or "vedlegg"

    max_stem = max(1, max_length - len(ext))
    if len(stem) > max_stem:
        stem = stem[:max_stem].rstrip(" .") or "vedlegg"
    return f"{stem}{ext}"


def deduplicate_filenames(
    names: Sequence[str],
    *,
    reserved: Collection[str] = (),
    max_length: int = 120,
) -> list[str]:
    """Deterministically deduplicate filenames (``a.pdf`` -> ``a_2.pdf``, ``a_3.pdf``).

    Comparison is case-insensitive because Altinn's Windows/Azure storage and
    portal treat filenames case-insensitively. Any name in ``reserved`` is also
    avoided so an attachment can never collide with an instance's main XML file.
    """
    taken: set[str] = {name.lower() for name in reserved}
    unique: list[str] = []
    for raw in names:
        candidate = raw
        if candidate.lower() in taken:
            stem, ext = _split_extension(raw)
            counter = 2
            while True:
                suffix = f"_{counter}"
                max_stem = max(1, max_length - len(ext) - len(suffix))
                trimmed = stem[:max_stem].rstrip(" .") or "vedlegg"
                candidate = f"{trimmed}{suffix}{ext}"
                if candidate.lower() not in taken:
                    break
                counter += 1
        taken.add(candidate.lower())
        unique.append(candidate)
    return unique


def _ascii_fallback(filename: str) -> str:
    """Create an ASCII-only fallback filename for the legacy ``filename=`` parameter."""
    replacements = str.maketrans({"æ": "ae", "ø": "o", "å": "aa", "Æ": "Ae", "Ø": "O", "Å": "Aa"})
    translated = filename.translate(replacements)
    decomposed = unicodedata.normalize("NFKD", translated)
    ascii_only = decomposed.encode("ascii", "ignore").decode("ascii")
    cleaned = _ASCII_SAFE.sub("_", ascii_only).strip(" .")
    return cleaned or "vedlegg"


def rfc5987_content_disposition(filename: str) -> str:
    """Build a safe RFC 6266 / RFC 5987 ``Content-Disposition`` header value.

    Bare token names (e.g. ``skattemelding.xml``, ``mva-melding.xml``) are
    emitted unquoted (``attachment; filename=skattemelding.xml``) because
    Skatteetaten's skattemelding guide specifies the bare form. Filenames with
    spaces or non-ASCII characters (such as Norwegian ``æøå``) emit a quoted
    ASCII fallback plus ``filename*=UTF-8''...`` per RFC 5987.
    """
    cleaned = _CONTROL_CHARS.sub("", filename).strip()
    if not cleaned:
        cleaned = "vedlegg"
    if _TOKEN_FILENAME.match(cleaned):
        return f"attachment; filename={cleaned}"
    if cleaned.isascii():
        escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
        return f'attachment; filename="{escaped}"'
    fallback = _ascii_fallback(cleaned).replace('"', "'")
    encoded = quote(cleaned, safe="")
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"


def validate_and_prepare_attachments(
    files: Sequence[tuple[str, bytes, str]],
    *,
    rules: AttachmentRules = DEFAULT_ALTINN_RULES,
    deduplicate: bool = True,
) -> list[PreparedAttachment]:
    """Validate count, size, extension, MIME type, and filename uniqueness for Altinn uploads.

    When ``deduplicate`` is ``True`` (the default), filename collisions are
    resolved deterministically (``kvittering.pdf``, ``kvittering_2.pdf``) and
    never collide with ``rules.reserved_filenames``. When ``False``, duplicate
    names raise :class:`AltinnAttachmentError`.
    """
    if len(files) > rules.max_count:
        raise AltinnAttachmentError(
            f"{len(files)} attachments, but Altinn accepts at most {rules.max_count}"
        )

    sanitized_names: list[str] = []
    media_types: list[str] = []
    for raw_name, content, raw_content_type in files:
        if not content:
            raise AltinnAttachmentError(f"attachment '{raw_name}' is empty")
        if len(content) > rules.max_bytes_per_file:
            raise AltinnAttachmentError(
                f"'{raw_name}' is {len(content)} bytes; Altinn's limit is "
                f"{rules.max_bytes_per_file}"
            )
        media = normalize_media_type(raw_content_type)
        if media not in rules.allowed_mime_types:
            raise AltinnAttachmentError(
                f"'{raw_name}' has unsupported MIME type '{media}' for Altinn upload"
            )
        clean_name = sanitize_filename(raw_name, content_type=media)
        _, ext = _split_extension(clean_name)
        if ext not in rules.allowed_extensions:
            raise AltinnAttachmentError(
                f"'{clean_name}' has unsupported extension '{ext or '(none)'}' for Altinn upload"
            )
        allowed_for_ext = _EXTENSION_TO_MIMES.get(ext)
        if allowed_for_ext is not None and media not in allowed_for_ext:
            raise AltinnAttachmentError(
                f"'{clean_name}' extension '{ext}' does not match MIME type '{media}'"
            )
        sanitized_names.append(clean_name)
        media_types.append(media)

    if deduplicate:
        final_names = deduplicate_filenames(sanitized_names, reserved=rules.reserved_filenames)
    else:
        seen: set[str] = {name.lower() for name in rules.reserved_filenames}
        duplicates: set[str] = set()
        for name in sanitized_names:
            key = name.lower()
            if key in seen:
                duplicates.add(name)
            seen.add(key)
        if duplicates:
            raise AltinnAttachmentError(
                "Altinn rejects duplicate attachment filenames: " + ", ".join(sorted(duplicates))
            )
        final_names = sanitized_names

    return [
        PreparedAttachment(filename=final_name, content=content, content_type=media)
        for final_name, (_, content, _), media in zip(final_names, files, media_types, strict=True)
    ]
