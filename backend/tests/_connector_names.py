"""Finds code that knows one connector by name, for the tests that keep it out.

A plugin with texts about connections can use it on its own package, with ``texts=True``.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from myntos.domain.koblinger.adapters import ADAPTERS_BY_SLUG, list_adapters
from myntos.domain.koblinger.canonical import ConnectorCategory

_REGISTRY = "myntos.domain.koblinger.adapters"
_GENERAL_ADAPTER_MODULES = {"base", "bank"}


def _singled_out(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """A slug to compare with, or an import of one connector's own code."""
    classes = {type(adapter).__name__ for adapter in list_adapters()}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value in ADAPTERS_BY_SLUG:
            yield node.lineno, repr(node.value)
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith(_REGISTRY):
            module = (node.module or "").removeprefix(_REGISTRY).strip(".")
            if module and module not in _GENERAL_ADAPTER_MODULES:
                yield node.lineno, node.module or ""
            for alias in node.names:
                if alias.name in classes:
                    yield node.lineno, alias.name


def _listed_in_text(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """A text with several connectors in it, or with a bank that can be connected."""
    named = {
        adapter.manifest.slug: re.compile(rf"(?i)(?<!\w){re.escape(adapter.manifest.slug)}(?!\w)")
        for adapter in list_adapters()
    }
    banks = {
        adapter.manifest.slug
        for adapter in list_adapters()
        if adapter.manifest.category is ConnectorCategory.BANK
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found = {slug for slug, pattern in named.items() if pattern.search(node.value)}
            if len(found) > 1 or found & banks:
                yield node.lineno, "text with " + ", ".join(sorted(found))


def connector_names_in(
    root: Path, *, allowed: tuple[str, ...] = (), texts: bool = False
) -> list[str]:
    """Every place below ``root`` that names a connector, as ``file:line what``.

    ``allowed`` are the paths, or starts of paths, that may. ``texts`` also looks for names
    written into texts and docstrings.
    """
    found: list[str] = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        if relative.startswith(allowed):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        hits = [*_singled_out(tree), *(_listed_in_text(tree) if texts else ())]
        found.extend(f"{relative}:{line} {what}" for line, what in sorted(hits))
    return found
