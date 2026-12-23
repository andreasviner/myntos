"""Supply-chain and CI configuration guardrails.

Keeps ``.github/dependabot.yml``, Docker base image digests, GitHub Actions
commit-SHA pins, and ``.gitleaks.toml`` valid before commits reach GitHub so
Dependabot never opens noisy ungrouped PRs, widens deliberate ``pyproject.toml``
upper bounds (such as ``anyio<4.15`` or ``starlette<1.4``), proposes major
runtime jumps on Docker base images, or silently breaks OpenSSF Scorecard /
Gitleaks checks.
"""

from __future__ import annotations

import json
import pathlib
import re
import tomllib
from typing import Any

import yaml  # type: ignore[import-untyped]

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEPENDABOT_PATH = REPO_ROOT / ".github" / "dependabot.yml"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
CODEQL_WORKFLOW_PATH = WORKFLOWS_DIR / "codeql.yml"
PRE_COMMIT_PATH = REPO_ROOT / ".pre-commit-config.yaml"
GITLEAKS_PATH = REPO_ROOT / ".gitleaks.toml"
PORTAL_PACKAGE_JSONS = (
    REPO_ROOT / "frontend" / "package.json",
    REPO_ROOT / "ansatt" / "package.json",
    REPO_ROOT / "timelister" / "package.json",
)
DOCKERFILES = (
    REPO_ROOT / "backend" / "Dockerfile",
    REPO_ROOT / "frontend" / "Dockerfile",
)

EXPECTED_ECOSYSTEMS: frozenset[tuple[str, str]] = frozenset(
    {
        ("github-actions", "/"),
        ("uv", "/backend"),
        ("npm", "/frontend"),
        ("npm", "/ansatt"),
        ("npm", "/timelister"),
        ("docker", "/backend"),
        ("docker", "/frontend"),
        ("docker-compose", "/"),
    }
)

VALID_INTERVALS = frozenset({"daily", "weekly", "monthly"})
VALID_GROUP_KEYS = frozenset(
    {"applies-to", "dependency-type", "patterns", "exclude-patterns", "update-types"}
)
VALID_GROUP_APPLIES_TO = frozenset({"version-updates", "security-updates"})
VALID_GROUP_UPDATE_TYPES = frozenset({"major", "minor", "patch"})
VALID_IGNORE_KEYS = frozenset({"dependency-name", "versions", "update-types"})
VALID_IGNORE_UPDATE_TYPES = frozenset(
    {
        "version-update:semver-major",
        "version-update:semver-minor",
        "version-update:semver-patch",
    }
)

_DOCKER_PIN_RE = re.compile(r"@sha256:[0-9a-f]{64}(\s|$)")
_ACTION_SHA_RE = re.compile(r"@[0-9a-f]{40}(\s|$|#)")


def _load_dependabot() -> dict[str, Any]:
    assert DEPENDABOT_PATH.is_file(), f"Missing {DEPENDABOT_PATH}"
    parsed = yaml.safe_load(DEPENDABOT_PATH.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict), "dependabot.yml must parse to a YAML mapping"
    return parsed


def _updates_by_key(data: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    updates = data.get("updates")
    assert isinstance(updates, list) and updates, "dependabot.yml must declare non-empty updates"
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in updates:
        assert isinstance(entry, dict)
        eco = entry.get("package-ecosystem")
        directory = entry.get("directory")
        assert isinstance(eco, str) and isinstance(directory, str)
        key = (eco, directory)
        assert key not in by_key, f"Duplicate Dependabot update entry for {key}"
        by_key[key] = entry
    return by_key


def test_dependabot_covers_active_ecosystems_and_groups_minor_patch() -> None:
    """Every active ecosystem must group minor/patch version updates and cap open PRs."""
    data = _load_dependabot()
    assert data.get("version") == 2

    by_key = _updates_by_key(data)
    assert set(by_key) == EXPECTED_ECOSYSTEMS

    for key, entry in by_key.items():
        schedule = entry.get("schedule")
        assert isinstance(schedule, dict), f"{key}: missing schedule"
        interval = schedule.get("interval")
        assert interval in VALID_INTERVALS, f"{key}: invalid schedule interval"
        if interval != "weekly":
            assert "day" not in schedule, (
                f"{key}: schedule.day is only valid when schedule.interval is 'weekly'"
            )

        limit = entry.get("open-pull-requests-limit")
        assert isinstance(limit, int) and 1 <= limit <= 5, (
            f"{key}: open-pull-requests-limit must be between 1 and 5, got {limit!r}"
        )

        groups = entry.get("groups")
        assert isinstance(groups, dict) and groups, (
            f"{key}: must define Dependabot groups to avoid flooding PRs"
        )
        has_minor_patch_group = False
        for group_name, cfg in groups.items():
            assert isinstance(cfg, dict), f"{key}.{group_name}: group must be a mapping"
            unknown_keys = set(cfg) - VALID_GROUP_KEYS
            assert not unknown_keys, f"{key}.{group_name}: unknown keys {unknown_keys}"

            applies_to = cfg.get("applies-to", "version-updates")
            assert applies_to in VALID_GROUP_APPLIES_TO, (
                f"{key}.{group_name}: invalid applies-to {applies_to!r}"
            )

            update_types = cfg.get("update-types")
            assert isinstance(update_types, list) and update_types, (
                f"{key}.{group_name}: must specify update-types"
            )
            assert set(update_types) <= VALID_GROUP_UPDATE_TYPES, (
                f"{key}.{group_name}: invalid update-types {update_types!r}"
            )

            patterns = cfg.get("patterns")
            assert isinstance(patterns, list) and patterns, (
                f"{key}.{group_name}: must specify patterns"
            )

            if (
                applies_to == "version-updates"
                and "*" in patterns
                and {"minor", "patch"} <= set(update_types)
                and "major" not in update_types
            ):
                has_minor_patch_group = True

        assert has_minor_patch_group, (
            f"{key}: must include a version-updates group bundling '*' minor and patch updates "
            "(without mixing in major upgrades)"
        )

        ignores = entry.get("ignore", [])
        assert isinstance(ignores, list), f"{key}: ignore must be a list"
        for rule in ignores:
            assert isinstance(rule, dict), f"{key}: ignore entry must be a mapping"
            unknown_ignore_keys = set(rule) - VALID_IGNORE_KEYS
            assert not unknown_ignore_keys, f"{key}: unknown ignore keys {unknown_ignore_keys}"
            assert isinstance(rule.get("dependency-name"), str) and rule["dependency-name"]
            if "update-types" in rule:
                ignore_types = rule["update-types"]
                assert isinstance(ignore_types, list) and ignore_types
                assert set(ignore_types) <= VALID_IGNORE_UPDATE_TYPES, (
                    f"{key}: invalid ignore update-types {ignore_types!r}"
                )


def test_dependabot_respects_python_upper_bounds_and_docker_runtime_pins() -> None:
    """Block Dependabot from widening pyproject.toml caps or jumping Docker runtimes."""
    by_key = _updates_by_key(_load_dependabot())

    # Without lockfile-only, Dependabot widens upper caps such as ``anyio<4.15``
    # or ``starlette<1.4`` in backend/pyproject.toml and opens broken PRs.
    uv_entry = by_key[("uv", "/backend")]
    assert uv_entry.get("versioning-strategy") == "lockfile-only"

    # Python 3.12 -> 3.15 is a semver-minor jump, so both major and minor must be ignored.
    backend_docker_ignores = {
        rule["dependency-name"]: set(rule.get("update-types", []))
        for rule in by_key[("docker", "/backend")].get("ignore", [])
    }
    assert {"version-update:semver-major", "version-update:semver-minor"} <= (
        backend_docker_ignores.get("python", set())
    )

    frontend_docker_ignores = {
        rule["dependency-name"]: set(rule.get("update-types", []))
        for rule in by_key[("docker", "/frontend")].get("ignore", [])
    }
    assert "version-update:semver-major" in frontend_docker_ignores.get("node", set())
    assert "version-update:semver-major" in frontend_docker_ignores.get("caddy", set())


def test_dockerfiles_pin_base_images_by_sha256_digest() -> None:
    """OpenSSF Scorecard Pinned-Dependencies requires @sha256 digests on every FROM."""
    for dockerfile in DOCKERFILES:
        assert dockerfile.is_file(), f"Missing {dockerfile}"
        from_lines = [
            line.strip()
            for line in dockerfile.read_text(encoding="utf-8").splitlines()
            if re.match(r"^\s*FROM\s+", line)
        ]
        assert from_lines, f"No FROM lines found in {dockerfile}"
        for line in from_lines:
            assert _DOCKER_PIN_RE.search(line), (
                f"Unpinned Docker base image in {dockerfile}: {line}"
            )


def test_github_workflows_pin_actions_to_full_commit_shas() -> None:
    """OpenSSF Scorecard Pinned-Dependencies requires 40-char SHAs on every action uses:."""
    workflow_files = sorted(WORKFLOWS_DIR.glob("*.yml")) + sorted(WORKFLOWS_DIR.glob("*.yaml"))
    assert workflow_files, f"No workflow files found in {WORKFLOWS_DIR}"
    for wf in workflow_files:
        for lineno, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), start=1):
            if re.match(r"^\s*-?\s*uses:\s+", line):
                assert _ACTION_SHA_RE.search(line), (
                    f"Unpinned GitHub Action in {wf.name}:{lineno}: {line.strip()}"
                )


def test_codeql_sast_workflow_is_configured_and_least_privilege() -> None:
    """Keep CodeQL SAST active for Python and JS/TS with read-only top-level permissions."""
    assert CODEQL_WORKFLOW_PATH.is_file(), f"Missing {CODEQL_WORKFLOW_PATH}"
    parsed = yaml.safe_load(CODEQL_WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    assert parsed.get("permissions") == {"contents": "read"}
    jobs = parsed.get("jobs")
    assert isinstance(jobs, dict) and "analyze" in jobs
    analyze = jobs["analyze"]
    languages = set(analyze.get("strategy", {}).get("matrix", {}).get("language", []))
    assert {"python", "javascript-typescript"} <= languages


def test_gitleaks_config_uses_v824_singular_allowlist() -> None:
    """Gitleaks v8.24.x silently ignores plural [[allowlists]]; enforce singular [allowlist]."""
    assert GITLEAKS_PATH.is_file(), f"Missing {GITLEAKS_PATH}"
    parsed = tomllib.loads(GITLEAKS_PATH.read_text(encoding="utf-8"))
    assert parsed.get("extend", {}).get("useDefault") is True
    assert "allowlists" not in parsed, "Gitleaks v8.24.x ignores [[allowlists]]; use [allowlist]"
    allowlist = parsed.get("allowlist")
    assert isinstance(allowlist, dict), "Expected singular [allowlist] table in .gitleaks.toml"
    paths = allowlist.get("paths", [])
    assert not any("backend/src" in str(p) or "backend/tests" in str(p) for p in paths), (
        "Never allowlist broad source/test directories in .gitleaks.toml"
    )


def test_pre_commit_uses_locked_ruff_and_runs_supply_chain_gate() -> None:
    """Keep pre-commit's ruff aligned with backend/uv.lock and run supply-chain checks."""
    assert PRE_COMMIT_PATH.is_file(), f"Missing {PRE_COMMIT_PATH}"
    parsed = yaml.safe_load(PRE_COMMIT_PATH.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    repos = parsed.get("repos")
    assert isinstance(repos, list)

    external_repos = {str(r.get("repo", "")) for r in repos if isinstance(r, dict)}
    assert "https://github.com/astral-sh/ruff-pre-commit" not in external_repos, (
        "Run ruff via the local uv-locked backend venv instead of a drifting ruff-pre-commit rev"
    )

    hook_ids = {
        str(h.get("id"))
        for r in repos
        if isinstance(r, dict)
        for h in (r.get("hooks") or [])
        if isinstance(h, dict)
    }
    assert {"gitleaks", "ruff-check", "ruff-format", "ci-supply-chain"} <= hook_ids


def test_all_three_portals_pin_the_same_astro_version() -> None:
    """Keep frontend, ansatt, and timelister on the same Astro release to avoid lockfile drift."""
    versions: dict[str, str] = {}
    for pkg_path in PORTAL_PACKAGE_JSONS:
        data = json.loads(pkg_path.read_text(encoding="utf-8"))
        astro_ver = data.get("dependencies", {}).get("astro")
        assert isinstance(astro_ver, str) and astro_ver, f"Missing astro in {pkg_path}"
        versions[pkg_path.parent.name] = astro_ver
    assert len(set(versions.values())) == 1, f"Astro version mismatch across portals: {versions}"
