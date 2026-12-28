"""XXE-hardened Expat XML parsing shared across untrusted-input readers.

Every external XML document Myntos reads (CAMT.053 bank statements, incoming
EHF/UBL invoices, Peppol SMP lookups, SAF-T exports, and Excel workbooks) goes
through Expat driven directly rather than ``ElementTree.fromstring``. The C
accelerator behind ``fromstring`` does not expose Expat's DTD/entity hooks, and
those hooks are the whole defence: the DOCTYPE handler fires before any
declaration inside it is parsed, so an entity is never even defined, and
parameter entity parsing is disabled unconditionally.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from xml.parsers import expat

# XML 1.0 forbids C0 control characters (except TAB, LF, CR), DEL, lone
# surrogates, and U+FFFE/U+FFFF; ElementTree serializes them verbatim, which
# breaks strict XML parsers (lxml, xmllint, Skatteetaten's validator, Peppol).
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")


def strip_illegal_xml_chars(text: str) -> str:
    """Strip characters forbidden by XML 1.0 so serialized XML is always well-formed."""
    return _XML_ILLEGAL_RE.sub("", text)


class DeclarationRefusedError(Exception):
    """Raised by Expat handlers when XML contains a DTD or entity declaration."""


class XmlDepthExceededError(DeclarationRefusedError):
    """Raised when XML element nesting exceeds ``max_depth``."""


DEFAULT_MAX_XML_DEPTH = 128


def _refuse(*_: object) -> None:
    raise DeclarationRefusedError


def _refuse_external(*_: object) -> int:
    # Typed to Expat's signature for ExternalEntityRefHandler, which returns an
    # int status. It should never be reached because StartDoctypeDeclHandler
    # already refused the DOCTYPE; this is belt-and-braces.
    raise DeclarationRefusedError


def local_name(tag: str) -> str:
    """Strip an ``{namespace}`` prefix from an ElementTree/Expat tag."""
    return tag.rsplit("}", 1)[-1]


def make_safe_parser() -> expat.XMLParserType:
    """Create a namespace-aware Expat parser that refuses every DTD and entity."""
    parser = expat.ParserCreate(namespace_separator="}")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = _refuse
    parser.EntityDeclHandler = _refuse
    parser.UnparsedEntityDeclHandler = _refuse
    parser.NotationDeclHandler = _refuse
    parser.ExternalEntityRefHandler = _refuse_external
    return parser


def parse_xml_bytes(content: bytes, *, max_depth: int | None = DEFAULT_MAX_XML_DEPTH) -> ET.Element:
    """Parse ``content`` into an ElementTree root, refusing any DTD, entity, or deep nesting.

    Raises :class:`DeclarationRefusedError` (or :class:`XmlDepthExceededError`
    when ``max_depth`` is exceeded) on unsafe XML and
    :class:`xml.parsers.expat.ExpatError` on malformed XML.
    """
    builder = ET.TreeBuilder()
    parser = make_safe_parser()
    depth = 0

    def _start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal depth
        depth += 1
        if max_depth is not None and depth > max_depth:
            raise XmlDepthExceededError(f"XML nesting depth exceeds {max_depth}")
        builder.start(tag, attrs)

    def _end(tag: str) -> None:
        nonlocal depth
        depth -= 1
        builder.end(tag)

    parser.StartElementHandler = _start
    parser.EndElementHandler = _end
    parser.CharacterDataHandler = builder.data
    parser.Parse(content, True)
    return builder.close()


def parse_xml_clark(content: bytes, *, max_depth: int | None = DEFAULT_MAX_XML_DEPTH) -> ET.Element:
    """Parse ``content`` into an ElementTree root with Clark-notation ``{ns}tag`` names.

    Drop-in XXE-hardened replacement for ``xml.etree.ElementTree.fromstring``
    when callers match ElementTree's ``{namespace}local`` tag/attribute format
    or re-serialize the parsed tree with ``ET.tostring``. Raises
    :class:`DeclarationRefusedError` (or :class:`XmlDepthExceededError` when
    ``max_depth`` is exceeded) on unsafe XML and
    :class:`xml.parsers.expat.ExpatError` on malformed XML.
    """
    builder = ET.TreeBuilder()
    parser = make_safe_parser()
    depth = 0

    def _start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal depth
        depth += 1
        if max_depth is not None and depth > max_depth:
            raise XmlDepthExceededError(f"XML nesting depth exceeds {max_depth}")
        clark_tag = f"{{{tag}" if "}" in tag else tag
        clark_attrs = {(f"{{{k}" if "}" in k else k): v for k, v in attrs.items()}
        builder.start(clark_tag, clark_attrs)

    def _end(tag: str) -> None:
        nonlocal depth
        depth -= 1
        builder.end(f"{{{tag}" if "}" in tag else tag)

    parser.StartElementHandler = _start
    parser.EndElementHandler = _end
    parser.CharacterDataHandler = builder.data
    parser.Parse(content, True)
    return builder.close()
