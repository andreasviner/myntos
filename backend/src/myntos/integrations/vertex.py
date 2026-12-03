"""Google Cloud Vertex AI (EU) — the frontier «Ultra» model tier.

Løynd serves «Lite», «Medium», «Smart», and every image/PDF extraction inside
the EEA. «Ultra» (``Level.ULTRA``, available exclusively on ``KI Pro`` and
``KI Ekspert``) routes text-only prompts to Google Cloud Vertex AI pinned to an
EU endpoint (``eu`` multi-region or ``europe-*``) with project-level ephemeral
RAM-only caching (never persisted to disk) and Google Cloud's CDPA no-training
guarantee.

Hard boundaries enforced in code (CLAUDE.md rule 5):
- **EU-only endpoints:** :func:`is_eu_location` accepts only ``eu`` or
  ``europe-*`` (excluding ``global`` and every non-EU region). Misconfiguration
  fails closed — :func:`is_configured` returns ``False`` and :func:`endpoint_url`
  raises ``ValueError``.
- **No search or grounding:** Requests never send ``tools``, ``search``, or
  Google Search/Maps grounding parameters (which mandate 30-day logging).
- **No raw images or PDFs:** Vision/OCR stays on Løynd's own machines in Norway
  (:mod:`myntos.integrations.loynd`); this module only ever handles text chat
  completions.
- **Full reasoning-token accounting:** Vertex AI's OpenAI-compatible endpoint
  reports Gemini's thinking tokens in ``completion_tokens_details.reasoning_tokens``
  *separately* from ``completion_tokens`` (so ``total_tokens == prompt + completion
  + reasoning``). :func:`extract_usage` counts billable output tokens accurately
  without double-counting if a future release folds them into ``completion_tokens``,
  and applies the discounted rate to ``prompt_tokens_details.cached_tokens``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from myntos.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_MICRO_NOK = Decimal("0.000001")
_MILLION = Decimal(1_000_000)

# GCP EU regions and the EU multi-region (`eu`). Note that `europe-west2`
# (London, UK) and `europe-west6` (Zurich, CH) are EEA-equivalent under
# bokføringsforskriften § 7-5 (UK + Switzerland + EEA), while `eu` strictly
# covers EU member states only. Reject `global`, `us-*`, `asia-*`, etc.
_EU_LOCATION_RE = re.compile(r"^(?:eu|europe-[a-z]+\d+)$")
_PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,62}$")
_REASONING_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh"})
_THINKING_LEVELS: dict[str, str] = {
    "minimal": "MINIMAL",
    "low": "LOW",
    "medium": "MEDIUM",
    "high": "HIGH",
    "xhigh": "HIGH",
}


def is_eu_location(location: str) -> bool:
    """Return True iff ``location`` pins Vertex AI processing strictly to Europe."""
    return bool(_EU_LOCATION_RE.match(location.strip().lower()))


def _api_key(settings: Settings | None = None) -> str | None:
    cfg = settings or get_settings()
    secret = cfg.vertex_ai_api_key
    if secret is None:
        return None
    value = secret.get_secret_value().strip()
    return value or None


def project_id(settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    return cfg.vertex_ai_project_id.strip()


def location(settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    return cfg.vertex_ai_location.strip().lower()


def model_name(settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    return cfg.vertex_ai_model.strip()


def is_configured(settings: Settings | None = None) -> bool:
    """Whether Vertex AI EU is configured and safe to call for ``Level.ULTRA``."""
    cfg = settings or get_settings()
    if _api_key(cfg) is None:
        return False
    proj = project_id(cfg)
    if not proj or not _PROJECT_ID_RE.match(proj):
        return False
    loc = location(cfg)
    if not is_eu_location(loc):
        logger.warning(
            "Vertex AI location %r is not an EU location; disabling Ultra tier",
            loc,
        )
        return False
    return bool(model_name(cfg))


def endpoint_url(settings: Settings | None = None) -> str:
    """Regional OpenAI-compatible ``/chat/completions`` URL pinned to Europe.

    Raises :class:`ValueError` if the configured location is not an EU location
    or the project id is missing/malformed, so a misconfigured ``.env`` can
    never silently route accounting data through Vertex AI's global endpoint.
    """
    cfg = settings or get_settings()
    proj = project_id(cfg)
    if not proj or not _PROJECT_ID_RE.match(proj):
        raise ValueError("VERTEX_AI_PROJECT_ID er ikke gyldig konfigurert")
    loc = location(cfg)
    if not is_eu_location(loc):
        raise ValueError(f"VERTEX_AI_LOCATION må være i Europa (fikk {loc!r})")
    host = "aiplatform.eu.rep.googleapis.com" if loc == "eu" else f"{loc}-aiplatform.googleapis.com"
    return f"https://{host}/v1/projects/{proj}/locations/{loc}/endpoints/openapi/chat/completions"


def auth_headers(settings: Settings | None = None) -> dict[str, str]:
    """HTTP headers for Vertex AI API-key authentication.

    Vertex AI's OpenAI-compatible regional endpoint requires ``x-goog-api-key``
    for API keys (``Authorization: Bearer`` is reserved for OAuth2 tokens and
    returns HTTP 401 when given an API key).
    """
    key = _api_key(settings)
    if key is None:
        raise ValueError("VERTEX_AI_API_KEY er ikke konfigurert")
    return {
        "Content-Type": "application/json",
        "x-goog-api-key": key,
    }


def build_payload(
    *,
    messages: Sequence[dict[str, str]],
    max_tokens: int,
    stream: bool,
    include_thoughts: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Build a stateless OpenAI-compatible payload with no search or grounding.

    When ``include_thoughts`` is True and reasoning is enabled (``effort != "none"``),
    requests Gemini thought summaries via Vertex AI's ``extra_body.google.thinking_config``
    (omitting ``reasoning_effort`` because Vertex AI rejects specifying both).
    """
    cfg = settings or get_settings()
    payload: dict[str, Any] = {
        "model": model_name(cfg),
        "messages": list(messages),
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": stream,
    }
    effort = cfg.vertex_ai_reasoning_effort.strip().lower()
    if include_thoughts and effort != "none":
        thinking_config: dict[str, Any] = {"include_thoughts": True}
        level = _THINKING_LEVELS.get(effort)
        if level is not None:
            thinking_config["thinking_level"] = level
        payload["extra_body"] = {
            "google": {
                "thinking_config": thinking_config,
                "thought_tag_marker": "think",
            }
        }
    elif effort in _REASONING_EFFORTS:
        payload["reasoning_effort"] = effort
    if stream:
        payload["stream_options"] = {"include_usage": True}
    return payload


def _pos_int(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


def extract_usage(reported: object) -> tuple[int, int, int]:
    """Return ``(prompt_tokens, cached_prompt_tokens, billable_output_tokens)``.

    Vertex AI's OpenAI-compatible endpoint reports Gemini's thinking tokens in
    ``completion_tokens_details.reasoning_tokens`` *outside* ``completion_tokens``
    (so ``total_tokens == prompt_tokens + completion_tokens + reasoning_tokens``).
    Checking ``total_tokens`` captures both that layout and the standard OpenAI
    layout (where ``completion_tokens`` already includes ``reasoning_tokens``)
    without ever double-counting.
    """
    if not isinstance(reported, dict):
        return 0, 0, 0
    prompt = _pos_int(reported.get("prompt_tokens"))
    completion = _pos_int(reported.get("completion_tokens"))
    total = _pos_int(reported.get("total_tokens"))

    prompt_details = reported.get("prompt_tokens_details")
    cached = (
        _pos_int(prompt_details.get("cached_tokens")) if isinstance(prompt_details, dict) else 0
    )
    cached = min(cached, prompt)

    comp_details = reported.get("completion_tokens_details")
    reasoning = (
        _pos_int(comp_details.get("reasoning_tokens")) if isinstance(comp_details, dict) else 0
    )

    if reasoning > 0 and total >= prompt + completion + reasoning:
        billable_output = completion + reasoning
    elif total > prompt + completion:
        billable_output = total - prompt
    else:
        billable_output = completion

    return prompt, cached, billable_output


def cost_nok(
    *,
    prompt_tokens: int,
    cached_prompt_tokens: int,
    output_tokens: int,
    settings: Settings | None = None,
) -> Decimal:
    """Compute net (ex. VAT) NOK cost quantized to micro-kroner (6 decimals)."""
    cfg = settings or get_settings()
    prompt = max(prompt_tokens, 0)
    cached = min(max(cached_prompt_tokens, 0), prompt)
    uncached = prompt - cached
    output = max(output_tokens, 0)
    if prompt <= 0 and output <= 0:
        return Decimal("0.000000")
    raw = (
        Decimal(uncached) * cfg.vertex_ai_input_nok_per_million
        + Decimal(cached) * cfg.vertex_ai_cached_input_nok_per_million
        + Decimal(output) * cfg.vertex_ai_output_nok_per_million
    ) / _MILLION
    return raw.quantize(_MICRO_NOK, rounding=ROUND_HALF_UP)
