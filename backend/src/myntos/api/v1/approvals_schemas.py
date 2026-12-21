"""Pydantic schemas for agent approval requests on /godkjenning/."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from myntos.domain.identity.models import FilingType

ApprovalState = Literal[
    "pending", "running", "done", "failed", "declined", "withdrawn", "expired", "key_stopped"
]


class ApprovalFileResponse(BaseModel):
    id: int
    filename: str
    content_type: str
    size: int
    # A file of the request's own form (false), or a bilag added to it, for the
    # voucher it will make (true).
    attach: bool
    # Whether it can still be downloaded. Emptied once the request no longer
    # waits: run, it is in the bilag archive.
    available: bool


class FilingRequest(BaseModel):
    type: FilingType
    aar: int
    # The MVA termin. Left out for the skattemelding, which is yearly.
    termin: int | None = None
    # Which melding, by category, for a company that files two
    # (docs/integrations/mva.md «Two returns»); the main one when left out.
    naering: str | None = Field(default=None, max_length=32)


class ApprovalResponse(BaseModel):
    id: int
    company_id: int
    # request: a call the key made, run when approved. filing: the key asking
    # its person to file something to the state, which the person does on the
    # page that files.
    kind: Literal["request", "filing"]
    status: ApprovalState
    # "write" or "post" for a request; empty for a filing.
    scope: str
    # What is asked, in bokmål, as the end of «<key> vil …»: «føre en betaling».
    label: str
    # Whether running it sends something out of Myntos (to Skatteetaten, Peppol,
    # or a bank). Always waits for its person regardless of key scopes.
    sends_out: bool
    # Whether this is a security-sensitive internal change (such as approving an
    # email sender for Mottatt) that always requires human approval even when the
    # key holds ``write`` directly.
    always_approve: bool = False
    # Whether it goes with the person's own ID-porten login, which they must
    # hold when they approve (409 id_porten_login_required until they do).
    needs_id_porten: bool
    # Which purpose-scoped ID-porten login this approval requires (for example
    # ``mva``, ``skattemelding``, ``aarsregnskap``), or null when not applicable.
    id_porten_purpose: str | None = None
    # Whether this request accesses or syncs Open Banking / PSD2 bank details.
    # Always triggers the external-AI data-training warning on /godkjenning/.
    is_psd2: bool = False
    # Whether the key behind this approval currently has ongoing PSD2 bank
    # access enabled (``AgentKey.psd2_read_allowed``).
    key_psd2_read_allowed: bool = False
    # Whether this request reads received Mottatt email / Søppelpost contents
    # or attachments (untrusted external email data).
    is_mottak_mail: bool = False
    # Whether the key behind this approval currently has ongoing direct Mottatt
    # email reading enabled (``AgentKey.mottak_mail_read_allowed``).
    key_mottak_mail_read_allowed: bool = False
    # The agent's own sentence about it. Written by the agent, and so to be
    # read as the agent's claim, beside what was actually sent.
    note: str | None
    # What it acts on, one line per record its path names, written by Myntos
    # from the books: «Bilag 2026-0014, 14.03.2026: Kontorrekvisita, 1 250,00
    # kr» for a reversal. Filled while it waits (myntos.auth.approval_targets).
    target: list[str]
    method: str
    path: str
    query: str
    # The JSON the key sent, when it sent JSON.
    body: Any | None
    # A form's text fields, when it sent a form.
    form: dict[str, list[str]] | None
    files: list[ApprovalFileResponse]
    filing: FilingRequest | None
    key_id: int
    key_name: str
    person_name: str
    # Whether the caller is the key's person, who alone may approve.
    is_own: bool
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    decision_note: str | None
    # What the route answered when it ran, and what each attached bilag did.
    result_status: int | None
    result: Any | None
    attachments: list[dict[str, Any]]
    # The page where the person sees it.
    url: str


class ApproveRequest(BaseModel):
    # Every file the person was shown with the request, by the ``id`` in
    # ``files``; an empty list when there were none. See ApprovalChangedError.
    files: list[int] = Field(max_length=500)
    # Optional opt-in on a PSD2 bank-data approval: grants ongoing direct PSD2
    # bank access to this agent key until the user disables it under Tilgang.
    allow_psd2_future: bool = False
    # Optional opt-in on a Mottatt email-read approval: grants ongoing direct
    # read access to Mottatt emails and Søppelpost for this agent key until the
    # user disables it under Tilgang.
    allow_mottak_mail_future: bool = False


class DeclineRequest(BaseModel):
    # Why, for the agent to read. Optional: "no" is a complete answer.
    note: str | None = Field(default=None, max_length=1000)
