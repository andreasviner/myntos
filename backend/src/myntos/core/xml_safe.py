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
from collections.abc import Mapping
from typing import Any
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


def append_subelement(parent: ET.Element, tag: str, text: str | None = None) -> ET.Element:
    """Append a child element with optional XML 1.0-sanitized text content."""
    elem = ET.SubElement(parent, tag)
    if text is not None:
        elem.text = strip_illegal_xml_chars(text)
    return elem


def find_child(element: ET.Element, name: str) -> ET.Element | None:
    """Return the first direct child of ``element`` matching local tag ``name``."""
    for child in element:
        if local_name(child.tag) == name:
            return child
    return None


def find_children(element: ET.Element, name: str) -> list[ET.Element]:
    """Return all direct children of ``element`` matching local tag ``name``."""
    return [child for child in element if local_name(child.tag) == name]


def child_text(element: ET.Element | None, name: str) -> str | None:
    """Return stripped text of the first direct child matching ``name``, or ``None``."""
    if element is None:
        return None
    found = find_child(element, name)
    if found is None or found.text is None:
        return None
    return found.text.strip() or None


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


_STANDARD_XML_PREFIXES: dict[str, str] = {
    "http://www.w3.org/XML/1998/namespace": "xml",
    "http://www.w3.org/2001/XMLSchema-instance": "xsi",
}


def _tree_uses_default_namespace(root: ET.Element, target_uri: str) -> bool:
    """Return True if any element in ``root`` carries Clark tag ``{target_uri}...``."""
    prefix = f"{{{target_uri}}}"
    for elem in root.iter():
        tag = elem.tag
        name = tag.text if isinstance(tag, ET.QName) else tag
        if isinstance(name, str) and name.startswith(prefix):
            return True
    return False


def _prepare_xml_tree(
    root: ET.Element,
    *,
    default_namespace: str | None = None,
    namespaces: Mapping[str, str] | None = None,
    indent_space: str | None = None,
) -> ET.Element:
    """Clone ``root`` with explicit ``xmlns`` bindings so ``ET.tostring`` never reads globals.

    Python's ``ET.register_namespace`` mutates a process-global dictionary and
    ``ET.tostring(..., default_namespace=...)`` raises ``ValueError`` whenever
    an element carries unqualified attributes (such as ``id`` or ``orid``).
    Rewriting Clark-notation ``{uri}local`` names onto a fresh tree with local
    ``xmlns`` declarations on the root element is completely pure and
    thread-safe across concurrent exports and worker threads.
    """
    effective_default = default_namespace or (namespaces.get("") if namespaces else None)
    uri_to_prefix: dict[str, str] = dict(_STANDARD_XML_PREFIXES)
    if effective_default:
        uri_to_prefix[effective_default] = ""
    if namespaces:
        for prefix, uri in namespaces.items():
            if prefix == "" and default_namespace and uri != default_namespace:
                continue
            uri_to_prefix[uri] = prefix

    root_declares_default = bool(
        effective_default
        and uri_to_prefix.get(effective_default) == ""
        and _tree_uses_default_namespace(root, effective_default)
    )
    used_default = False
    used_prefixes: dict[str, str] = {}
    auto_index = 0

    def _prefix_for(uri: str, *, is_attr: bool) -> str:
        nonlocal used_default, auto_index
        pref = uri_to_prefix.get(uri)
        if pref == "" and not is_attr:
            used_default = True
            return ""
        if pref:
            if pref != "xml":
                used_prefixes[pref] = uri
            return pref
        for existing_prefix, existing_uri in used_prefixes.items():
            if existing_uri == uri:
                return existing_prefix
        taken_prefixes = set(uri_to_prefix.values())
        while True:
            candidate = f"ns{auto_index}"
            auto_index += 1
            if candidate not in used_prefixes and candidate not in taken_prefixes:
                used_prefixes[candidate] = uri
                return candidate

    def _rewrite_qname(raw: str | ET.QName, *, is_attr: bool) -> str:
        name = raw.text if isinstance(raw, ET.QName) else raw
        if not name.startswith("{"):
            return name
        uri, local = name[1:].rsplit("}", 1)
        pref = _prefix_for(uri, is_attr=is_attr)
        return f"{pref}:{local}" if pref else local

    def _clone(element: ET.Element, *, default_ns_active: bool) -> ET.Element:
        child_default_active = default_ns_active
        extra_xmlns: dict[str, str] = {}
        if isinstance(element.tag, (str, ET.QName)):
            raw_tag = element.tag.text if isinstance(element.tag, ET.QName) else element.tag
            if raw_tag.startswith("{"):
                uri, local = raw_tag[1:].rsplit("}", 1)
                pref = _prefix_for(uri, is_attr=False)
                tag: Any = f"{pref}:{local}" if pref else local
                if pref == "":
                    if not default_ns_active and effective_default:
                        extra_xmlns = {"xmlns": effective_default}
                    child_default_active = True
            else:
                tag = raw_tag
                if default_ns_active:
                    if "xmlns" not in element.attrib:
                        extra_xmlns = {"xmlns": ""}
                    child_default_active = False
        else:
            tag = element.tag
        # Rewrite QName attribute values and text using ``child_default_active``:
        # when the default namespace is not active on this element, give the QName
        # an explicit prefix instead of injecting a root ``xmlns`` that would move
        # an unqualified root element into ``effective_default``.
        attrib = {
            **extra_xmlns,
            **{
                _rewrite_qname(k, is_attr=True): (
                    _rewrite_qname(v, is_attr=not child_default_active)
                    if isinstance(v, ET.QName)
                    else v
                )
                for k, v in element.attrib.items()
            },
        }
        copied = ET.Element(tag, attrib)
        copied.text = (
            _rewrite_qname(element.text, is_attr=not child_default_active)
            if isinstance(element.text, ET.QName)
            else element.text
        )
        copied.tail = element.tail
        for child in element:
            copied.append(_clone(child, default_ns_active=child_default_active))
        return copied

    cloned = _clone(root, default_ns_active=root_declares_default)
    ns_attrs: dict[str, str] = {}
    if used_default and effective_default:
        ns_attrs["xmlns"] = effective_default
    for prefix, uri in used_prefixes.items():
        ns_attrs[f"xmlns:{prefix}"] = uri
    if ns_attrs:
        # If root itself is unqualified while a descendant uses ``effective_default``,
        # the descendant already declares ``xmlns`` locally and root needs no ``xmlns``.
        if "xmlns" in cloned.attrib and cloned.attrib["xmlns"] == "" and "xmlns" in ns_attrs:
            ns_attrs.pop("xmlns", None)
            cloned.attrib.pop("xmlns", None)
        cloned.attrib = {**ns_attrs, **cloned.attrib}
    if indent_space is not None:
        ET.indent(cloned, space=indent_space)
    return cloned


def serialize_xml_bytes(
    root: ET.Element,
    *,
    default_namespace: str | None = None,
    namespaces: Mapping[str, str] | None = None,
    xml_declaration: bool = True,
    indent_space: str | None = None,
) -> bytes:
    """Serialize ``root`` to UTF-8 XML bytes without touching ``ET.register_namespace``."""
    cloned = _prepare_xml_tree(
        root,
        default_namespace=default_namespace,
        namespaces=namespaces,
        indent_space=indent_space,
    )
    return bytes(ET.tostring(cloned, encoding="utf-8", xml_declaration=xml_declaration))


def serialize_xml_str(
    root: ET.Element,
    *,
    default_namespace: str | None = None,
    namespaces: Mapping[str, str] | None = None,
    xml_declaration: bool = True,
    indent_space: str | None = None,
) -> str:
    """Serialize ``root`` to a Unicode XML string without touching ``ET.register_namespace``."""
    cloned = _prepare_xml_tree(
        root,
        default_namespace=default_namespace,
        namespaces=namespaces,
        indent_space=indent_space,
    )
    return ET.tostring(cloned, encoding="unicode", xml_declaration=xml_declaration)
