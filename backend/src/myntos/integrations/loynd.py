"""Løynd — the model that reads a bilag.

Løynd (loynd.no, Lindeman Technologies AS) runs its inference in Norway and the
EU and retains nothing. That is the whole reason it is the one external service
allowed to see a user's documents: a bilag is a business record, often naming a
counterparty and sometimes a person, and sending it to a model hosted outside
the EEA would be a transfer this system has no basis for and no way to explain
in a personvernerklæring.

It said "in Norway" until 2026-11-25. The free model still runs on Løynd's own
machines in Norway, but the paid levels (:class:`Level`) are larger models, and
Løynd serves those with extra inference capacity in the EU as well. So the
promise Myntos can keep for every level is the EEA one, and that is the one it
makes: CLAUDE.md rule 5 was always about the EEA, and Norway was a stricter
answer than the rule asked for.

The API is OpenAI-shaped (``POST /v1/chat/completions``), so nothing here is
Løynd-specific beyond the base URL and the model names — all configurable, so
pointing this at a self-hosted model is an env change rather than a rewrite.

**Every call is optional.** The register works without a key: the caller is
expected to fall back to its own reading, which is why unconfigured, unreachable
and nonsense-answer all raise the same kind of error rather than propagating a
failure to the user. An accounting system must not stop working because a model
is down.
"""

from __future__ import annotations

import base64
import enum
import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

import httpx

from myntos.core.config import get_settings
from myntos.domain.webhooks.errors import InvalidWebhookUrlError
from myntos.domain.webhooks.ssrf import (
    HostResolver,
    build_ssrf_transport,
    read_bounded_response,
    validate_webhook_url,
    verify_host_addresses_async,
)
from myntos.integrations import vertex

logger = logging.getLogger(__name__)

# Bounded on purpose. The answer is a suggestion the user is going to check
# anyway, and a form that takes half a minute to fill itself in is worse than one
# the user fills in by hand. The read allowance is the generous half of the pair
# because a cold model can take several seconds to produce its first token, while
# a connection that will not open is not going to start working.
_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=5.0)


class LoyndError(Exception):
    """Base class for every reason an answer did not arrive."""

    #: True once this module has already logged the failure at ERROR, so a
    #: caller that catches ``LoyndError`` and degrades gracefully does not have
    #: to guess whether the failure was recorded or log a duplicate.
    logged: bool = False


def _error_detail(error: BaseException) -> str:
    """Short safe cause for logs: status code or exception type, never body or key."""
    if isinstance(error, httpx.HTTPStatusError):
        return f"HTTP {error.response.status_code}"
    return type(error).__name__


def _logged(error: LoyndError) -> LoyndError:
    error.logged = True
    return error


class LoyndNotConfiguredError(LoyndError):
    """No API key. The deployment has opted out of the model entirely."""


class LoyndUnavailableError(LoyndError):
    """Løynd could not be reached, or did not answer as expected."""


class LoyndPaidLevelRefusedError(LoyndUnavailableError):
    """Løynd answered a paid model with a refusal, and the free one may still answer.

    A subclass of "unavailable" because every caller already treats that as
    "no opinion" and fills the form in without the model. Separate so the one
    caller that can do better, a paid level falling back to the free one, can
    tell it apart from a model that is down altogether.
    """


class LoyndPaymentRequiredError(LoyndPaidLevelRefusedError):
    """Løynd refused a paid model because Myntos's own balance there is spent."""


class _CustomBackendFailedError(LoyndUnavailableError):
    """Internal marker: a company's custom AI endpoint failed before yielding content."""


@dataclass(frozen=True)
class CustomEndpointConfig:
    """Resolved OpenAI-compatible target for one level on a company's own AI backend.

    Constructed by :mod:`myntos.domain.ki.backend` from the company's
    ``ki_custom_backend`` row and attached to :class:`Model` so chat, bilag
    reading, invoice drafting, deep analysis and KI-revisor route to the
    company's chosen endpoint transparently without counting against Myntos's
    weekly KI plan quotas.
    """

    chat_url: str
    model: str
    api_key: str | None = None
    extra_headers: dict[str, str] = field(default_factory=dict)
    extra_body: dict[str, Any] = field(default_factory=dict)
    timeout_seconds: float | None = None
    provider: str = "custom"
    # Only Løynd understands ``"search": false``; strict OpenAI-compatible servers
    # reject unknown top-level parameters with HTTP 400.
    send_loynd_no_search: bool = False
    allow_insecure_urls: bool = False
    transport: httpx.AsyncBaseTransport | None = None
    resolver: HostResolver | None = None


def _build_custom_payload(
    *,
    cfg: CustomEndpointConfig,
    level: Level,
    system: str,
    prompt: str,
    max_tokens: int,
    history: Sequence[tuple[str, str]],
    stream_flag: bool,
) -> dict[str, Any]:
    """Assemble the OpenAI-compatible ``/chat/completions`` body for a custom endpoint."""
    payload: dict[str, Any] = {
        "model": cfg.model,
        "messages": _messages(system=system, prompt=prompt, history=history),
        "max_tokens": max_tokens + _REASONING_ROOM[level],
        "temperature": 0,
        "stream": stream_flag,
    }
    if cfg.send_loynd_no_search:
        payload.update(_NEVER_SEARCH)
    if cfg.extra_body:
        if "max_completion_tokens" in cfg.extra_body and "max_tokens" not in cfg.extra_body:
            payload.pop("max_tokens", None)
        for key, value in cfg.extra_body.items():
            if key in {"messages", "stream"}:
                continue
            if value is None:
                # Explicit JSON null lets users strip parameters rejected by a
                # model (e.g. ``{"temperature": null}`` for reasoning models).
                payload.pop(key, None)
            else:
                payload[key] = value
    return payload


def _build_custom_headers(cfg: CustomEndpointConfig) -> dict[str, str]:
    """Assemble HTTP headers for a custom endpoint, preserving Bearer auth unless overridden."""
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    for name, value in cfg.extra_headers.items():
        headers[name] = value
    return headers


@dataclass(frozen=True)
class StreamChunk:
    """One streamed piece from a model completion: visible answer text or reasoning."""

    kind: Literal["content", "reasoning"]
    text: str


_THINK_TAG_PAIRS: tuple[tuple[str, str], ...] = (
    ("<think>", "</think>"),
    ("<thought>", "</thought>"),
)


class _ThinkTagFilter:
    """Split a leading ``<think>…</think>`` or ``<thought>…</thought>`` block into reasoning.

    Most reasoning servers (Løynd, vLLM with reasoning parser, DeepSeek, Vertex)
    emit thinking in a separate ``reasoning_content`` delta field. Self-hosted
    OpenAI-compatible servers and Vertex AI's OpenAI compatibility layer can
    instead wrap thoughts in a leading ``<think>…</think>`` or
    ``<thought>…</thought>`` tag inside ``content``; this filter routes that
    block to ``reasoning`` with zero latency on normal answers.
    """

    def __init__(self) -> None:
        self._state: Literal["start", "thinking", "content"] = "start"
        self._close_tag: str = "</think>"
        self._buf: str = ""

    def feed(self, chunk: StreamChunk) -> list[StreamChunk]:
        if chunk.kind == "reasoning":
            return [chunk]
        if self._state == "content":
            return [chunk]
        self._buf += chunk.text
        out: list[StreamChunk] = []
        if self._state == "start":
            stripped = self._buf.lstrip()
            if not stripped:
                return []
            matched_pair = next(
                (pair for pair in _THINK_TAG_PAIRS if stripped.startswith(pair[0])),
                None,
            )
            if matched_pair is not None:
                open_tag, close_tag = matched_pair
                after = stripped[len(open_tag) :].lstrip("\r\n")
                self._close_tag = close_tag
                self._buf = after
                self._state = "thinking"
            elif any(open_tag.startswith(stripped) for open_tag, _ in _THINK_TAG_PAIRS):
                return []
            else:
                text = self._buf
                self._buf = ""
                self._state = "content"
                return [StreamChunk("content", text)] if text else []
        if self._state == "thinking":
            close_idx = self._buf.find(self._close_tag)
            if close_idx != -1:
                thought = self._buf[:close_idx]
                rest = self._buf[close_idx + len(self._close_tag) :].lstrip("\r\n")
                self._buf = ""
                self._state = "content"
                if thought:
                    out.append(StreamChunk("reasoning", thought))
                if rest:
                    out.append(StreamChunk("content", rest))
                return out
            # Keep the tail that could be a partial closing marker.
            hold = len(self._close_tag) - 1
            if len(self._buf) > hold:
                emit = self._buf[:-hold]
                self._buf = self._buf[-hold:]
                if emit:
                    out.append(StreamChunk("reasoning", emit))
            return out
        return out

    def finish(self) -> list[StreamChunk]:
        if not self._buf:
            return []
        tail = self._buf
        self._buf = ""
        if self._state == "thinking":
            return [StreamChunk("reasoning", tail)]
        return [StreamChunk("content", tail)]


def _split_leading_think_tag(text: str) -> tuple[str, str | None]:
    """Strip a leading ``<think>…</think>`` or ``<thought>…</thought>`` block."""
    stripped = text.lstrip()
    for open_tag, close_tag in _THINK_TAG_PAIRS:
        if not stripped.startswith(open_tag):
            continue
        close_idx = stripped.find(close_tag, len(open_tag))
        if close_idx == -1:
            return text.strip(), None
        thought = stripped[len(open_tag) : close_idx].strip() or None
        rest = stripped[close_idx + len(close_tag) :].strip()
        return rest, thought
    return text.strip(), None


def _extract_message_thinking(body: dict[str, Any]) -> str | None:
    """Read optional reasoning/thinking text from a non-streaming completion body."""
    try:
        message = body["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return None
    if not isinstance(message, dict):
        return None
    for key in ("reasoning_content", "reasoning"):
        val = message.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    extra = message.get("extra_content")
    if isinstance(extra, dict):
        google_extra = extra.get("google")
        if isinstance(google_extra, dict):
            thought = google_extra.get("thought")
            if isinstance(thought, str) and thought.strip():
                return thought.strip()
    return None


def _extract_message_text(body: dict[str, Any]) -> str | None:
    """Read assistant text from an OpenAI-compatible chat completion response."""
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return None
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        if parts:
            return "".join(parts).strip()
    return None


class Level(enum.StrEnum):
    """How much model a question gets: what the person picks beside the text box.

    Four levels, named («Lite», «Medium», «Smart», «Ultra»). Each is
    a *level* and not a hardcoded model on purpose: «Lite», «Medium» and
    «Smart» route to Løynd (``LOYND_MODEL``, ``LOYND_MODEL_MEDIUM``,
    ``LOYND_MODEL_THINKING``), while «Ultra» routes text-only prompts to Google
    Cloud Vertex AI in the EU (``VERTEX_AI_MODEL``) for companies on ``KI Pro``
    or ``KI Ekspert``.
    """

    # Løynd's own model on its own machines. Costs Myntos nothing per token, so
    # it is counted against nothing and every company has it.
    FREE = "free"
    # A larger model, answering directly. Paid: counted against the plan.
    MEDIUM = "medium"
    # The largest Løynd model, which reasons before it answers. Paid.
    THINKING = "thinking"
    # Frontier closed model on Google Cloud Vertex AI in the EU (KI Pro / KI Ekspert).
    ULTRA = "ultra"

    @property
    def is_paid(self) -> bool:
        return self is not Level.FREE


# Room for the monologue. The callers ask for budgets sized to the answer (a
# menu number is 16 tokens), and a reasoning model spends its thinking out of
# the same max_tokens before it writes a word of the answer: asked for 16, it
# thinks for 16 and answers nothing. So the paid levels get this on top, and the
# tokens it actually uses are counted against the plan like any other.
_REASONING_ROOM: dict[Level, int] = {
    Level.FREE: 0,
    Level.MEDIUM: 4096,
    Level.THINKING: 12288,
    Level.ULTRA: 16384,
}

# How long one whole answer may take. The free model was measured (the comment
# on _HTTP_TIMEOUT); the paid ones think first, and thinking for twelve
# thousand tokens takes minutes rather than seconds. A stream is not bound by
# these, because httpx applies a read timeout between chunks and a reasoning
# model streams its monologue as it goes.
_READ_TIMEOUT: dict[Level, float] = {
    Level.FREE: 20.0,
    Level.MEDIUM: 120.0,
    Level.THINKING: 300.0,
    Level.ULTRA: 300.0,
}


_MICRO_NOK = Decimal("0.000001")
_MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class ModelPricing:
    """Live per-million-token pricing for one Løynd model or tier, ex. VAT, in NOK.

    Parsed directly from Løynd's ``GET /v1/models?currency=NOK`` response,
    where ``pricing`` gives net (ex. VAT) NOK prices per 1M tokens.
    """

    input_nok_per_million: Decimal
    output_nok_per_million: Decimal
    free: bool = False

    def cost_nok(self, prompt_tokens: int, completion_tokens: int) -> Decimal:
        """Cost in NOK (ex. VAT) quantized to 6 decimal places (micro-kroner)."""
        if self.free or (prompt_tokens <= 0 and completion_tokens <= 0):
            return Decimal("0.000000")
        prompt = Decimal(max(prompt_tokens, 0))
        completion = Decimal(max(completion_tokens, 0))
        raw = (
            prompt * self.input_nok_per_million + completion * self.output_nok_per_million
        ) / _MILLION
        return raw.quantize(_MICRO_NOK, rounding=ROUND_HALF_UP)


#: Cold-start fallback rates (ex. VAT, NOK per 1M tokens) used only when live
#: pricing from Løynd's ``/v1/models?currency=NOK`` has never been fetched yet.
#: Matches Løynd's published NOK tier prices (medium 1.38/6.44, high 8.625/50.60).
_FALLBACK_PRICING: dict[Level, ModelPricing] = {
    Level.FREE: ModelPricing(Decimal("0"), Decimal("0"), free=True),
    Level.MEDIUM: ModelPricing(Decimal("1.38"), Decimal("6.44")),
    Level.THINKING: ModelPricing(Decimal("8.625"), Decimal("50.60")),
    Level.ULTRA: ModelPricing(Decimal("36.30"), Decimal("181.50")),
}


@dataclass(frozen=True)
class PaidCall:
    """One paid completion answered by Løynd or Vertex AI EU, for NOK cost calculation."""

    level: Level
    model_id: str | None
    prompt_tokens: int
    completion_tokens: int
    cached_prompt_tokens: int = 0


def _extract_tokens(reported: object) -> tuple[int, int]:
    """Read non-negative integer prompt/completion counts from a ``usage`` dict."""
    if not isinstance(reported, dict):
        return 0, 0
    raw_prompt = reported.get("prompt_tokens")
    raw_completion = reported.get("completion_tokens")
    prompt = (
        raw_prompt
        if isinstance(raw_prompt, int) and not isinstance(raw_prompt, bool) and raw_prompt > 0
        else 0
    )
    completion = (
        raw_completion
        if isinstance(raw_completion, int)
        and not isinstance(raw_completion, bool)
        and raw_completion > 0
        else 0
    )
    return prompt, completion


@dataclass
class Usage:
    """Tokens spent, added up across every call that shares one.

    Mutable and passed in, rather than returned, because a reading of a bilag is
    several calls (the category, the fields, a follow-up) made from different
    places, and the plan is charged for the reading. One counter per request,
    read once at the end.
    """

    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, reported: object) -> None:
        """Add one response's ``usage`` object. Anything unreadable adds nothing.

        Nothing rather than an error: an answer that arrived is worth more than
        the count of what it cost, and a provider that stops reporting usage
        should cost Myntos money rather than cost the user their proposal.
        """
        prompt, completion = _extract_tokens(reported)
        self.prompt_tokens += prompt
        self.completion_tokens += completion


def model_name(level: Level) -> str:
    """The model Myntos asks for at ``level``."""
    settings = get_settings()
    if level is Level.MEDIUM:
        return settings.loynd_model_medium
    if level is Level.THINKING:
        return settings.loynd_model_thinking
    if level is Level.ULTRA:
        return vertex.model_name(settings)
    return settings.loynd_model


def _key() -> str | None:
    """The API key, treating a blank one as no key at all.

    ``LOYND_KEY=`` in a ``.env`` is how a deployment says "not this one", and
    reading that as a key would send every uploaded bilag at an endpoint with an
    empty bearer token. It is also what keeps a developer's own key out of the
    test suite.
    """
    secret = get_settings().loynd_key
    if secret is None:
        return None
    value = secret.get_secret_value().strip()
    return value or None


def is_configured() -> bool:
    """Whether this deployment has a key, and so may ask the model anything."""
    return _key() is not None


# Said on every chat request, because Løynd can look things up on the web before
# it answers, and for a caller with a key of its own it does so by default: a
# routing pass reads the conversation, the first 2 000 characters of each
# message, and decides whether to send queries to the search instance beside
# it, which forwards them to the search engines it fronts. For Myntos the
# conversation is a bilag. A seller's name or an order number turned into a
# search query has left the EEA (CLAUDE.md rule 5), and no question asked here
# is one the web can answer. Nothing said either way until 2026-10-17. The
# routing pass is also a generation of its own ahead of every answer, so it cost
# time on every read as well.
_NEVER_SEARCH = {"search": False}


def _messages(
    *, system: str, prompt: str, history: Sequence[tuple[str, str]] = ()
) -> list[dict[str, str]]:
    """The conversation as the chat route takes it.

    ``history`` is the earlier questions and their answers, oldest first, for a
    question that continues a conversation instead of starting one (see
    :mod:`myntos.domain.bilag.followup`). Repeated exactly as they were asked,
    because that is what lets the model server reuse the work it already did on
    them: the bilag at the top of the first question is most of the prompt, and
    a follow-up whose beginning is byte for byte the same pays only for the new
    turn at the end.
    """
    messages = [{"role": "system", "content": system}]
    for asked, answered in history:
        messages.append({"role": "user", "content": asked})
        messages.append({"role": "assistant", "content": answered})
    messages.append({"role": "user", "content": prompt})
    return messages


#: Løynd's response headers naming the concrete model that answered and where
#: it ran (``no-local`` on its own machines in Norway, ``eu`` on the extra
#: capacity). Present on every chat reply.
MODEL_HEADER = "X-Loynd-Model"
LOCATION_HEADER = "X-Loynd-Location"

#: The handle a free-level question is asked on behalf of. :meth:`Model.complete`
#: answers the free level through the module's :func:`complete`, which a test
#: may stand in for and which makes a handle of its own; this is how what that
#: answer said about itself reaches the handle the caller holds.
_ON_BEHALF: ContextVar[Model | None] = ContextVar("loynd_on_behalf", default=None)


@dataclass
class Model:
    """One level of Løynd for one request, and the count of what it used there.

    What a caller holds instead of the module's functions when the person chose
    a level: ``Model(Level.THINKING).complete`` has the same signature as
    :func:`complete`, so it goes wherever an ``ask`` callable goes
    (:mod:`myntos.domain.bilag.classification`, the invoice drafting) and none of
    those modules learns that there is more than one model.

    The level is decided before this is built (:mod:`myntos.domain.ki.service`
    checks the plan); nothing here knows about plans or prices. Two things are
    learnt while it is used, and read by the caller when the request is done:

    - :attr:`usage`, the tokens spent at a paid level. Only those: the free
      level costs Myntos nothing per token and is counted against nothing.
    - :attr:`fell_back`, set when Løynd refused the paid level (a spent balance,
      a busy or missing model, capacity in the EU that is down) and the question
      was asked again at the free one. From then on every question
      on this handle goes to the free level, so one request does not ask a
      refusing model twice.
    """

    level: Level = Level.FREE
    usage: Usage = field(default_factory=Usage)
    #: Paid completions answered on this handle, each tagged with the level and
    #: concrete ``X-Loynd-Model`` so live NOK cost is computed accurately even
    #: if Løynd switches tiers or a later call falls back to ``free``.
    paid_calls: list[PaidCall] = field(default_factory=list)
    fell_back: bool = False
    #: Every token Løynd reported for this handle's answers, the free level
    #: included. Not charged to anybody: the free level costs Myntos GPU time
    #: rather than money, and a background run records it so the operator can
    #: see what reading a company's books took (``ki_run.tokens_total``).
    reported: Usage = field(default_factory=Usage)
    #: ``X-Loynd-Model`` and ``X-Loynd-Location`` of the last answer to
    #: :meth:`complete`: the concrete model behind a tier (``medium`` and
    #: ``high`` are live aliases, so the level alone cannot date an answer) and
    #: where it ran. What KI stores is stamped with them (docs/analyse.md «The
    #: stamp»). None until an answer carried them.
    answered_model: str | None = None
    answered_location: str | None = None
    #: How long one answer may take, in seconds, where the level's own allowance
    #: (``_READ_TIMEOUT``) is too short: a batch of vouchers answered in one go
    #: is a far longer answer than a bilag's few fields. Never shortens it.
    read_timeout: float | None = None
    #: Optional company-configured OpenAI-compatible target for ``self.level``.
    #: When set, completions and streams go to this endpoint instead of Myntos's
    #: built-in Løynd key and never count against Myntos's weekly KI quota.
    custom: CustomEndpointConfig | None = None
    #: Optional custom target configured for ``Level.FREE``. When set, a failed
    #: custom paid level never falls back silently to Myntos's built-in Løynd.
    custom_free: CustomEndpointConfig | None = None
    #: True when a company's custom backend failed and the request fell back to
    #: Myntos's built-in free model (distinct from ``fell_back`` for Løynd plans).
    custom_fell_back: bool = False
    #: Reasoning/thinking trace returned by the last completion on this handle,
    #: when the model emitted ``reasoning_content`` / ``<think>…</think>``.
    last_thinking: str | None = None

    def _record_thinking(self, text: str | None) -> None:
        cleaned = text.strip() if isinstance(text, str) and text.strip() else None
        asking = _ON_BEHALF.get()
        for handle in (self,) if asking is None or asking is self else (self, asking):
            handle.last_thinking = cleaned

    def _refused(self) -> None:
        self.level = Level.FREE
        self.fell_back = True

    def _custom_refused(self) -> None:
        self.level = Level.FREE
        self.custom = None
        self.custom_fell_back = True

    def _can_fallback_to_builtin_free(self) -> bool:
        """Whether a failed custom paid call may fall back to built-in Løynd ``free``."""
        return self.level.is_paid and self.custom_free is None and is_configured()

    def _heard(self, response: httpx.Response) -> None:
        """Keep who answered, on this handle and the one asking."""
        raw_model = (response.headers.get(MODEL_HEADER) or "").strip()
        raw_location = (response.headers.get(LOCATION_HEADER) or "").strip()
        model_val = raw_model[:80] if raw_model else None
        location_val = raw_location[:12] if raw_location else None
        asking = _ON_BEHALF.get()
        for handle in (self,) if asking is None or asking is self else (self, asking):
            handle.answered_model = model_val
            handle.answered_location = location_val

    def _heard_custom(
        self,
        cfg: CustomEndpointConfig,
        response: httpx.Response,
        *,
        body_model: object = None,
    ) -> None:
        resolved_model = (
            (response.headers.get(MODEL_HEADER) or "").strip()
            or (body_model.strip() if isinstance(body_model, str) and body_model.strip() else None)
            or cfg.model
        )[:80]
        resolved_location = (
            (response.headers.get(LOCATION_HEADER) or "").strip()
            or ("loynd-custom" if cfg.provider == "loynd" else "custom")
        )[:12]
        asking = _ON_BEHALF.get()
        for handle in (self,) if asking is None or asking is self else (self, asking):
            handle.answered_model = resolved_model
            handle.answered_location = resolved_location

    def _count_custom(self, reported: object) -> None:
        """Record internal token telemetry for a custom call without billing Myntos quota."""
        asking = _ON_BEHALF.get()
        for handle in (self,) if asking is None or asking is self else (self, asking):
            handle.reported.add(reported)

    def _heard_vertex(self, *, body_model: object = None) -> None:
        resolved_model = (
            body_model if isinstance(body_model, str) and body_model.strip() else None
        ) or vertex.model_name()
        resolved_location = f"vertex-{vertex.location()}"
        asking = _ON_BEHALF.get()
        for handle in (self,) if asking is None or asking is self else (self, asking):
            handle.answered_model = resolved_model
            handle.answered_location = resolved_location

    def _count_vertex(self, reported: object) -> None:
        prompt, cached, output = vertex.extract_usage(reported)
        if prompt <= 0 and output <= 0:
            return
        self.usage.prompt_tokens += prompt
        self.usage.completion_tokens += output
        self.paid_calls.append(
            PaidCall(
                level=Level.ULTRA,
                model_id=self.answered_model,
                prompt_tokens=prompt,
                completion_tokens=output,
                cached_prompt_tokens=cached,
            )
        )
        asking = _ON_BEHALF.get()
        for handle in (self,) if asking is None or asking is self else (self, asking):
            handle.reported.prompt_tokens += prompt
            handle.reported.completion_tokens += output

    async def complete(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> str:
        """One completion, as plain text, at this handle's level.

        The free level goes through the module's :func:`complete`, looked up when
        it is called, so the free path is the one it always was, and whatever
        stands in for it (a test's fake model) stands in for this too.
        """
        self._record_thinking(None)
        if self.custom is not None:
            try:
                return await self._complete_custom(
                    self.custom,
                    system=system,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    history=history,
                )
            except _CustomBackendFailedError:
                if not self._can_fallback_to_builtin_free():
                    raise
                self._custom_refused()
        elif self.level is Level.ULTRA:
            try:
                return await self._complete_vertex(
                    system=system, prompt=prompt, max_tokens=max_tokens, history=history
                )
            except LoyndPaidLevelRefusedError:
                self._refused()
        elif self.level.is_paid:
            try:
                return await self._complete(
                    system=system, prompt=prompt, max_tokens=max_tokens, history=history
                )
            except LoyndPaidLevelRefusedError:
                self._refused()
        # The module's complete() answers on a handle of its own; this lets it
        # tell this one who answered, what it reported and how long to wait.
        token = _ON_BEHALF.set(self)
        try:
            if history:
                return await complete(
                    system=system, prompt=prompt, max_tokens=max_tokens, history=history
                )
            # Called exactly as callers called it before there were levels,
            # without a history it does not have.
            return await complete(system=system, prompt=prompt, max_tokens=max_tokens)
        finally:
            _ON_BEHALF.reset(token)

    async def stream(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> AsyncIterator[str]:
        """:meth:`complete`, in pieces, falling back the same way.

        A refusal arrives as the status line, before the first piece, so asking
        again at the free level never repeats text the caller already has.
        """
        if self.custom is not None:
            started = False
            try:
                async for piece in self._stream_custom(
                    self.custom,
                    system=system,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    history=history,
                ):
                    started = True
                    yield piece
                return
            except _CustomBackendFailedError:
                if started or not self._can_fallback_to_builtin_free():
                    raise
                self._custom_refused()
        elif self.level is Level.ULTRA:
            started = False
            try:
                async for piece in self._stream_vertex(
                    system=system, prompt=prompt, max_tokens=max_tokens, history=history
                ):
                    started = True
                    yield piece
                return
            except LoyndPaidLevelRefusedError:
                if started:
                    raise
                self._refused()
        elif self.level.is_paid:
            started = False
            try:
                async for piece in self._stream(
                    system=system, prompt=prompt, max_tokens=max_tokens, history=history
                ):
                    started = True
                    yield piece
                return
            except LoyndPaidLevelRefusedError:
                if started:
                    raise
                self._refused()
        # The module's stream, by name, for the reason given in complete().
        token = _ON_BEHALF.set(self)
        try:
            if history:
                async for piece in stream(
                    system=system, prompt=prompt, max_tokens=max_tokens, history=history
                ):
                    yield piece
            else:
                async for piece in stream(system=system, prompt=prompt, max_tokens=max_tokens):
                    yield piece
        finally:
            _ON_BEHALF.reset(token)

    async def stream_events(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> AsyncIterator[StreamChunk]:
        """Stream both reasoning/thinking chunks and visible answer chunks.

        Mirrors :meth:`stream` and its refusal fallback semantics, while also
        surfacing ``reasoning_content`` / ``reasoning`` / ``<think>…</think>``
        chunks so interactive chat and front-page surfaces can display a live
        collapsible thinking view without leaking thoughts into ledger fields.
        """
        self._record_thinking(None)
        if self.custom is not None:
            started = False
            try:
                async for chunk in self._stream_custom_events(
                    self.custom,
                    system=system,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    history=history,
                ):
                    started = True
                    yield chunk
                return
            except _CustomBackendFailedError:
                if started or not self._can_fallback_to_builtin_free():
                    raise
                self._custom_refused()
        elif self.level is Level.ULTRA:
            started = False
            try:
                async for chunk in self._stream_vertex_events(
                    system=system, prompt=prompt, max_tokens=max_tokens, history=history
                ):
                    started = True
                    yield chunk
                return
            except LoyndPaidLevelRefusedError:
                if started:
                    raise
                self._refused()
        elif self.level.is_paid:
            started = False
            try:
                async for chunk in self._stream_events(
                    system=system, prompt=prompt, max_tokens=max_tokens, history=history
                ):
                    started = True
                    yield chunk
                return
            except LoyndPaidLevelRefusedError:
                if started:
                    raise
                self._refused()
        token = _ON_BEHALF.set(self)
        try:
            if history:
                async for chunk in stream_events(
                    system=system, prompt=prompt, max_tokens=max_tokens, history=history
                ):
                    yield chunk
            else:
                async for chunk in stream_events(
                    system=system, prompt=prompt, max_tokens=max_tokens
                ):
                    yield chunk
        finally:
            _ON_BEHALF.reset(token)

    def _count(self, reported: object) -> None:
        if self.level.is_paid:
            self.usage.add(reported)
            prompt, completion = _extract_tokens(reported)
            if prompt > 0 or completion > 0:
                self.paid_calls.append(
                    PaidCall(
                        level=self.level,
                        model_id=self.answered_model,
                        prompt_tokens=prompt,
                        completion_tokens=completion,
                    )
                )
        asking = _ON_BEHALF.get()
        for handle in (self,) if asking is None or asking is self else (self, asking):
            handle.reported.add(reported)

    async def cost_nok(self) -> Decimal:
        """Total live NOK cost (ex. VAT) of paid calls made on this handle."""
        return await cost_nok_for_calls(self.paid_calls)

    async def _complete(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> str:
        """One completion, as plain text.

        ``temperature=0`` because the caller is asking a question with a right
        answer, not generating prose: the same document should classify the same
        way today and tomorrow, and a user who re-uploads a file expects the same
        proposal.
        """
        key = _key()
        if key is None:
            raise LoyndNotConfiguredError("Løynd er ikke konfigurert")

        payload: dict[str, Any] = {
            "model": model_name(self.level),
            "messages": _messages(system=system, prompt=prompt, history=history),
            "max_tokens": max_tokens + _REASONING_ROOM[self.level],
            "temperature": 0,
            "stream": False,
            **_NEVER_SEARCH,
        }
        asking = _ON_BEHALF.get()
        read = self.read_timeout or (asking.read_timeout if asking is not None else None)
        timeout = httpx.Timeout(max(read or 0.0, _READ_TIMEOUT[self.level]), connect=5.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    f"{settings_base_url()}/v1/chat/completions",
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                    },
                )
                _refuse_paid_level(response, self.level)
                response.raise_for_status()
                body: dict[str, Any] = response.json()
        except (httpx.HTTPError, ValueError) as error:
            # Includes a non-2xx status, a timeout and a body that is not JSON.
            # Logged at ERROR without the prompt (the prompt is the user's bilag)
            # so Løynd outages always land in the journal and on /drift/.
            logger.error(
                "Løynd did not answer %s (%s): %s",
                model_name(self.level),
                self.level.value,
                _error_detail(error),
                exc_info=error,
            )
            raise _logged(LoyndUnavailableError("fikk ikke svar fra Løynd")) from error

        # Read headers before counting usage so PaidCall carries X-Loynd-Model.
        self._heard(response)
        if isinstance(body, dict):
            self._count(body.get("usage"))
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            logger.error(
                "Løynd returned an unexpected chat response for %s (%s)",
                model_name(self.level),
                self.level.value,
                exc_info=error,
            )
            raise _logged(LoyndUnavailableError("uventet svarformat fra Løynd")) from error
        if not isinstance(content, str):
            logger.error(
                "Løynd returned a non-text chat response for %s (%s)",
                model_name(self.level),
                self.level.value,
            )
            raise _logged(LoyndUnavailableError("uventet svarformat fra Løynd"))
        cleaned, inline_thought = _split_leading_think_tag(content)
        self._record_thinking(_extract_message_thinking(body) or inline_thought)
        return cleaned

    async def _stream_events(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> AsyncIterator[StreamChunk]:
        """Stream reasoning and content chunks from Løynd's chat completions endpoint."""
        key = _key()
        if key is None:
            raise LoyndNotConfiguredError("Løynd er ikke konfigurert")

        payload: dict[str, Any] = {
            "model": model_name(self.level),
            "messages": _messages(system=system, prompt=prompt, history=history),
            "max_tokens": max_tokens + _REASONING_ROOM[self.level],
            "temperature": 0,
            "stream": True,
            **_NEVER_SEARCH,
        }
        think_filter = _ThinkTagFilter()
        try:
            async with (
                httpx.AsyncClient(timeout=_stream_timeout(self.level)) as client,
                client.stream(
                    "POST",
                    f"{settings_base_url()}/v1/chat/completions",
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                    },
                ) as response,
            ):
                _refuse_paid_level(response, self.level)
                response.raise_for_status()
                self._heard(response)
                async for line in response.aiter_lines():
                    for event in _delta_events(line, count=self._count):
                        for filtered in think_filter.feed(event):
                            yield filtered
                for filtered in think_filter.finish():
                    yield filtered
        except (httpx.HTTPError, ValueError) as error:
            logger.error(
                "Løynd stream did not finish for %s (%s): %s",
                model_name(self.level),
                self.level.value,
                _error_detail(error),
                exc_info=error,
            )
            raise _logged(LoyndUnavailableError("fikk ikke svar fra Løynd")) from error

    async def _stream(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> AsyncIterator[str]:
        """The same completion as :meth:`complete`, in pieces, as they are produced.

        Yields the text of each content delta (omitting reasoning). Nothing else
        about the answer changes: ``temperature=0``, the same model, the same
        prompt, so a caller that concatenates every piece has exactly what
        :meth:`complete` would have returned.
        """
        async for chunk in self._stream_events(
            system=system, prompt=prompt, max_tokens=max_tokens, history=history
        ):
            if chunk.kind == "content":
                yield chunk.text

    async def _complete_custom(
        self,
        cfg: CustomEndpointConfig,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> str:
        """One completion against a company-configured OpenAI-compatible endpoint."""
        try:
            validate_webhook_url(cfg.chat_url, allow_insecure=cfg.allow_insecure_urls)
            if cfg.resolver is not None and cfg.transport is not None:
                await verify_host_addresses_async(
                    cfg.chat_url,
                    allow_insecure=cfg.allow_insecure_urls,
                    resolver=cfg.resolver,
                )
        except InvalidWebhookUrlError as error:
            logger.warning("Blocked custom KI backend request (%s): ssrf_blocked", self.level.value)
            raise _logged(
                _CustomBackendFailedError("den egne KI-adressen ble blokkert av sikkerhetssjekken")
            ) from error

        payload = _build_custom_payload(
            cfg=cfg,
            level=self.level,
            system=system,
            prompt=prompt,
            max_tokens=max_tokens,
            history=history,
            stream_flag=False,
        )
        headers = _build_custom_headers(cfg)
        asking = _ON_BEHALF.get()
        read = self.read_timeout or (asking.read_timeout if asking is not None else None)
        base_timeout = (
            float(cfg.timeout_seconds)
            if cfg.timeout_seconds is not None
            else _READ_TIMEOUT[self.level]
        )
        timeout = httpx.Timeout(max(read or 0.0, base_timeout), connect=5.0)
        effective_transport = (
            cfg.transport
            if cfg.transport is not None
            else build_ssrf_transport(
                allow_insecure=cfg.allow_insecure_urls,
                resolver=cfg.resolver,
            )
        )

        try:
            async with (
                httpx.AsyncClient(
                    timeout=timeout,
                    follow_redirects=False,
                    transport=effective_transport,
                    trust_env=False,
                ) as client,
                client.stream("POST", cfg.chat_url, json=payload, headers=headers) as response,
            ):
                if 300 <= response.status_code < 400:
                    logger.warning(
                        "Custom KI backend redirected request (%s): HTTP %d",
                        self.level.value,
                        response.status_code,
                    )
                    raise _logged(
                        _CustomBackendFailedError(
                            "den egne KI-serveren forsøkte å videresende forespørselen"
                        )
                    )
                response.raise_for_status()
                raw_body = await read_bounded_response(response, max_bytes=4 * 1024 * 1024)
                body: dict[str, Any] = json.loads(raw_body)
        except InvalidWebhookUrlError as error:
            logger.warning("Blocked custom KI backend request (%s): ssrf_blocked", self.level.value)
            raise _logged(
                _CustomBackendFailedError("den egne KI-adressen ble blokkert av sikkerhetssjekken")
            ) from error
        except _CustomBackendFailedError:
            raise
        except (httpx.HTTPError, ValueError) as error:
            # Warning rather than error: an outage on a customer's own endpoint
            # is not a Myntos server failure and should not crowd /drift/.
            logger.warning(
                "Custom KI backend did not answer (%s): %s",
                self.level.value,
                _error_detail(error),
            )
            raise _logged(
                _CustomBackendFailedError("fikk ikke svar fra den egne KI-modellen")
            ) from error

        if not isinstance(body, dict):
            logger.warning("Custom KI backend returned non-object JSON (%s)", self.level.value)
            raise _logged(_CustomBackendFailedError("uventet svarformat fra den egne KI-modellen"))
        self._heard_custom(cfg, response, body_model=body.get("model"))
        self._count_custom(body.get("usage"))
        content = _extract_message_text(body)
        if content is None:
            logger.warning(
                "Custom KI backend returned unexpected chat response (%s)", self.level.value
            )
            raise _logged(_CustomBackendFailedError("uventet svarformat fra den egne KI-modellen"))
        cleaned, inline_thought = _split_leading_think_tag(content)
        self._record_thinking(_extract_message_thinking(body) or inline_thought)
        return cleaned

    async def _stream_custom_events(
        self,
        cfg: CustomEndpointConfig,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> AsyncIterator[StreamChunk]:
        """Stream reasoning and content chunks from a company-configured OpenAI endpoint."""
        try:
            validate_webhook_url(cfg.chat_url, allow_insecure=cfg.allow_insecure_urls)
            if cfg.resolver is not None and cfg.transport is not None:
                await verify_host_addresses_async(
                    cfg.chat_url,
                    allow_insecure=cfg.allow_insecure_urls,
                    resolver=cfg.resolver,
                )
        except InvalidWebhookUrlError as error:
            logger.warning("Blocked custom KI backend stream (%s): ssrf_blocked", self.level.value)
            raise _logged(
                _CustomBackendFailedError("den egne KI-adressen ble blokkert av sikkerhetssjekken")
            ) from error

        payload = _build_custom_payload(
            cfg=cfg,
            level=self.level,
            system=system,
            prompt=prompt,
            max_tokens=max_tokens,
            history=history,
            stream_flag=True,
        )
        headers = _build_custom_headers(cfg)
        stream_timeout = (
            httpx.Timeout(float(cfg.timeout_seconds), connect=5.0)
            if cfg.timeout_seconds is not None
            else _stream_timeout(self.level)
        )
        effective_transport = (
            cfg.transport
            if cfg.transport is not None
            else build_ssrf_transport(
                allow_insecure=cfg.allow_insecure_urls,
                resolver=cfg.resolver,
            )
        )
        max_stream_bytes = 4 * 1024 * 1024
        max_line_bytes = 256 * 1024
        think_filter = _ThinkTagFilter()

        try:
            async with (
                httpx.AsyncClient(
                    timeout=stream_timeout,
                    follow_redirects=False,
                    transport=effective_transport,
                    trust_env=False,
                ) as client,
                client.stream("POST", cfg.chat_url, json=payload, headers=headers) as response,
            ):
                if 300 <= response.status_code < 400:
                    logger.warning(
                        "Custom KI backend redirected stream (%s): HTTP %d",
                        self.level.value,
                        response.status_code,
                    )
                    raise _logged(
                        _CustomBackendFailedError(
                            "den egne KI-serveren forsøkte å videresende forespørselen"
                        )
                    )
                response.raise_for_status()
                self._heard_custom(cfg, response)
                # Iterate raw bytes with explicit total and per-line byte caps so
                # a malicious endpoint cannot OOM the worker with a newline-free stream.
                total_received = 0
                buf = bytearray()
                async for chunk in response.aiter_bytes():
                    if not chunk:
                        continue
                    total_received += len(chunk)
                    if total_received > max_stream_bytes:
                        raise ValueError("custom stream exceeded byte limit")
                    buf.extend(chunk)
                    while True:
                        nl = buf.find(b"\n")
                        if nl == -1:
                            if len(buf) > max_line_bytes:
                                raise ValueError("custom stream line exceeded byte limit")
                            break
                        raw_line = bytes(buf[:nl]).rstrip(b"\r")
                        del buf[: nl + 1]
                        if len(raw_line) > max_line_bytes:
                            raise ValueError("custom stream line exceeded byte limit")
                        for event in _delta_events(
                            raw_line.decode("utf-8", errors="replace"),
                            count=self._count_custom,
                            provider="custom",
                        ):
                            for filtered in think_filter.feed(event):
                                yield filtered
                if buf:
                    if len(buf) > max_line_bytes:
                        raise ValueError("custom stream line exceeded byte limit")
                    for event in _delta_events(
                        bytes(buf).rstrip(b"\r").decode("utf-8", errors="replace"),
                        count=self._count_custom,
                        provider="custom",
                    ):
                        for filtered in think_filter.feed(event):
                            yield filtered
                for filtered in think_filter.finish():
                    yield filtered
        except InvalidWebhookUrlError as error:
            logger.warning("Blocked custom KI backend stream (%s): ssrf_blocked", self.level.value)
            raise _logged(
                _CustomBackendFailedError("den egne KI-adressen ble blokkert av sikkerhetssjekken")
            ) from error
        except _CustomBackendFailedError:
            raise
        except LoyndUnavailableError:
            # Propagated from _delta_events when the stream emits an error frame.
            raise
        except (httpx.HTTPError, ValueError) as error:
            logger.warning(
                "Custom KI backend stream did not finish (%s): %s",
                self.level.value,
                _error_detail(error),
            )
            raise _logged(
                _CustomBackendFailedError("fikk ikke svar fra den egne KI-modellen")
            ) from error

    async def _stream_custom(
        self,
        cfg: CustomEndpointConfig,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> AsyncIterator[str]:
        """Streaming completion against a company-configured OpenAI-compatible endpoint."""
        async for chunk in self._stream_custom_events(
            cfg, system=system, prompt=prompt, max_tokens=max_tokens, history=history
        ):
            if chunk.kind == "content":
                yield chunk.text

    async def _complete_vertex(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> str:
        """One completion against Google Cloud Vertex AI in the EU (``Level.ULTRA``)."""
        if not vertex.is_configured():
            logger.error(
                "Ultra (Vertex AI EU) completion requested but Vertex AI EU is not configured"
            )
            raise _logged(LoyndPaidLevelRefusedError("Ultra (Vertex AI EU) er ikke konfigurert"))
        try:
            url = vertex.endpoint_url()
            headers = vertex.auth_headers()
        except ValueError as error:
            logger.error("Vertex AI EU misconfigured: %s", _error_detail(error), exc_info=error)
            raise _logged(
                LoyndPaidLevelRefusedError("Ultra (Vertex AI EU) er feilkonfigurert")
            ) from error

        payload = vertex.build_payload(
            messages=_messages(system=system, prompt=prompt, history=history),
            max_tokens=max_tokens + _REASONING_ROOM[Level.ULTRA],
            stream=False,
        )
        asking = _ON_BEHALF.get()
        read = self.read_timeout or (asking.read_timeout if asking is not None else None)
        timeout = httpx.Timeout(max(read or 0.0, _READ_TIMEOUT[Level.ULTRA]), connect=5.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, json=payload, headers=headers)
                _refuse_vertex_level(response)
                response.raise_for_status()
                body: dict[str, Any] = response.json()
        except LoyndPaidLevelRefusedError:
            raise
        except (httpx.HTTPError, ValueError) as error:
            logger.error(
                "Vertex AI EU did not answer %s: %s",
                vertex.model_name(),
                _error_detail(error),
                exc_info=error,
            )
            raise _logged(LoyndUnavailableError("fikk ikke svar fra Ultra-modellen")) from error

        if not isinstance(body, dict):
            logger.error("Vertex AI EU returned non-object JSON for %s", vertex.model_name())
            raise _logged(LoyndUnavailableError("uventet svarformat fra Ultra-modellen"))
        self._heard_vertex(body_model=body.get("model"))
        self._count_vertex(body.get("usage"))
        content = _extract_message_text(body)
        if content is None:
            logger.error(
                "Vertex AI EU returned an unexpected chat response for %s",
                vertex.model_name(),
            )
            raise _logged(LoyndUnavailableError("uventet svarformat fra Ultra-modellen"))
        cleaned, inline_thought = _split_leading_think_tag(content)
        self._record_thinking(_extract_message_thinking(body) or inline_thought)
        return cleaned

    async def _stream_vertex_events(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> AsyncIterator[StreamChunk]:
        """Stream reasoning and content chunks from Google Cloud Vertex AI in the EU."""
        if not vertex.is_configured():
            logger.error(
                "Ultra (Vertex AI EU) completion requested but Vertex AI EU is not configured"
            )
            raise _logged(LoyndPaidLevelRefusedError("Ultra (Vertex AI EU) er ikke konfigurert"))
        try:
            url = vertex.endpoint_url()
            headers = vertex.auth_headers()
        except ValueError as error:
            logger.error("Vertex AI EU misconfigured: %s", _error_detail(error), exc_info=error)
            raise _logged(
                LoyndPaidLevelRefusedError("Ultra (Vertex AI EU) er feilkonfigurert")
            ) from error

        messages = _messages(system=system, prompt=prompt, history=history)
        budget = max_tokens + _REASONING_ROOM[Level.ULTRA]
        payload = vertex.build_payload(
            messages=messages,
            max_tokens=budget,
            stream=True,
            include_thoughts=True,
        )
        latest_usage: object = None
        think_filter = _ThinkTagFilter()

        def _capture_usage(reported: object) -> None:
            nonlocal latest_usage
            if isinstance(reported, dict):
                latest_usage = reported

        try:
            async with httpx.AsyncClient(timeout=_stream_timeout(Level.ULTRA)) as client:
                attempts = [payload]
                if "extra_body" in payload:
                    attempts.append(
                        vertex.build_payload(
                            messages=messages,
                            max_tokens=budget,
                            stream=True,
                            include_thoughts=False,
                        )
                    )
                for idx, attempt_payload in enumerate(attempts):
                    async with client.stream(
                        "POST", url, json=attempt_payload, headers=headers
                    ) as response:
                        if (
                            response.status_code == httpx.codes.BAD_REQUEST
                            and idx == 0
                            and len(attempts) > 1
                        ):
                            logger.warning(
                                "Vertex AI EU rejected include_thoughts on %s with HTTP 400; "
                                "retrying with standard reasoning_effort payload",
                                vertex.model_name(),
                            )
                            continue
                        _refuse_vertex_level(response)
                        response.raise_for_status()
                        self._heard_vertex()
                        async for line in response.aiter_lines():
                            for event in _delta_events(
                                line, count=_capture_usage, provider="vertex"
                            ):
                                for filtered in think_filter.feed(event):
                                    yield filtered
                        for filtered in think_filter.finish():
                            yield filtered
                        break
        except LoyndPaidLevelRefusedError:
            raise
        except LoyndUnavailableError:
            raise
        except (httpx.HTTPError, ValueError) as error:
            logger.error(
                "Vertex AI EU stream did not finish for %s: %s",
                vertex.model_name(),
                _error_detail(error),
                exc_info=error,
            )
            raise _logged(LoyndUnavailableError("fikk ikke svar fra Ultra-modellen")) from error
        finally:
            if latest_usage is not None:
                self._count_vertex(latest_usage)

    async def _stream_vertex(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 16,
        history: Sequence[tuple[str, str]] = (),
    ) -> AsyncIterator[str]:
        """Streaming completion against Google Cloud Vertex AI in the EU (``Level.ULTRA``)."""
        async for chunk in self._stream_vertex_events(
            system=system, prompt=prompt, max_tokens=max_tokens, history=history
        ):
            if chunk.kind == "content":
                yield chunk.text


_VERTEX_REFUSALS = frozenset({401, 402, 403, 404, 429})


def _refuse_vertex_level(response: httpx.Response) -> None:
    """Raise a recoverable refusal when Vertex AI rejects or throttles an ``ultra`` call."""
    status = response.status_code
    if status in _VERTEX_REFUSALS or status >= 500:
        logger.error("Vertex AI EU refused %s with HTTP %d", vertex.model_name(), status)
        raise _logged(LoyndPaidLevelRefusedError("Ultra-modellen svarte ikke akkurat nå"))


#: Refusals of a paid model that say nothing about the free one, which runs on
#: Løynd's own machines in Norway: 403 when the key is one Løynd keeps in Norway
#: (the paid models may run in the EU), 404 when a model name in .env is not one
#: Løynd has, 429 when the paid model is busy, and 5xx when the extra capacity in
#: the EU is down. A timeout is not among them: asking again after waiting out a
#: paid model's long timeout would double a wait the person is already in.
_PAID_LEVEL_REFUSALS = frozenset({403, 404, 429})


def _refuse_paid_level(response: httpx.Response, level: Level) -> None:
    """Raise the refusals a paid level can recover from, before the generic one.

    402 is Løynd saying Myntos's own balance there is spent (or, for a key with a
    token limit, that the limit is reached). The others are in
    ``_PAID_LEVEL_REFUSALS``. None is the company's fault, and the free level
    still answers: :class:`Model` asks it instead, and the answer says so.
    """
    status = response.status_code
    if status == httpx.codes.PAYMENT_REQUIRED:
        logger.error(
            "Løynd refused paid model %s: Myntos's balance there is spent", model_name(level)
        )
        raise _logged(LoyndPaymentRequiredError("Løynd krever påfyll for denne modellen"))
    if level.is_paid and (status in _PAID_LEVEL_REFUSALS or status >= 500):
        logger.error("Løynd refused paid model %s with HTTP %d", model_name(level), status)
        raise _logged(LoyndPaidLevelRefusedError("Løynd svarte ikke med den betalte modellen"))


async def complete(
    *,
    system: str,
    prompt: str,
    max_tokens: int = 16,
    history: Sequence[tuple[str, str]] = (),
) -> str:
    """:meth:`Model.complete` at the free level, counted against nothing.

    Kept as a function because it is what every caller passed as ``ask`` before
    there were levels, and the free level is still what a company without a plan
    gets.
    """
    return await Model()._complete(
        system=system, prompt=prompt, max_tokens=max_tokens, history=history
    )


# Looking at an image is nearly free; writing the answer out is what costs.
# Measured on the deployment: 0.19 s to encode a screenshot and prefill its
# 3 144 tokens, then 12 to 15 tokens a second. A question answered with a name
# is therefore a few seconds, where transcribing the same page is twenty.
_LOOK_TIMEOUT = httpx.Timeout(60.0, connect=5.0)


async def ask_about_image(
    content: bytes,
    *,
    content_type: str,
    question: str,
    max_tokens: int = 24,
) -> str:
    """Put one question to the vision model about one image.

    Separate from :func:`extract_file`, which asks for the page as text. This
    asks for something the text does not contain and the pixels do. The case it
    exists for is the counterparty of a webshop purchase: nine screenshots of an
    AliExpress order name two shops and never AliExpress, because an app does
    not print its own name where a letterhead would be. It draws its logo there
    instead, and a model looking at the picture answers "AliExpress" while a
    model reading the transcription cannot.

    The image goes as a ``data:`` URI, never a URL. Løynd does not fetch http(s)
    for a document, and neither does anything here: a bilag reaches the model as
    bytes we already hold, or not at all.
    """
    settings = get_settings()
    key = _key()
    if key is None:
        raise LoyndNotConfiguredError("Løynd er ikke konfigurert")
    if content_type not in IMAGE_CONTENT_TYPES:
        raise LoyndUnavailableError("bare bilder kan beskrives")
    if len(content) > MAX_UPLOAD_BYTES:
        raise LoyndUnavailableError("filen er for stor for Løynd")

    encoded = base64.b64encode(content).decode("ascii")
    payload: dict[str, Any] = {
        "model": settings.loynd_model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": question},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{content_type};base64,{encoded}"},
                    },
                ],
            }
        ],
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": False,
        **_NEVER_SEARCH,
    }
    try:
        async with httpx.AsyncClient(timeout=_LOOK_TIMEOUT) as client:
            response = await client.post(
                f"{settings_base_url()}/v1/chat/completions",
                json=payload,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
            )
            response.raise_for_status()
            body: dict[str, Any] = response.json()
    except (httpx.HTTPError, ValueError) as error:
        # Logged at ERROR without the question and without the image: both are the bilag.
        logger.error(
            "Løynd did not answer about an image: %s", _error_detail(error), exc_info=error
        )
        raise _logged(LoyndUnavailableError("fikk ikke svar fra Løynd")) from error

    try:
        answer = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        logger.error("Løynd returned an unexpected image response", exc_info=error)
        raise _logged(LoyndUnavailableError("uventet svarformat fra Løynd")) from error
    if not isinstance(answer, str):
        logger.error("Løynd returned a non-text image response")
        raise _logged(LoyndUnavailableError("uventet svarformat fra Løynd"))
    return answer.strip()


# The stream's own allowance. Longer than _HTTP_TIMEOUT because httpx applies a
# read timeout between *chunks*, not to the whole response: a stream that keeps
# producing tokens never trips it, while one that has genuinely stopped does.
_STREAM_TIMEOUT = httpx.Timeout(30.0, connect=5.0)


def _stream_timeout(level: Level) -> httpx.Timeout:
    """The gap a stream may go quiet for, at ``level``.

    The paid levels run on shared capacity in the EU, where a request can wait in
    a queue before its first token, and the free model on Løynd's own cards does
    not. Thirty seconds of silence from those is a dead stream; from these it can
    be a busy hour (and ``ultra`` thinks before emitting its first visible token).
    """
    if level is Level.FREE:
        return _STREAM_TIMEOUT
    if level is Level.ULTRA:
        return httpx.Timeout(120.0, connect=5.0)
    return httpx.Timeout(90.0, connect=5.0)


async def stream(
    *,
    system: str,
    prompt: str,
    max_tokens: int = 16,
    history: Sequence[tuple[str, str]] = (),
) -> AsyncIterator[str]:
    """:meth:`Model.stream` at the free level. See :func:`complete` for why."""
    async for piece in Model()._stream(
        system=system, prompt=prompt, max_tokens=max_tokens, history=history
    ):
        yield piece


async def stream_events(
    *,
    system: str,
    prompt: str,
    max_tokens: int = 16,
    history: Sequence[tuple[str, str]] = (),
) -> AsyncIterator[StreamChunk]:
    """:meth:`Model.stream_events` at the free level."""
    async for chunk in Model()._stream_events(
        system=system, prompt=prompt, max_tokens=max_tokens, history=history
    ):
        yield chunk


def _delta_events(
    line: str,
    *,
    count: Callable[[object], None] | None = None,
    provider: str = "loynd",
) -> list[StreamChunk]:
    """Extract reasoning and visible answer chunks from one SSE line.

    Reads ``reasoning_content`` (Løynd, vLLM, DeepSeek, Vertex MaaS),
    ``reasoning`` (Ollama, llama.cpp), and ``extra_content.google.thought``
    (Vertex Gemini thought summaries) into ``StreamChunk("reasoning", ...)``
    while keeping visible answer deltas in ``StreamChunk("content", ...)``.
    """
    if not line.startswith("data:"):
        return []
    body = line[len("data:") :].strip()
    if not body or body == "[DONE]":
        return []
    try:
        frame = json.loads(body)
    except ValueError as error:
        # A frame we cannot read is not a reason to abandon the ones we can.
        if provider == "custom":
            logger.warning("Custom KI backend emitted an unreadable SSE JSON frame")
        else:
            logger.error(
                "%s emitted an unreadable SSE JSON frame",
                "Vertex AI EU" if provider == "vertex" else "Løynd",
                exc_info=error,
            )
        return []
    if not isinstance(frame, dict):
        return []
    if "error" in frame:
        if provider == "custom":
            logger.warning("Custom KI backend aborted the stream with an error frame")
            raise _logged(_CustomBackendFailedError("den egne KI-modellen avbrøt svaret"))
        if provider == "vertex":
            logger.error("Vertex AI EU aborted the stream with an error frame")
            raise _logged(LoyndUnavailableError("Ultra-modellen avbrøt svaret"))
        logger.error("Løynd aborted the stream with an error frame")
        raise _logged(LoyndUnavailableError("Løynd avbrøt svaret"))
    if count is not None and "usage" in frame:
        count(frame.get("usage"))
    choices = frame.get("choices")
    if not isinstance(choices, list) or not choices:
        return []
    first = choices[0]
    if not isinstance(first, dict):
        return []
    delta = first.get("delta")
    if not isinstance(delta, dict):
        return []

    events: list[StreamChunk] = []
    for key in ("reasoning_content", "reasoning"):
        piece = delta.get(key)
        if isinstance(piece, str) and piece:
            events.append(StreamChunk("reasoning", piece))
            break

    content_is_thought = False
    extra = delta.get("extra_content")
    if isinstance(extra, dict):
        google_extra = extra.get("google")
        if isinstance(google_extra, dict):
            thought_val = google_extra.get("thought")
            if thought_val is True:
                content_is_thought = True
            elif isinstance(thought_val, str) and thought_val:
                events.append(StreamChunk("reasoning", thought_val))

    content = delta.get("content")
    if isinstance(content, str) and content:
        events.append(StreamChunk("reasoning" if content_is_thought else "content", content))
    return events


def _delta(
    line: str,
    *,
    count: Callable[[object], None] | None = None,
    provider: str = "loynd",
) -> list[str]:
    """The visible answer text in one server-sent line, or nothing.

    Everything that is not a content delta is silently nothing: the opening
    frame carrying only a role, the closing one carrying only a finish reason,
    ``[DONE]``, blank separators, and ``reasoning_content``, which is a model's
    monologue and not its answer. The usage frame is nothing too, as text, but
    its counts go to ``count`` when the caller is counting.
    """
    return [
        chunk.text
        for chunk in _delta_events(line, count=count, provider=provider)
        if chunk.kind == "content"
    ]


# --- Reading a document, rather than reasoning about one ---------------------------

# Løynd's own limit is 10 MB per file, and the archive's limit is lower still,
# so a document that reaches here has already been accepted by
# myntos.domain.bilag.service.validate_document. Stated anyway, because the two
# limits are set by different people for different reasons.
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

# Extraction is the slow half, and how slow depends on what was uploaded.
# Reading a PDF's text layer is parsing; reading a photograph is inference, and
# a phone screenshot of a receipt measured between ten and thirty-five seconds
# on the current single-card deployment. The old thirty-second ceiling was sized
# for the parsing case and would have timed out the first image of every batch,
# which fails in the most confusing possible way: the same file succeeds on the
# retry, because by then the model is warm.
_UPLOAD_TIMEOUT = httpx.Timeout(30.0, connect=5.0)
_TRANSCRIBE_TIMEOUT = httpx.Timeout(150.0, connect=5.0)

#: What Myntos will hand Løynd. PDFs have a text layer; the rest are pixels and
#: come back transcribed by the vision model. Kept in step with
#: :data:`myntos.domain.bilag.models.ACCEPTED_CONTENT_TYPES` by the test suite,
#: because a file the archive accepts and the reader refuses is a bilag that can
#: be filed and never read.
IMAGE_CONTENT_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})


@dataclass(frozen=True)
class ExtractedDocument:
    """What Løynd made of an uploaded file."""

    text: str
    # Whatever the file says about itself. A webshop receipt prints its own name
    # nowhere in the body and carries it in the PDF title: "Order details | eBay"
    # is the only place in that document the word "eBay" appears at all.
    title: str | None = None
    author: str | None = None
    page_count: int | None = None
    # True when nothing readable came back. It used to mean "this is a scan and
    # nobody here runs OCR"; now that Løynd transcribes images, it means the page
    # genuinely carried no text — a blank scan, a photograph of a wall — or that
    # a PDF's text layer is empty and the file was not sent as an image. Either
    # way it is an answer about the document, not a failure to get one.
    empty: bool = False


async def extract_file(
    *, content: bytes, filename: str, content_type: str = "application/pdf"
) -> ExtractedDocument:
    """Send one document to Løynd and get its text back.

    ``POST /v1/files/extract`` takes a file and returns the text, and stores
    nothing — the same bargain as the chat route, which is what makes sending
    the whole document acceptable where sending it to a model abroad would not
    be.

    **Why the file rather than text we extracted ourselves.** This paragraph used
    to be a prediction: "the day it can look at a page instead of only reading
    its text layer, the change belongs entirely on Løynd's side". That day was
    2026-09-06. Løynd's vision model now transcribes PNG, JPEG, WebP and GIF, and
    Myntos gained the ability to read a photographed receipt without a single
    line of reading code changing here — the only edit was passing the real
    content type instead of a hardcoded "application/pdf". A pipeline that hands
    over a string it extracted locally could not have been upgraded that way,
    because the pixels would have been thrown away before the request was made.

    :func:`myntos.domain.bilag.text.extract_text` stays as the local fallback,
    and it is a real fallback rather than a formality: a deployment without a
    key reads its own PDFs and the register works exactly as before.
    """
    key = _key()
    if key is None:
        raise LoyndNotConfiguredError("Løynd er ikke konfigurert")
    if len(content) > MAX_UPLOAD_BYTES:
        raise LoyndUnavailableError("filen er for stor for Løynd")

    is_image = content_type in IMAGE_CONTENT_TYPES
    timeout = _TRANSCRIBE_TIMEOUT if is_image else _UPLOAD_TIMEOUT
    fallback_name = "bilag.png" if is_image else "bilag.pdf"

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{settings_base_url()}/v1/files/extract",
                # The real content type, not a hardcoded one. Løynd picks its
                # extractor from the extension first and this second, so sending
                # "application/pdf" for a screenshot named by a phone — IMG_9355
                # with no extension after a browser is done with it — would have
                # it try to parse pixels as a PDF and answer 400.
                files={"file": (filename or fallback_name, content, content_type)},
                headers={"Authorization": f"Bearer {key}"},
            )
            response.raise_for_status()
            body: dict[str, Any] = response.json()
    except (httpx.HTTPError, ValueError) as error:
        # Logged at ERROR without the filename: a filename is the user's business too.
        logger.error("Løynd could not read a document: %s", _error_detail(error), exc_info=error)
        raise _logged(LoyndUnavailableError("fikk ikke lest dokumentet hos Løynd")) from error

    if not isinstance(body, dict):
        logger.error("Løynd returned an unexpected extract response")
        raise _logged(LoyndUnavailableError("uventet svarformat fra Løynd"))
    text = body.get("text")
    if not isinstance(text, str):
        logger.error("Løynd returned a non-text extract response")
        raise _logged(LoyndUnavailableError("uventet svarformat fra Løynd"))

    metadata = body.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    return ExtractedDocument(
        text=text,
        title=_string(metadata.get("title")),
        author=_string(metadata.get("author")),
        page_count=_count(metadata.get("pages")),
        empty=bool(body.get("empty")) or not text.strip(),
    )


def _string(value: object) -> str | None:
    """One metadata field, or nothing. PDF metadata is written by anybody."""
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned[:200] or None


def _count(value: object) -> int | None:
    """A page count, which the response carries as a string."""
    try:
        pages = int(str(value))
    except (TypeError, ValueError):
        return None
    return pages if pages > 0 else None


def settings_base_url() -> str:
    return get_settings().loynd_base_url.rstrip("/")


@dataclass(frozen=True)
class Served:
    """What answers at one level today."""

    #: The concrete model: a tier's ``resolves_to``, or the model's own name.
    model: str
    #: The checkpoint, for Løynd's own model, whose name stays the same when
    #: the weights behind it change. None for the rest: their name is the
    #: version.
    revision: str | None


# An hour: a re-pointed tier or a swapped checkpoint is a reason to read
# vouchers again some day, not this minute, and asking for every batch would
# put two requests in front of every question.
_MODELS_TTL = 3600.0
_models_cache: tuple[float, dict[str, Served]] | None = None

# 15 minutes for live pricing from Løynd's /v1/models so tier or price changes
# update automatically without adding an HTTP round-trip to every completion.
# When X-Loynd-Model names a model not yet in the cache, a forced refresh runs
# immediately (rate-limited to once per minute).
_PRICING_TTL = 900.0
_PRICING_MIN_REFRESH = 60.0
_pricing_cache: tuple[float, dict[str, ModelPricing]] | None = None
_pricing_last_attempt: float = 0.0


def reset_pricing_cache() -> None:
    """Clear cached Løynd model pricing (intended for tests)."""
    global _pricing_cache, _pricing_last_attempt
    _pricing_cache = None
    _pricing_last_attempt = 0.0


def _parse_pricing(entry: object) -> ModelPricing | None:
    """Extract live NOK per-million-token pricing from one ``/v1/models?currency=NOK`` entry."""
    if not isinstance(entry, dict):
        return None
    pricing = entry.get("pricing")
    if not isinstance(pricing, dict):
        return None
    if pricing.get("free") is True:
        return ModelPricing(Decimal("0"), Decimal("0"), free=True)
    raw_in = pricing.get("input_per_million")
    raw_out = pricing.get("output_per_million")
    if raw_in is None or raw_out is None:
        return None
    try:
        in_price = Decimal(str(raw_in))
        out_price = Decimal(str(raw_out))
    except InvalidOperation:
        return None
    if not in_price.is_finite() or not out_price.is_finite() or in_price < 0 or out_price < 0:
        return None
    currency = str(pricing.get("currency") or "").upper()
    if currency == "NOK":
        rate = Decimal("1")
    else:
        # Never treat non-NOK prices as NOK or guess an FX rate; only convert
        # when the response itself provides an explicit positive rate.
        raw_rate = pricing.get("eur_to_nok_rate")
        if raw_rate is None:
            return None
        try:
            rate = Decimal(str(raw_rate))
        except InvalidOperation:
            return None
        if not rate.is_finite() or rate <= 0:
            return None
    return ModelPricing(
        input_nok_per_million=in_price * rate,
        output_nok_per_million=out_price * rate,
        free=in_price == 0 and out_price == 0,
    )


def _store_pricing_from_entries(entries: object) -> dict[str, ModelPricing]:
    """Parse pricing for every model and tier in ``entries`` and cache it."""
    global _pricing_cache
    if not isinstance(entries, list):
        return {}
    parsed: dict[str, ModelPricing] = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            continue
        price = _parse_pricing(entry)
        if price is not None:
            parsed[entry["id"]] = price
    if parsed:
        _pricing_cache = (time.monotonic(), parsed)
    return parsed


async def current_pricing(*, force: bool = False) -> dict[str, ModelPricing]:
    """Live per-million-token NOK pricing keyed by Løynd model/tier id.

    Fetched from ``GET /v1/models?currency=NOK`` and cached for 15 minutes. On
    a temporary fetch failure, returns the last known live table rather than
    breaking accounting; before any live table has been fetched, callers fall
    back to :data:`_FALLBACK_PRICING`.
    """
    global _pricing_last_attempt
    now = time.monotonic()
    if not force and _pricing_cache is not None and now - _pricing_cache[0] < _PRICING_TTL:
        return dict(_pricing_cache[1])
    if force and _pricing_cache is not None and now - _pricing_last_attempt < _PRICING_MIN_REFRESH:
        return dict(_pricing_cache[1])
    if _key() is None:
        return {}
    _pricing_last_attempt = now
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            listed = (
                await client.get(
                    f"{settings_base_url()}/v1/models",
                    params={"currency": "NOK"},
                )
            ).raise_for_status()
            entries = listed.json().get("data")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as error:
        logger.error(
            "Løynd did not return live model pricing: %s",
            _error_detail(error),
            exc_info=error,
        )
        return dict(_pricing_cache[1]) if _pricing_cache is not None else {}
    parsed = _store_pricing_from_entries(entries)
    if parsed:
        return dict(parsed)
    logger.error("Løynd returned no parseable live model pricing")
    return dict(_pricing_cache[1]) if _pricing_cache is not None else {}


async def cost_nok_for_calls(calls: Sequence[PaidCall]) -> Decimal:
    """Compute total live NOK cost (ex. VAT) across ``calls``."""
    paid = [
        call
        for call in calls
        if call.level.is_paid and (call.prompt_tokens > 0 or call.completion_tokens > 0)
    ]
    if not paid:
        return Decimal("0.000000")
    loynd_paid = [call for call in paid if call.level is not Level.ULTRA]
    pricing: dict[str, ModelPricing] = {}
    if loynd_paid:
        pricing = await current_pricing()
        if any(call.model_id and call.model_id not in pricing for call in loynd_paid):
            pricing = await current_pricing(force=True)
    total = Decimal("0.000000")
    for call in paid:
        if call.level is Level.ULTRA:
            total += vertex.cost_nok(
                prompt_tokens=call.prompt_tokens,
                cached_prompt_tokens=call.cached_prompt_tokens,
                output_tokens=call.completion_tokens,
            )
            continue
        rate = (
            (pricing.get(call.model_id) if call.model_id else None)
            or pricing.get(model_name(call.level))
            or _FALLBACK_PRICING[call.level]
        )
        total += rate.cost_nok(call.prompt_tokens, call.completion_tokens)
    return total.quantize(_MICRO_NOK, rounding=ROUND_HALF_UP)


async def current_models() -> dict[str, Served]:
    """Which concrete model answers at each :class:`Level` today, keyed by its value.

    From ``/v1/models`` (where a tier points) and ``/healthz`` (the checkpoint
    Løynd's own model runs), the way ``regnaskaps_tests/ai_cache.py`` keys its
    answers, plus Vertex AI EU's configured model for ``ultra``. Cached for an
    hour. Empty when Løynd cannot say, and not cached then: a level missing here
    is never a reason to read anything again
    (:func:`myntos.domain.analyse.freshness.verdict`), since not knowing is no
    reason to pay.
    """
    global _models_cache
    if _models_cache is not None and time.monotonic() - _models_cache[0] < _MODELS_TTL:
        return dict(_models_cache[1])
    if _key() is None:
        return (
            {Level.ULTRA.value: Served(model=vertex.model_name(), revision=None)}
            if vertex.is_configured()
            else {}
        )
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            listed = (
                await client.get(
                    f"{settings_base_url()}/v1/models",
                    params={"currency": "NOK"},
                )
            ).raise_for_status()
            health = (await client.get(f"{settings_base_url()}/healthz")).raise_for_status()
            entries = listed.json()["data"]
            checkpoint = health.json().get("model")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as error:
        logger.error("Løynd did not say what it serves: %s", _error_detail(error), exc_info=error)
        return (
            {Level.ULTRA.value: Served(model=vertex.model_name(), revision=None)}
            if vertex.is_configured()
            else {}
        )
    _store_pricing_from_entries(entries)
    by_id = {entry["id"]: entry for entry in entries if isinstance(entry, dict) and "id" in entry}
    own = model_name(Level.FREE)
    own = _resolved(by_id.get(own)) or own
    served: dict[str, Served] = {}
    for level in Level:
        if level is Level.ULTRA:
            if vertex.is_configured():
                served[level.value] = Served(model=vertex.model_name(), revision=None)
            continue
        name = model_name(level)
        resolved = _resolved(by_id.get(name)) or (name if name in by_id else None)
        if resolved is None:
            continue
        revision = checkpoint if resolved == own and isinstance(checkpoint, str) else None
        served[level.value] = Served(model=resolved, revision=revision)
    _models_cache = (time.monotonic(), served)
    return dict(served)


def _resolved(entry: object) -> str | None:
    """A ``/v1/models`` entry's concrete model: where a tier points, or its own id."""
    if not isinstance(entry, dict):
        return None
    if entry.get("kind") == "tier":
        target = entry.get("resolves_to")
        return target if isinstance(target, str) and target else None
    identifier = entry.get("id")
    return identifier if isinstance(identifier, str) else None
