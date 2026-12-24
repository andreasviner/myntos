"""OpenAPI key-scope declarations and helpers for agent and integration keys.

Every route declares what it is to an API key via ``openapi_extra``
(:data:`KEY_READ`, :func:`key_psd2_read`, :func:`key_write`, :func:`key_post`,
:func:`key_send`, :data:`KEY_PREVIEW`, :data:`NO_KEY_NEEDED`, or
:data:`FAKTURA_INTEGRATION`). Routes that declare nothing stay closed to keys
by default (``docs/agents-and-api.md`` rule 5).
"""

from __future__ import annotations

from typing import Any

from myntos.domain.identity.models import AgentKeyScope

# The OpenAPI extension a route uses to say a key may call it, and with what.
KEY_SCOPE_EXTENSION = "x-myntos-key-scope"

# What a person is asked to approve when a key's request waits for them, as
# the end of the sentence «Claude vil …» on /godkjenning/. Bokmål, because a
# person reads it; required on every route that writes (rule 13).
KEY_APPROVAL_LABEL_EXTENSION = "x-myntos-approval-label"

# A write that stores nothing: a proposal read off a bilag, the review of an
# opening balance before it is posted.
KEY_PREVIEW_EXTENSION = "x-myntos-key-preview"

# For a write whose result is a voucher that bilag can be attached to: the
# route, with ``{id}`` for the voucher's id, that a file an agent adds to the
# waiting request is sent to once the request has run.
KEY_APPROVAL_ATTACHMENTS_EXTENSION = "x-myntos-approval-attachments"
ATTACH_TO_VOUCHER = "/api/v1/companies/{company_id}/cashflow/{id}/dokument"

# A route that sends something out of Myntos: to Skatteetaten and Altinn,
# Peppol, or a bank. An agent key's request always waits for its person on
# /godkjenning/, whatever its scopes (rule 5).
KEY_SEND_EXTENSION = "x-myntos-key-send"

# A security-sensitive internal write that does not send data outside Myntos
# (for example adding an approved email sender to Mottatt), yet must ALWAYS
# wait for human approval on /godkjenning/ even when the key holds ``write``
# directly. Prevents prompt-injected agents from weakening inbox controls.
KEY_ALWAYS_APPROVE_EXTENSION = "x-myntos-always-approve"

# A send that goes as the person, with their own ID-porten login.
KEY_ID_PORTEN_EXTENSION = "x-myntos-key-id-porten"

# Which purpose-scoped ID-porten login a ``key_send(..., id_porten=True)``
# route requires (for example ``mva``, ``skattemelding``, ``aarsregnskap``).
KEY_ID_PORTEN_PURPOSE_EXTENSION = "x-myntos-key-id-porten-purpose"

# A route that exposes or syncs Open Banking / PSD2 bank details.
KEY_PSD2_EXTENSION = "x-myntos-key-psd2"

# A read route that exposes received Mottatt emails, attachments, or Søppelpost
# (untrusted external email content). External agent keys wait on /godkjenning/
# until their person approves (or enables ongoing access with «tillat fremover»).
KEY_MOTTAK_MAIL_EXTENSION = "x-myntos-key-mottak-mail"

# Conditional scope escalation on a ``key_write`` route: when the named JSON
# body or query boolean flag is true (for example ``book_settlement`` or
# ``reverse_settlement``), the call posts an immutable ledger voucher and
# therefore requires ``post`` scope (and approval if ``post`` is ask-first)
# instead of ``write``.
KEY_POST_WHEN_EXTENSION = "x-myntos-key-post-when"
KEY_POST_LABEL_EXTENSION = "x-myntos-post-approval-label"

# The purpose a route serves for a server's integration key (rule 15).
INTEGRATION_EXTENSION = "x-myntos-integration"
FAKTURA_INTEGRATION: dict[str, Any] = {INTEGRATION_EXTENSION: "faktura"}


def _for_keys(scope: AgentKeyScope) -> dict[str, Any]:
    return {KEY_SCOPE_EXTENSION: scope.value}


def _writing(
    scope: AgentKeyScope,
    label: str,
    attachments: str | None,
    *,
    psd2: bool = False,
    mottak_mail: bool = False,
    always_approve: bool = False,
) -> dict[str, Any]:
    extra = _for_keys(scope) | {KEY_APPROVAL_LABEL_EXTENSION: label}
    if attachments is not None:
        extra[KEY_APPROVAL_ATTACHMENTS_EXTENSION] = attachments
    if psd2:
        extra[KEY_PSD2_EXTENSION] = True
    if mottak_mail:
        extra[KEY_MOTTAK_MAIL_EXTENSION] = True
    if always_approve:
        extra[KEY_ALWAYS_APPROVE_EXTENSION] = True
    return extra


KEY_READ = _for_keys(AgentKeyScope.READ)
KEY_PREVIEW = _for_keys(AgentKeyScope.WRITE) | {KEY_PREVIEW_EXTENSION: True}


def key_psd2_read(label: str) -> dict[str, Any]:
    """A read route returning Open Banking / PSD2 bank details."""
    return _for_keys(AgentKeyScope.READ) | {
        KEY_APPROVAL_LABEL_EXTENSION: label,
        KEY_PSD2_EXTENSION: True,
    }


def key_mottak_mail_read(label: str) -> dict[str, Any]:
    """A read route returning received Mottatt emails, Søppelpost, or their files.

    External agent keys wait on /godkjenning/ until their person approves or
    enables ongoing Mottatt email reading on the key. Human sessions (including
    built-in site KI) and count endpoints (``GET …/mottak/antall``) run directly.
    """
    return _for_keys(AgentKeyScope.READ) | {
        KEY_APPROVAL_LABEL_EXTENSION: label,
        KEY_MOTTAK_MAIL_EXTENSION: True,
    }


def key_write(
    label: str,
    *,
    attachments: str | None = None,
    psd2: bool = False,
    mottak_mail: bool = False,
    always_approve: bool = False,
    post_when_body: str | None = None,
    post_when_query: str | None = None,
    post_label: str | None = None,
) -> dict[str, Any]:
    """A route that changes something reversible, and what to call it.

    ``label`` finishes the sentence «Agenten vil …» for the person who
    approves it: «lage et utkast til faktura». Pass ``always_approve=True`` for
    security-sensitive changes (such as approving an email sender) that must
    always wait on /godkjenning/ regardless of whether the key holds ``write``.
    Pass ``post_when_body`` or ``post_when_query`` when an optional boolean flag
    causes the route to post an immutable ledger voucher and therefore requires
    the ``post`` scope (with optional ``post_label`` for /godkjenning/).
    """
    extra = _writing(
        AgentKeyScope.WRITE,
        label,
        attachments,
        psd2=psd2,
        mottak_mail=mottak_mail,
        always_approve=always_approve,
    )
    post_when: dict[str, str] = {}
    if post_when_body is not None:
        post_when["body"] = post_when_body
    if post_when_query is not None:
        post_when["query"] = post_when_query
    if post_when:
        extra[KEY_POST_WHEN_EXTENSION] = post_when
    if post_label is not None:
        extra[KEY_POST_LABEL_EXTENSION] = post_label
    return extra


def key_post(
    label: str,
    *,
    attachments: str | None = None,
    psd2: bool = False,
    mottak_mail: bool = False,
) -> dict[str, Any]:
    """A route that does what cannot be undone, and what to call it: «utstede en faktura»."""
    return _writing(AgentKeyScope.POST, label, attachments, psd2=psd2, mottak_mail=mottak_mail)


def key_send(
    label: str,
    *,
    id_porten: bool = False,
    id_porten_purpose: str | None = None,
    psd2: bool = False,
) -> dict[str, Any]:
    """A route that sends something out of Myntos, and what to call it."""
    extra = _writing(AgentKeyScope.POST, label, None, psd2=psd2) | {KEY_SEND_EXTENSION: True}
    if id_porten:
        extra[KEY_ID_PORTEN_EXTENSION] = True
    if id_porten_purpose is not None:
        extra[KEY_ID_PORTEN_PURPOSE_EXTENSION] = id_porten_purpose
    return extra


# Public routes taught to agents that require no credential at all.
NO_KEY_NEEDED: dict[str, Any] = {KEY_SCOPE_EXTENSION: "none"}


def integration_purpose_of(route: object) -> str | None:
    """The integration purpose a route declares, or ``None`` when no integration may call it."""
    extra = getattr(route, "openapi_extra", None) or {}
    value = extra.get(INTEGRATION_EXTENSION)
    return value if isinstance(value, str) else None


def key_scope_of(route: object) -> AgentKeyScope | None:
    """The scope a route asks of a key, or ``None`` when no key may call it."""
    extra = getattr(route, "openapi_extra", None) or {}
    value = extra.get(KEY_SCOPE_EXTENSION)
    if value is None or value == NO_KEY_NEEDED[KEY_SCOPE_EXTENSION]:
        return None
    return AgentKeyScope(value)


def approval_label_of(route: object) -> str | None:
    """What the person is asked to approve when a key's call to ``route`` waits for them."""
    extra = getattr(route, "openapi_extra", None) or {}
    label = extra.get(KEY_APPROVAL_LABEL_EXTENSION)
    return label if isinstance(label, str) else None


def is_preview_route(route: object) -> bool:
    extra = getattr(route, "openapi_extra", None) or {}
    return extra.get(KEY_PREVIEW_EXTENSION) is True


def is_send_route(route: object) -> bool:
    extra = getattr(route, "openapi_extra", None) or {}
    return extra.get(KEY_SEND_EXTENSION) is True


def is_always_approve_route(route: object) -> bool:
    extra = getattr(route, "openapi_extra", None) or {}
    return extra.get(KEY_ALWAYS_APPROVE_EXTENSION) is True


def is_psd2_route(route: object) -> bool:
    extra = getattr(route, "openapi_extra", None) or {}
    return extra.get(KEY_PSD2_EXTENSION) is True


def is_mottak_mail_route(route: object) -> bool:
    extra = getattr(route, "openapi_extra", None) or {}
    return extra.get(KEY_MOTTAK_MAIL_EXTENSION) is True


def post_when_of(route: object) -> dict[str, str] | None:
    """Conditional ``post`` escalation spec (``body`` / ``query`` flag names), or ``None``."""
    extra = getattr(route, "openapi_extra", None) or {}
    raw = extra.get(KEY_POST_WHEN_EXTENSION)
    if not isinstance(raw, dict):
        return None
    result: dict[str, str] = {}
    for source in ("body", "query"):
        field = raw.get(source)
        if isinstance(field, str) and field:
            result[source] = field
    return result or None


def post_approval_label_of(route: object) -> str | None:
    """Bokmål approval label used when a conditional ``key_write`` escalates to ``post``."""
    extra = getattr(route, "openapi_extra", None) or {}
    label = extra.get(KEY_POST_LABEL_EXTENSION)
    return label if isinstance(label, str) and label.strip() else None
