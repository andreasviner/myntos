"""Supply-chain and CI configuration guardrails.

Keeps ``.github/dependabot.yml``, Docker base image digests, GitHub Actions
commit-SHA pins, and ``.gitleaks.toml`` valid before commits reach GitHub so
Dependabot never opens noisy ungrouped PRs, widens deliberate ``pyproject.toml``
upper bounds (such as ``anyio<4.15`` or ``starlette<1.4``), proposes major
runtime jumps on Docker base images, or silently breaks OpenSSF Scorecard /
Gitleaks checks.
"""

from __future__ import annotations

import ast
import json
import pathlib
import re
import tomllib
from typing import Any

import yaml  # type: ignore[import-untyped]

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEPENDABOT_PATH = REPO_ROOT / ".github" / "dependabot.yml"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
CI_WORKFLOW_PATH = WORKFLOWS_DIR / "ci.yml"
CODEQL_WORKFLOW_PATH = WORKFLOWS_DIR / "codeql.yml"
PRE_COMMIT_PATH = REPO_ROOT / ".pre-commit-config.yaml"
GITLEAKS_PATH = REPO_ROOT / ".gitleaks.toml"
POSTGRES_CI_SCRIPT_PATH = REPO_ROOT / "backend" / "tests" / "verify_postgres_ci.py"
FRONTEND_ASTRO_CONFIG_PATH = REPO_ROOT / "frontend" / "astro.config.mjs"
PORTAL_DIRECTORIES = ("/frontend", "/ansatt", "/timelister")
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
VALID_MULTI_GROUP_KEYS = frozenset(
    {
        "assignees",
        "commit-message",
        "dependency-type",
        "exclude-patterns",
        "labels",
        "milestone",
        "open-pull-requests-limit",
        "pull-request-branch-name",
        "schedule",
        "target-branch",
        "update-types",
    }
)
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


def _entry_directories(entry: dict[str, Any]) -> list[str]:
    has_single = "directory" in entry
    has_multi = "directories" in entry
    assert has_single ^ has_multi, (
        f"Dependabot entry must define exactly one of 'directory' or 'directories': {entry}"
    )
    if has_single:
        directory = entry["directory"]
        assert isinstance(directory, str) and directory
        return [directory]
    directories = entry["directories"]
    assert isinstance(directories, list) and directories
    assert all(isinstance(d, str) and d for d in directories)
    assert len(set(directories)) == len(directories), f"Duplicate directories: {directories}"
    return list(directories)


def _updates_by_key(data: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    updates = data.get("updates")
    assert isinstance(updates, list) and updates, "dependabot.yml must declare non-empty updates"
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in updates:
        assert isinstance(entry, dict)
        eco = entry.get("package-ecosystem")
        assert isinstance(eco, str) and eco
        for directory in _entry_directories(entry):
            key = (eco, directory)
            assert key not in by_key, f"Duplicate Dependabot update entry for {key}"
            by_key[key] = entry
    return by_key


def test_dependabot_consolidates_all_ecosystems_into_one_pr() -> None:
    """Every active ecosystem must join one multi-ecosystem group and skip noisy majors."""
    data = _load_dependabot()
    assert data.get("version") == 2

    multi_groups = data.get("multi-ecosystem-groups")
    assert isinstance(multi_groups, dict) and len(multi_groups) == 1, (
        "Define exactly one top-level multi-ecosystem-groups entry so Dependabot opens "
        "a single consolidated PR instead of flooding the repository with per-ecosystem PRs"
    )
    ((group_name, group_cfg),) = multi_groups.items()
    assert isinstance(group_name, str) and group_name
    assert isinstance(group_cfg, dict)
    unknown_group_keys = set(group_cfg) - VALID_MULTI_GROUP_KEYS
    assert not unknown_group_keys, (
        f"multi-ecosystem-groups.{group_name}: unknown keys {unknown_group_keys}"
    )
    schedule = group_cfg.get("schedule")
    assert isinstance(schedule, dict), f"multi-ecosystem-groups.{group_name}: missing schedule"
    interval = schedule.get("interval")
    assert interval in VALID_INTERVALS, (
        f"multi-ecosystem-groups.{group_name}: invalid schedule interval {interval!r}"
    )
    if interval != "weekly":
        assert "day" not in schedule, (
            f"multi-ecosystem-groups.{group_name}: schedule.day is only valid when "
            "schedule.interval is 'weekly'"
        )
    # Do not filter multi-ecosystem-groups by update-types: Docker @sha256 digest
    # refreshes carry no semver update-type and would be dropped; ignore majors instead.
    assert "update-types" not in group_cfg, (
        f"multi-ecosystem-groups.{group_name}: omit update-types and ignore semver-major "
        "per ecosystem so Docker digest updates remain in the single PR"
    )

    by_key = _updates_by_key(data)
    assert set(by_key) == EXPECTED_ECOSYSTEMS

    for key, entry in by_key.items():
        assert entry.get("multi-ecosystem-group") == group_name, (
            f"{key}: must set multi-ecosystem-group: {group_name!r} so all ecosystems share one PR"
        )
        assert "schedule" not in entry, (
            f"{key}: omit per-entry schedule when using multi-ecosystem-group"
        )
        assert "groups" not in entry, (
            f"{key}: omit per-entry groups when using multi-ecosystem-group"
        )
        patterns = entry.get("patterns")
        assert isinstance(patterns, list) and "*" in patterns, (
            f"{key}: multi-ecosystem-group entries must specify patterns: ['*']"
        )

        ignores = entry.get("ignore", [])
        assert isinstance(ignores, list) and ignores, (
            f"{key}: must ignore semver-major updates so breaking upgrades do not enter the PR"
        )
        ignores_wildcard_major = False
        for rule in ignores:
            assert isinstance(rule, dict), f"{key}: ignore entry must be a mapping"
            unknown_ignore_keys = set(rule) - VALID_IGNORE_KEYS
            assert not unknown_ignore_keys, f"{key}: unknown ignore keys {unknown_ignore_keys}"
            dep_name = rule.get("dependency-name")
            assert isinstance(dep_name, str) and dep_name
            if "update-types" in rule:
                ignore_types = rule["update-types"]
                assert isinstance(ignore_types, list) and ignore_types
                assert set(ignore_types) <= VALID_IGNORE_UPDATE_TYPES, (
                    f"{key}: invalid ignore update-types {ignore_types!r}"
                )
                if dep_name == "*" and "version-update:semver-major" in ignore_types:
                    ignores_wildcard_major = True
        assert ignores_wildcard_major, (
            f"{key}: must ignore dependency-name '*' for version-update:semver-major"
        )


def test_dependabot_respects_python_upper_bounds_and_docker_runtime_pins() -> None:
    """Block Dependabot from widening pyproject.toml caps or jumping Docker runtimes."""
    data = _load_dependabot()
    by_key = _updates_by_key(data)

    # Without lockfile-only, Dependabot widens upper caps such as ``anyio<4.15``
    # or ``starlette<1.4`` in backend/pyproject.toml and opens broken PRs.
    uv_entry = by_key[("uv", "/backend")]
    assert uv_entry.get("versioning-strategy") == "lockfile-only"

    # Keep both Dockerfiles in one consolidated docker entry and block Python minor jumps
    # (3.12 -> 3.15 is a semver-minor jump, so both major via '*' and python minor are ignored).
    docker_entries = [u for u in data["updates"] if u.get("package-ecosystem") == "docker"]
    assert len(docker_entries) == 1, (
        "Combine /backend and /frontend into one docker `directories:` entry"
    )
    assert set(_entry_directories(docker_entries[0])) == {"/backend", "/frontend"}

    backend_docker_ignores = {
        rule["dependency-name"]: set(rule.get("update-types", []))
        for rule in by_key[("docker", "/backend")].get("ignore", [])
    }
    assert "version-update:semver-major" in backend_docker_ignores.get("*", set())
    assert "version-update:semver-minor" in backend_docker_ignores.get("python", set())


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


def test_dependabot_groups_astro_across_all_three_portals() -> None:
    """Dependabot must bump all 3 portals together in the shared multi-ecosystem PR."""
    data = _load_dependabot()
    updates = data["updates"]
    npm_entries = [u for u in updates if u.get("package-ecosystem") == "npm"]
    assert len(npm_entries) == 1, (
        "Combine /frontend, /ansatt, and /timelister into one npm `directories:` entry so "
        "Dependabot does not open single-portal Astro PRs that fail version-parity tests"
    )
    entry = npm_entries[0]
    assert set(_entry_directories(entry)) == set(PORTAL_DIRECTORIES)
    assert entry.get("multi-ecosystem-group") in data.get("multi-ecosystem-groups", {})
    assert "*" in (entry.get("patterns") or [])


def test_frontend_dockerfile_installs_ca_certificates_for_workerd() -> None:
    """`@astrojs/cloudflare` boots workerd during `pnpm build`, which needs system CA certs."""
    astro_cfg = FRONTEND_ASTRO_CONFIG_PATH.read_text(encoding="utf-8")
    if "@astrojs/cloudflare" not in astro_cfg:
        return
    dockerfile_text = (REPO_ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    builder_stage = dockerfile_text.split("AS runtime", maxsplit=1)[0]
    if "slim" in builder_stage:
        assert "ca-certificates" in builder_stage, (
            "frontend/Dockerfile builds on a slim Node image with @astrojs/cloudflare; "
            "install ca-certificates so workerd does not abort with missing system CA certs"
        )


def test_ci_postgres_job_uses_checked_verification_script() -> None:
    """Keep the CI PostgreSQL smoke test in a ruff/mypy-checked file, not inline YAML."""
    assert POSTGRES_CI_SCRIPT_PATH.is_file(), f"Missing {POSTGRES_CI_SCRIPT_PATH}"
    ci_text = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "tests/verify_postgres_ci.py" in ci_text, (
        "ci.yml backend-postgres job must run tests/verify_postgres_ci.py so local pre-push "
        "and GitHub Actions execute the exact same linted/type-checked code"
    )
    script_text = POSTGRES_CI_SCRIPT_PATH.read_text(encoding="utf-8")
    tree = ast.parse(script_text, filename=str(POSTGRES_CI_SCRIPT_PATH))
    uses_in_transaction = any(
        isinstance(node, ast.Attribute) and node.attr == "in_transaction" for node in ast.walk(tree)
    )
    assert not uses_in_transaction, (
        "SQLAlchemy 2 returns True from conn.in_transaction() after autobegin even under "
        "AUTOCOMMIT; assert execution_options['isolation_level'] == 'AUTOCOMMIT' and "
        "pg_stat_activity.state == 'idle' instead"
    )
