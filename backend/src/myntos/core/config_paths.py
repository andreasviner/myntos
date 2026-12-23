"""Path and secret-material helpers for :mod:`myntos.core.config`."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import SecretStr

REPO_ROOT = Path(__file__).resolve().parents[4]


def active_env_files() -> tuple[Path, ...]:
    """Locate the active deployment's ``.env`` file(s) without hardcoding ``REPO_ROOT``.

    Allows a sibling product package (installing ``myntos`` as an editable core
    dependency) to run from its own ``backend/`` directory (or pass
    ``MYNTOS_ENV_FILE`` when running Alembic across repos) while keeping its
    own database, storage paths, and secrets strictly isolated.

    Setting ``MYNTOS_ENV_FILE=""`` explicitly disables ``.env`` loading
    altogether (used at the top of ``tests/conftest.py`` so test runs never
    read a live production ``.env`` during import).
    """
    raw = os.environ.get("MYNTOS_ENV_FILE")
    if raw is not None:
        explicit = raw.strip()
        if not explicit:
            return ()
        return (Path(explicit).expanduser().resolve(),)
    cwd = Path.cwd().resolve()
    if cwd.name == "backend" and (cwd.parent / ".env").is_file():
        return (cwd.parent / ".env", cwd / ".env")
    if (cwd / ".env").is_file():
        return (cwd / ".env",)
    return (REPO_ROOT / ".env", Path(".env"))


def active_app_root() -> Path:
    """Root directory of the active deployment (anchors relative ``./data`` and ``./secrets``)."""
    explicit = os.environ.get("MYNTOS_ENV_FILE", "").strip()
    if explicit:
        env_path = Path(explicit).expanduser().resolve()
        return env_path.parent
    cwd = Path.cwd().resolve()
    if cwd.name == "backend" and (cwd.parent / ".env").is_file():
        return cwd.parent
    return REPO_ROOT


def key_material(secret: SecretStr | None) -> bytes | None:
    """Signing-key bytes from an inline setting, or ``None`` when it is blank.

    Newlines survive a secret binding badly, so a PEM pasted as a single line
    with ``\\n`` escapes is accepted as well as a real multi-line one.
    """
    if secret is None:
        return None
    raw = secret.get_secret_value().strip()
    if not raw:
        return None
    if "\\n" in raw and "\n" not in raw:
        raw = raw.replace("\\n", "\n")
    return raw.encode("utf-8")


def repo_relative(path: Path | None) -> Path | None:
    """Resolve a configured path against the repository root, not the cwd.

    ``.env`` documents ``./secrets/maskinporten.jwk.json``, and the backend is
    normally started from ``backend/``, so a relative path read literally would
    point at a file that is not there. Anchoring on the repo root makes the
    documented value mean what it looks like it means, and an absolute path
    (what production should use) passes through untouched.
    """
    if path is None:
        return None
    return path if path.is_absolute() else (active_app_root() / path).resolve()
