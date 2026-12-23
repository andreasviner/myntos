"""Static and runtime guardrails preventing past CodeQL SAST alert classes from returning.

Enforces three invariants that correspond directly to resolved CodeQL alerts:

1. ``py/polynomial-redos``: compiled regexes in ``error_messages_en.py`` and
   ``findings_en/*.py`` must not combine overlapping whitespace and wildcard
   quantifiers (such as ``\\s+(.+)`` or ``(.+?)\\s+``), and every pattern plus
   wrapper parser must handle adversarial whitespace inputs in linear time.
2. ``py/stack-trace-exposure``: ``except ... as exc:`` blocks in FastAPI route
   modules under ``myntos/api/`` must not pass raw exception strings
   (``str(exc)``, f-strings containing ``exc``, ``traceback.format_exc()``) into
   direct HTTP response builders (``JSONResponse``, ``PlainTextResponse``,
   ``HTMLResponse``, ``Response``, ``_oauth_error_response``, ``_refused``,
   ``_mcp_token_error``).
"""

from __future__ import annotations

import ast
import pathlib
import re
import time

from myntos.core import error_messages_en as em

BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src" / "myntos"
API_DIR = SRC_DIR / "api"
CORE_DIR = SRC_DIR / "core"
ERROR_LOCALIZATION_FILES = (
    *sorted(CORE_DIR.glob("*error_messages*.py")),
    *sorted((CORE_DIR / "findings_en").glob("*.py")),
)

# Shapes known to cause quadratic/exponential backtracking on repeated whitespace
# or repeated characters when the trailing anchor fails to match.
_POLYNOMIAL_REDOS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "overlapping \\s quantifier before wildcard",
        re.compile(r"\\s[\+\*](?:\(\?:|\()?(?:\\s|\.)[\+\*]"),
    ),
    (
        "overlapping wildcard before \\s quantifier",
        re.compile(r"(?:\.[\+\*]\??\)?|\\s[\+\*]\??\)?)\\s[\+\*]"),
    ),
    (
        "nested quantifier over wildcard or character class",
        re.compile(r"\((?:\.\+|\.\*|\\s\+|\[\^[^\]]+\]\+)[\?]?\)\+"),
    ),
)

# Direct HTTP response constructors / error-response helpers where CodeQL flags
# exception text as stack-trace exposure (`py/stack-trace-exposure`).
_RESPONSE_BUILDERS = frozenset(
    {
        "JSONResponse",
        "PlainTextResponse",
        "HTMLResponse",
        "Response",
        "_oauth_error_response",
        "_refused",
        "_mcp_token_error",
    }
)
_SAFE_EXC_INSPECTORS = frozenset({"type", "isinstance", "error_code"})


def _literal_prefix(pattern: str) -> str:
    """Extract the leading static literal from an anchored regex so fuzz inputs enter its body."""
    body = pattern[1:] if pattern.startswith("^") else pattern
    out: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt in ".()[]{}+*?^$|\\":
                out.append(nxt)
                i += 2
                continue
            break
        if ch in ".()[]{}+*?^$|":
            break
        out.append(ch)
        i += 1
    return "".join(out)


def _find_redos_regex_violations(source: str, filename: str) -> list[str]:
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "compile"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            continue
        pattern = node.args[0].value
        for reason, detector in _POLYNOMIAL_REDOS_PATTERNS:
            if detector.search(pattern):
                violations.append(f"{filename}:{node.lineno}: {reason}: {pattern!r}")
    return violations


_STRING_METHODS = frozenset(
    {"strip", "lstrip", "rstrip", "lower", "upper", "replace", "format", "splitlines"}
)
_PASSTHROUGH_FORMATTERS = frozenset({"translate_error_detail", "localized_error_detail"})


def _is_tainted_string_expr(expr: ast.AST, tainted_strings: set[str], exc_name: str) -> bool:
    """Return True if ``expr`` evaluates to raw/derived exception text (not a DB/bool call)."""
    if isinstance(expr, ast.Name):
        return expr.id in tainted_strings
    if isinstance(expr, ast.Attribute):
        return (
            expr.attr == "args" and isinstance(expr.value, ast.Name) and expr.value.id == exc_name
        )
    if isinstance(expr, ast.JoinedStr):
        return any(
            isinstance(part, ast.FormattedValue)
            and (
                (isinstance(part.value, ast.Name) and part.value.id == exc_name)
                or _is_tainted_string_expr(part.value, tainted_strings, exc_name)
            )
            for part in expr.values
        )
    if isinstance(expr, ast.BinOp):
        return _is_tainted_string_expr(
            expr.left, tainted_strings, exc_name
        ) or _is_tainted_string_expr(expr.right, tainted_strings, exc_name)
    if isinstance(expr, ast.IfExp):
        return _is_tainted_string_expr(
            expr.body, tainted_strings, exc_name
        ) or _is_tainted_string_expr(expr.orelse, tainted_strings, exc_name)
    if isinstance(expr, ast.Subscript):
        return _is_tainted_string_expr(expr.value, tainted_strings, exc_name)
    if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
        return any(_is_tainted_string_expr(el, tainted_strings, exc_name) for el in expr.elts)
    if isinstance(expr, ast.Dict):
        return any(
            val is not None and _is_tainted_string_expr(val, tainted_strings, exc_name)
            for val in expr.values
        )
    if isinstance(expr, ast.Call):
        callee = ast.unparse(expr.func)
        if callee in _SAFE_EXC_INSPECTORS:
            return False
        if callee in {"traceback.format_exc", "format_exc"}:
            return True
        if callee in {"str", "repr"}:
            return any(
                (isinstance(arg, ast.Name) and arg.id == exc_name)
                or _is_tainted_string_expr(arg, tainted_strings, exc_name)
                for arg in expr.args
            )
        if isinstance(expr.func, ast.Attribute) and expr.func.attr in _STRING_METHODS:
            return _is_tainted_string_expr(expr.func.value, tainted_strings, exc_name)
        callee_short = (
            expr.func.id
            if isinstance(expr.func, ast.Name)
            else expr.func.attr
            if isinstance(expr.func, ast.Attribute)
            else ""
        )
        if callee_short in _PASSTHROUGH_FORMATTERS:
            return any(
                _is_tainted_string_expr(arg, tainted_strings, exc_name) for arg in expr.args
            ) or any(
                _is_tainted_string_expr(kw.value, tainted_strings, exc_name) for kw in expr.keywords
            )
    return False


def _find_response_exception_leaks(source: str, filename: str) -> list[str]:
    """Detect ``except ... as exc:`` handlers returning raw exception text in HTTP responses."""
    tree = ast.parse(source, filename=filename)
    leaks: list[str] = []
    for handler in ast.walk(tree):
        if not (isinstance(handler, ast.ExceptHandler) and handler.name):
            continue
        exc_name = handler.name
        tainted_strings: set[str] = set()
        for stmt in handler.body:
            for node in ast.walk(stmt):
                if isinstance(node, ast.Assign):
                    if _is_tainted_string_expr(node.value, tainted_strings, exc_name):
                        for target in node.targets:
                            if isinstance(target, ast.Name):
                                tainted_strings.add(target.id)
                elif isinstance(node, ast.Return) and isinstance(node.value, ast.Call):
                    callee = (
                        node.value.func.id
                        if isinstance(node.value.func, ast.Name)
                        else node.value.func.attr
                        if isinstance(node.value.func, ast.Attribute)
                        else ""
                    )
                    if callee not in _RESPONSE_BUILDERS:
                        continue
                    for arg in node.value.args:
                        if _is_tainted_string_expr(arg, tainted_strings, exc_name):
                            leaks.append(
                                f"{filename}:{node.lineno}: {callee}({ast.unparse(arg)}) "
                                f"exposes exception `{exc_name}`"
                            )
                    for kw in node.value.keywords:
                        if _is_tainted_string_expr(kw.value, tainted_strings, exc_name):
                            leaks.append(
                                f"{filename}:{node.lineno}: {callee}({kw.arg}="
                                f"{ast.unparse(kw.value)}) exposes exception `{exc_name}`"
                            )
    return leaks


def test_error_localization_regexes_avoid_polynomial_backtracking() -> None:
    """No compiled regex in error/finding localization may contain overlapping whitespace ReDoS."""
    violations: list[str] = []
    for path in ERROR_LOCALIZATION_FILES:
        rel = str(path.relative_to(BACKEND_ROOT))
        violations.extend(_find_redos_regex_violations(path.read_text(encoding="utf-8"), rel))
    assert violations == [], "Polynomial ReDoS regex pattern(s) detected:\n" + "\n".join(violations)


def test_all_backend_regexes_avoid_overlapping_whitespace_redos() -> None:
    """No compiled regex across backend/src/myntos may combine overlapping \\s and wildcard."""
    whitespace_detectors = _POLYNOMIAL_REDOS_PATTERNS[:2]
    violations: list[str] = []
    for path in sorted(SRC_DIR.rglob("*.py")):
        rel = str(path.relative_to(BACKEND_ROOT))
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "compile"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                continue
            pattern = node.args[0].value
            for reason, detector in whitespace_detectors:
                if detector.search(pattern):
                    violations.append(f"{rel}:{node.lineno}: {reason}: {pattern!r}")
    assert violations == [], "Overlapping whitespace ReDoS regex(es) detected:\n" + "\n".join(
        violations
    )


def test_redos_detector_catches_regressed_wrapper_regex() -> None:
    """Self-test ensuring the static ReDoS guard triggers on the exact pattern from alert #55."""
    bad = 'import re\n_BAD = re.compile(r"^«([^»]+)»:\\s+(.+)$")\n'
    found = _find_redos_regex_violations(bad, "synthetic.py")
    assert len(found) == 1
    assert "overlapping" in found[0]


def test_all_error_patterns_and_wrappers_stay_linear_on_adversarial_whitespace() -> None:
    """Every regex in ``_PATTERNS_EN`` and every wrapper parser must finish fast on long spaces."""
    pad = "  " * 2_000 + "\nx"
    t0 = time.monotonic()

    # Sweep every compiled regex in _PATTERNS_EN with its own literal prefix + failing tail.
    for pattern, _replacement in em._PATTERNS_EN:
        prefix = _literal_prefix(pattern.pattern)
        pattern.match(f"{prefix}{pad}")

    # Sweep top-level localization + recursive wrapper parsers with a larger adversarial payload.
    big_pad = "  " * 15_000 + "\nx"
    for sample in (
        f"«fil.csv»: {big_pad}",
        f"Ingenting ble ført: {big_pad}",
        f"Ingenting ble lagt i bilagsarkivet: {big_pad}",
        f"{em._DOCS_STOPPED_POSTED_PREFIX} {big_pad}",
        f"{em._DOCS_STOPPED_ONLY_PREFIX} {big_pad}",
        f"Ugyldig organisasjonsnummer: {big_pad}",
    ):
        em.translate_error_detail("invalid_input", sample, language="en")

    elapsed = time.monotonic() - t0
    assert elapsed < 1.5, f"Error localization regex sweep took {elapsed:.2f}s (possible ReDoS)"


def test_api_error_responses_never_expose_raw_exception_strings() -> None:
    """No API ``except`` handler may return ``str(exc)`` directly inside an HTTP response body."""
    leaks: list[str] = []
    for path in sorted(API_DIR.rglob("*.py")):
        rel = str(path.relative_to(BACKEND_ROOT))
        leaks.extend(_find_response_exception_leaks(path.read_text(encoding="utf-8"), rel))
    assert leaks == [], (
        "Exception text leaked into HTTP response (py/stack-trace-exposure):\n" + "\n".join(leaks)
    )


def test_stack_trace_exposure_guard_catches_regressed_oauth_handler() -> None:
    """Self-test ensuring the static AST guard triggers on direct and aliased exception text."""
    bad = (
        "def handler():\n"
        "    try:\n"
        "        work()\n"
        "    except RefreshTokenReusedError as exc:\n"
        "        return _oauth_error_response(status_code=400, detail=str(exc))\n"
    )
    leaks = _find_response_exception_leaks(bad, "synthetic.py")
    assert len(leaks) == 1
    assert "_oauth_error_response" in leaks[0]

    bad_aliased = (
        "def handler():\n"
        "    try:\n"
        "        work()\n"
        "    except ValueError as exc:\n"
        '        msg = f"feil: {exc}"\n'
        '        return JSONResponse(status_code=400, content={"detail": msg})\n'
    )
    assert len(_find_response_exception_leaks(bad_aliased, "synthetic.py")) == 1

    safe = (
        "def handler():\n"
        "    try:\n"
        "        work()\n"
        "    except ValueError as exc:\n"
        '        is_redir = "redirect_uri" in str(exc).lower()\n'
        "        return _oauth_error_response(\n"
        '            status_code=400, detail="bad redir" if is_redir else "bad request"\n'
        "        )\n"
    )
    assert _find_response_exception_leaks(safe, "synthetic.py") == []
