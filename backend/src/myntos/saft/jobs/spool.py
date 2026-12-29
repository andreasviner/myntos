"""Local disk spooling of working-store SAF-T blobs outside DB transactions.

Downloads remote working-store objects onto a request-scoped temporary
directory BEFORE any database transaction or ``Company FOR UPDATE`` lock is
opened so multi-100 MB R2 downloads never stall pooled DB connections or live
accounting writes. Still exposes the standard :class:`WorkingStore` ``open``
interface so streaming XML readers read one year at a time from local disk.
"""

from __future__ import annotations

import contextlib
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from myntos.storage.base import ObjectNotFoundError
from myntos.storage.working import WorkingStore

_SPOOL_CHUNK = 1024 * 1024


class LocalSpoolStore:
    """Minimal read-only ``WorkingStore`` adapter backed by locally spooled files."""

    def __init__(self, paths_by_key: dict[str, Path]) -> None:
        self._paths = paths_by_key

    @contextlib.contextmanager
    def open(self, key: str) -> Iterator[BinaryIO]:
        path = self._paths.get(key)
        if path is None or not path.exists():
            raise ObjectNotFoundError(key)
        with path.open("rb") as handle:
            yield handle


def spool_working_file(working: WorkingStore, key: str, dest: Path) -> Path:
    """Stream one remote working-store object to ``dest`` on local disk."""
    with working.open(key) as src, dest.open("wb") as dst:
        shutil.copyfileobj(src, dst, length=_SPOOL_CHUNK)
    return dest


def create_spool_dir() -> tempfile.TemporaryDirectory[str]:
    """Create a temporary directory for locally spooled SAF-T files."""
    return tempfile.TemporaryDirectory(prefix="myntos-saft-spool-")
