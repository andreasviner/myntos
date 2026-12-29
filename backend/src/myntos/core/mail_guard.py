"""Reputation and anti-abuse guard for outbound transactional email.

Cloudflare Email Sending marks a sending account "At Risk" and may pause
outbound mail (including password resets) when bounces, deferrals, or spam
refusals exceed a small percentage of weekly volume (see docs/ARCHITECTURE.md).
Any single runaway script, automated audit against placeholder domains,
delete-and-re-register loop, or bot registration burst can burn sender
reputation in minutes if outbound transports hand every message straight to
the relay.

This module sits directly in front of the live transports
(:class:`~myntos.core.mail.CloudflareMailer` and
:class:`~myntos.core.mail.SmtpMailer`) and enforces five zero-PII defenses:

1. **Reserved and placeholder domain blocking.** Refuses RFC 2606 / RFC 6761
   reserved names (``example.com``, ``*.test``, ``*.invalid``, ``*.localhost``,
   ``*.local``, etc.) plus common placeholder domains such as ``example.no``
   (which resolves to a live mail exchanger that throttles/defers bursts).
2. **Bounce and suppression memory.** Recipients reported under Cloudflare's
   ``permanent_bounces`` / ``suppressed_recipients`` or rejected by a 5xx SMTP
   response are remembered by SHA-256 hash for ``mail_bounce_suppression_hours``
   so retries stop hammering dead addresses.
3. **Per-recipient hourly cap and duplicate-subject cooldown.** Bounded by
   ``sha256(recipient)`` and ``sha256(subject)`` in process memory, so deleting
   an account and re-registering the same address (or double-clicking a button)
   cannot bypass the database's per-user token cap.
4. **Global outbound circuit breaker.** Process-wide per-minute and per-hour
   ceilings across all recipients protect the sending domain against
   distributed registration floods or code loops, logging once at ERROR when
   tripped so the operator sees it on ``/drift/``.
5. **Async DNS MX / Null-MX / NXDOMAIN pre-check.** Uses ``dnspython`` with a
   short timeout and bounded TTL cache to drop addresses on nonexistent domains
   or domains publishing RFC 7505 Null MX (``0 .``) before they become bounces,
   while failing open on transient DNS timeouts so legitimate users are never
   blocked by a resolver blip.

No raw email address, subject line, or IP address is ever stored in memory or
written to logs: every tracking key is a SHA-256 digest.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass

import dns.asyncresolver
import dns.exception
import dns.name
import dns.resolver

from myntos.core.config import Settings

logger = logging.getLogger(__name__)

# RFC 2606 / RFC 6761 reserved domains and common placeholder domains that must
# never receive live outbound email from a production or local relay.
_BLOCKED_EXACT_DOMAINS: frozenset[str] = frozenset(
    {
        "example.com",
        "example.net",
        "example.org",
        "example.edu",
        "example.no",
        "eksempel.no",
        "test.no",
        "invalid.no",
        "localhost",
        "localhost.localdomain",
    }
)

_BLOCKED_SUFFIXES: tuple[str, ...] = (
    ".example",
    ".example.com",
    ".example.net",
    ".example.org",
    ".example.edu",
    ".example.no",
    ".eksempel.no",
    ".test",
    ".test.no",
    ".invalid",
    ".invalid.no",
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
)

_MAX_RECIPIENT_BUCKETS = 8192
_MAX_DUPLICATE_KEYS = 8192
_MAX_SUPPRESSED_KEYS = 8192
_MAX_MX_CACHE = 4096

_MX_POSITIVE_TTL_SECONDS = 15 * 60.0
_MX_NEGATIVE_TTL_SECONDS = 5 * 60.0
_MX_DNS_TIMEOUT_SECONDS = 2.0
_CIRCUIT_BREAKER_LOG_QUIET_SECONDS = 15 * 60.0

_HOUR_SECONDS = 3600.0
_MINUTE_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class MailGuardDecision:
    """Result of checking an outbound message against the mail reputation guard."""

    allowed: bool
    reason: str | None = None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()


# RFC 3490 § 3.1 label separators treated as "." by IDNA decoders.
_IDNA_DOT_TRANSLATION = str.maketrans({"\u3002": ".", "\uff0e": ".", "\uff61": "."})


def _normalize_domain(domain: str) -> str:
    """Normalize a domain to lowercase ASCII Punycode so IDN variants collide cleanly."""
    cleaned = domain.strip().translate(_IDNA_DOT_TRANSLATION).rstrip(".").casefold()
    if not cleaned or cleaned.isascii():
        return cleaned
    labels: list[str] = []
    for label in cleaned.split("."):
        if not label:
            return cleaned
        try:
            labels.append(label.encode("idna").decode("ascii").lower())
        except UnicodeError:
            return cleaned
    return ".".join(labels).rstrip(".")


def _normalize_address(address: str) -> str:
    cleaned = address.strip()
    if cleaned.count("@") != 1:
        return cleaned.casefold()
    local, _, domain = cleaned.partition("@")
    return f"{local.casefold()}@{_normalize_domain(domain)}"


def _recipient_key(address: str) -> str:
    return _digest(_normalize_address(address))


def _duplicate_key(address: str, subject: str) -> str:
    norm_addr = _normalize_address(address)
    norm_subj = " ".join(subject.strip().casefold().split())
    return _digest(f"{norm_addr}\x00{norm_subj}")


def extract_domain(address: str) -> str:
    """Return the normalized lowercase ASCII domain part of an email address (empty if invalid)."""
    cleaned = address.strip()
    if cleaned.count("@") != 1:
        return ""
    _, _, domain = cleaned.partition("@")
    return _normalize_domain(domain)


def is_non_deliverable_domain(domain: str) -> bool:
    """Whether ``domain`` is reserved, placeholder, malformed, or an IP literal."""
    cleaned = _normalize_domain(domain)
    if (
        not cleaned
        or "." not in cleaned
        or not cleaned.isascii()
        or cleaned.startswith(".")
        or ".." in cleaned
        or any(ord(ch) < 0x20 or ord(ch) >= 0x7F or ch.isspace() for ch in cleaned)
    ):
        return True
    if cleaned.startswith("[") and cleaned.endswith("]"):
        return True
    try:
        ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    else:
        return True
    if cleaned in _BLOCKED_EXACT_DOMAINS:
        return True
    return any(cleaned.endswith(suffix) for suffix in _BLOCKED_SUFFIXES)


def non_deliverable_reason(address: str) -> str | None:
    """Return a concise refusal reason if ``address`` targets a non-deliverable domain."""
    domain = extract_domain(address)
    if not domain:
        return "invalid recipient domain"
    if is_non_deliverable_domain(domain):
        return "blocked: reserved or placeholder recipient domain"
    return None


class _MailGuardState:
    """Bounded, thread-safe in-memory guard state keyed strictly by hashes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._suppressed: OrderedDict[str, float] = OrderedDict()
        self._recipient_hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._duplicate_seen: OrderedDict[str, float] = OrderedDict()
        self._global_minute: deque[float] = deque()
        self._global_hour: deque[float] = deque()
        self._mx_cache: OrderedDict[str, tuple[bool, float]] = OrderedDict()
        self._last_breaker_log_at: float | None = None

    def reset(self) -> None:
        with self._lock:
            self._suppressed.clear()
            self._recipient_hits.clear()
            self._duplicate_seen.clear()
            self._global_minute.clear()
            self._global_hour.clear()
            self._mx_cache.clear()
            self._last_breaker_log_at = None

    def record_suppression(self, address: str, *, ttl_seconds: float, now: float) -> None:
        if ttl_seconds <= 0:
            return
        key = _recipient_key(address)
        expires = now + ttl_seconds
        with self._lock:
            while len(self._suppressed) >= _MAX_SUPPRESSED_KEYS and key not in self._suppressed:
                self._suppressed.popitem(last=False)
            self._suppressed[key] = expires
            self._suppressed.move_to_end(key)

    def is_suppressed(self, address: str, *, now: float) -> bool:
        key = _recipient_key(address)
        with self._lock:
            expires = self._suppressed.get(key)
            if expires is None:
                return False
            if expires <= now:
                self._suppressed.pop(key, None)
                return False
            self._suppressed.move_to_end(key)
            return True

    def get_mx_cached(self, domain: str, *, now: float) -> bool | None:
        key = _normalize_domain(domain)
        with self._lock:
            entry = self._mx_cache.get(key)
            if entry is None:
                return None
            deliverable, expires = entry
            if expires <= now:
                self._mx_cache.pop(key, None)
                return None
            self._mx_cache.move_to_end(key)
            return deliverable

    def set_mx_cached(self, domain: str, *, deliverable: bool, now: float) -> None:
        key = _normalize_domain(domain)
        ttl = _MX_POSITIVE_TTL_SECONDS if deliverable else _MX_NEGATIVE_TTL_SECONDS
        with self._lock:
            while len(self._mx_cache) >= _MAX_MX_CACHE and key not in self._mx_cache:
                self._mx_cache.popitem(last=False)
            self._mx_cache[key] = (deliverable, now + ttl)
            self._mx_cache.move_to_end(key)

    def claim_send_slot(
        self,
        *,
        address: str,
        subject: str,
        max_per_recipient_hour: int,
        duplicate_cooldown_seconds: float,
        global_max_per_minute: int,
        global_max_per_hour: int,
        now: float,
    ) -> tuple[MailGuardDecision, bool]:
        """Atomically check and reserve per-recipient, duplicate, and global send budgets.

        Returns ``(decision, should_log_breaker_error)`` so the caller can emit
        at most one ERROR log per quiet interval when the global breaker trips.
        """
        recip_key = _recipient_key(address)
        dup_key = _duplicate_key(address, subject)

        with self._lock:
            # 1. Recent permanent bounce / provider suppression.
            expires = self._suppressed.get(recip_key)
            if expires is not None:
                if expires > now:
                    self._suppressed.move_to_end(recip_key)
                    return (
                        MailGuardDecision(
                            allowed=False,
                            reason="suppressed: recipient recently bounced or was suppressed",
                        ),
                        False,
                    )
                self._suppressed.pop(recip_key, None)

            # 2. Duplicate (recipient, subject) burst cooldown.
            if duplicate_cooldown_seconds > 0:
                last_dup = self._duplicate_seen.get(dup_key)
                if last_dup is not None and (now - last_dup) < duplicate_cooldown_seconds:
                    self._duplicate_seen.move_to_end(dup_key)
                    return (
                        MailGuardDecision(
                            allowed=False,
                            reason="throttled: duplicate email to recipient within cooldown window",
                        ),
                        False,
                    )

            # 3. Per-recipient rolling-hour cap (survives account delete/re-create).
            hour_cutoff = now - _HOUR_SECONDS
            recip_bucket = self._recipient_hits.get(recip_key)
            if recip_bucket is not None:
                while recip_bucket and recip_bucket[0] <= hour_cutoff:
                    recip_bucket.popleft()
                if max_per_recipient_hour > 0 and len(recip_bucket) >= max_per_recipient_hour:
                    self._recipient_hits.move_to_end(recip_key)
                    return (
                        MailGuardDecision(
                            allowed=False,
                            reason="throttled: per-recipient hourly outbound mail limit reached",
                        ),
                        False,
                    )

            # 4. Global outbound circuit breaker (per-minute and per-hour).
            minute_cutoff = now - _MINUTE_SECONDS
            while self._global_minute and self._global_minute[0] <= minute_cutoff:
                self._global_minute.popleft()
            while self._global_hour and self._global_hour[0] <= hour_cutoff:
                self._global_hour.popleft()

            breaker_reason: str | None = None
            if global_max_per_minute > 0 and len(self._global_minute) >= global_max_per_minute:
                breaker_reason = "throttled: global per-minute outbound mail circuit breaker"
            elif global_max_per_hour > 0 and len(self._global_hour) >= global_max_per_hour:
                breaker_reason = "throttled: global per-hour outbound mail circuit breaker"
            if breaker_reason is not None:
                should_alert = (
                    self._last_breaker_log_at is None
                    or (now - self._last_breaker_log_at) >= _CIRCUIT_BREAKER_LOG_QUIET_SECONDS
                )
                if should_alert:
                    self._last_breaker_log_at = now
                return MailGuardDecision(allowed=False, reason=breaker_reason), should_alert

            # Reserve the slot across all three trackers.
            if recip_bucket is None:
                while len(self._recipient_hits) >= _MAX_RECIPIENT_BUCKETS:
                    self._recipient_hits.popitem(last=False)
                recip_bucket = deque()
                self._recipient_hits[recip_key] = recip_bucket
            else:
                self._recipient_hits.move_to_end(recip_key)
            recip_bucket.append(now)

            if duplicate_cooldown_seconds > 0:
                while (
                    len(self._duplicate_seen) >= _MAX_DUPLICATE_KEYS
                    and dup_key not in self._duplicate_seen
                ):
                    self._duplicate_seen.popitem(last=False)
                self._duplicate_seen[dup_key] = now
                self._duplicate_seen.move_to_end(dup_key)

            self._global_minute.append(now)
            self._global_hour.append(now)
            return MailGuardDecision(allowed=True), False


_STATE = _MailGuardState()


def reset_mail_guard() -> None:
    """Clear in-memory suppression, MX cache, and send-budget state (for tests)."""
    _STATE.reset()


def record_recipient_bounce(address: str, *, settings: Settings | None = None) -> None:
    """Remember a permanently bounced or provider-suppressed recipient by hash."""
    hours = settings.mail_bounce_suppression_hours if settings is not None else 24
    if hours <= 0:
        return
    _STATE.record_suppression(
        address, ttl_seconds=float(hours) * _HOUR_SECONDS, now=time.monotonic()
    )


def is_recipient_suppressed(address: str) -> bool:
    """Whether ``address`` is currently suppressed after a recent bounce/complaint."""
    return _STATE.is_suppressed(address, now=time.monotonic())


async def _resolve_domain_deliverable(domain: str) -> bool | None:
    """Return ``True``/``False`` when DNS is definitive, or ``None`` on transient failure.

    Checks MX records first (including RFC 7505 Null MX ``0 .``), then falls
    back to A/AAAA per RFC 5321 § 5.1. Deterministic DNS syntax errors
    (``YXDOMAIN``, ``LabelTooLong``, etc.) return ``False``. Transient resolver
    timeouts return ``None`` so :func:`check_domain_deliverable` can fail open
    for the current send without poisoning the 15-minute positive MX cache.
    """
    try:
        resolver = dns.asyncresolver.Resolver()
    except (dns.exception.DNSException, OSError):
        # Missing/unreadable /etc/resolv.conf during resolver reload: fail open
        # without caching rather than crashing outbound mail callers.
        return None
    resolver.lifetime = _MX_DNS_TIMEOUT_SECONDS
    resolver.timeout = _MX_DNS_TIMEOUT_SECONDS

    try:
        mx_answers = await resolver.resolve(domain, "MX")
    except (
        dns.resolver.NXDOMAIN,
        dns.resolver.YXDOMAIN,
        dns.exception.SyntaxError,
        dns.name.NameTooLong,
        dns.name.IDNAException,
    ):
        return False
    except dns.resolver.NoAnswer:
        mx_answers = None
    except (dns.exception.DNSException, OSError):
        # Transient timeout / unreachable resolver: do not cache.
        return None

    if mx_answers is not None:
        records = list(mx_answers)
        if not records:
            return False
        # RFC 7505 Null MX: ``0 .`` (or any MX set whose targets are all ``.``)
        # explicitly states that the domain does not accept email.
        return not all(str(getattr(record, "exchange", "")).strip() == "." for record in records)

    # RFC 5321 § 5.1 implicit MX fallback: domains without MX records can still
    # receive mail if they publish an A or AAAA record.
    had_transient_error = False
    for rdtype in ("A", "AAAA"):
        try:
            answers = await resolver.resolve(domain, rdtype)
            if list(answers):
                return True
        except (
            dns.resolver.NXDOMAIN,
            dns.resolver.YXDOMAIN,
            dns.exception.SyntaxError,
            dns.name.NameTooLong,
            dns.name.IDNAException,
        ):
            return False
        except dns.resolver.NoAnswer:
            continue
        except (dns.exception.DNSException, OSError):
            had_transient_error = True
    return None if had_transient_error else False


async def check_domain_deliverable(domain: str) -> bool:
    """Cached DNS deliverability check for ``domain`` (fails open without caching timeouts)."""
    normalized = _normalize_domain(domain)
    now = time.monotonic()
    cached = _STATE.get_mx_cached(normalized, now=now)
    if cached is not None:
        return cached
    deliverable = await _resolve_domain_deliverable(normalized)
    if deliverable is None:
        return True
    _STATE.set_mx_cached(normalized, deliverable=deliverable, now=time.monotonic())
    return deliverable


async def guard_outbound_mail(
    *,
    recipient: str,
    subject: str,
    settings: Settings,
) -> MailGuardDecision:
    """Evaluate all reputation & anti-abuse checks before contacting a mail relay.

    Checks are ordered from cheapest and most deterministic to network-bound:
    1. Reserved/placeholder domain check.
    2. Local bounce/suppression cache (checked before DNS to save lookups).
    3. Optional async DNS MX / Null-MX / NXDOMAIN check.
    4. Per-recipient duplicate cooldown, per-recipient hourly cap, and global
       outbound circuit breaker.
    """
    if not settings.mail_guard_enabled:
        return MailGuardDecision(allowed=True)

    domain_problem = non_deliverable_reason(recipient)
    if domain_problem is not None:
        logger.warning("outbound mail blocked by guard: %s", domain_problem)
        return MailGuardDecision(allowed=False, reason=domain_problem)

    now = time.monotonic()
    if _STATE.is_suppressed(recipient, now=now):
        reason = "suppressed: recipient recently bounced or was suppressed"
        logger.warning("outbound mail blocked by guard: %s", reason)
        return MailGuardDecision(allowed=False, reason=reason)

    if settings.mail_check_mx:
        domain = extract_domain(recipient)
        if not await check_domain_deliverable(domain):
            reason = "blocked: recipient domain has no mail exchanger or does not exist"
            logger.warning("outbound mail blocked by guard: %s", reason)
            return MailGuardDecision(allowed=False, reason=reason)

    decision, should_alert = _STATE.claim_send_slot(
        address=recipient,
        subject=subject,
        max_per_recipient_hour=settings.mail_max_per_recipient_per_hour,
        duplicate_cooldown_seconds=float(settings.mail_duplicate_cooldown_seconds),
        global_max_per_minute=settings.mail_global_max_per_minute,
        global_max_per_hour=settings.mail_global_max_per_hour,
        now=time.monotonic(),
    )
    if not decision.allowed:
        if should_alert:
            logger.error("outbound mail circuit breaker tripped: %s", decision.reason)
        else:
            logger.warning("outbound mail blocked by guard: %s", decision.reason)
    return decision
