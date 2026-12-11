"""XXE-hardened Expat XML parsing shared across untrusted-input readers.

Every external XML document Myntos reads — bank statements (CAMT.053), incoming
EHF/UBL invoices, Peppol SMP lookups, SAF-T exports, and Excel workbooks — goes
through Expat driven directly rather than ``ElementTree.fromstring``. The C
accelerator behind ``fromstring`` does not expose Expat's DTD/entity hooks, and
those hooks are the whole defence: the DOCTYPE handler fires before any
declaration inside it is parsed, so an entity is never even defined, and
parameter entity parsing is disabled unconditionally.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from xml.parsers import expat


class DeclarationRefusedError(Exception):
    """Raised by Expat handlers when XML contains a DTD or entity declaration."""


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


def parse_xml_bytes(content: bytes) -> ET.Element:
    """Parse ``content`` into an ElementTree root, refusing any DTD or entity.

    Raises :class:`DeclarationRefusedError` on DTD/entity declarations and
    :class:`xml.parsers.expat.ExpatError` on malformed XML.
    """
    builder = ET.TreeBuilder()
    parser = make_safe_parser()
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.CharacterDataHandler = builder.data
    parser.Parse(content, True)
    return builder.close()
