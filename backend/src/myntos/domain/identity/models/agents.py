"""Agent keys, rotating agent tokens, and waiting approval / attachment models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.identity.models.enums import (
    TOKEN_HASH_LENGTH,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKeyKind,
    AgentKeyScope,
    AgentKeyStop,
    AgentTokenKind,
    IntegrationPurpose,
    _approval_kind_type,
    _approval_status_type,
    _integration_purpose_type,
    _key_kind_type,
    _stop_type,
    _token_kind_type,
)

if TYPE_CHECKING:
    from myntos.domain.identity.models.users import User


class AgentKey(Base):
    """One person's permission for one agent to work in one company's books.

    The whole of docs/agents-and-api.md rules 3 and 4 is in the shape of this
    row, so it is worth reading them before changing it:

    - **One person, one company.** ``user_id`` is who issued it and whose
      permissions it works with, *as they stand on each request*: the key never
      holds a role of its own, only ``scopes`` that narrow the person's. Lose
      the role and the key loses it too; leave the company and the key is
      revoked with the membership. A key spanning companies would be an
      account that is shown, which the tenancy model forbids.
    - **What the person copies is spent on first use.** Most people will paste
      it into a conversation with their agent, and a conversation is stored by
      somebody else. So the copied value (the connection key, ``myntos_ck_``)
      opens nothing: it is exchanged once for a short access token and a
      refresh token (:class:`AgentToken`), and from then on the copy in the
      chat history is worthless. ``connection_key_hash`` stays after the
      exchange so a second attempt can be told "already used" rather than
      "unknown", which is the difference between an agent that asks for a new
      key and one that keeps guessing.
    - **Nothing lives for ever.** ``expires_at`` is a year from creation
      whatever happens; a refresh chain unused for a month dies with its last
      token (``agent_refresh_idle_days``).

    Every credential is stored as a SHA-256 digest only, like a session.

    **An integration key is the same row** with ``kind`` ``integration``
    (:class:`AgentKeyKind`): a server's static secret, ``secret_hash``, in
    place of the connection key and the chain, ``allowed_ips`` and
    ``purpose`` in place of the scopes, and no ``expires_at``. One table
    rather than two because everything that follows a key follows it too: the
    voucher stamp, the stops for the person's events, the refusal counter, the
    mails. ``ck_agent_key_credential_matches_kind`` keeps a row one or the
    other, never half of each.

    ``user_id`` cascades, which is safe for a reason worth stating: a voucher
    registered with a key names the key's person as its author too, so a
    person any voucher names is kept as a tombstone (docs/gdpr.md) and their
    keys stay with them. A person deleted outright registered nothing, with a
    key or without one.
    """

    __tablename__ = "agent_key"
    __table_args__ = (
        UniqueConstraint("connection_key_hash", name="uq_agent_key_connection_key_hash"),
        UniqueConstraint("secret_hash", name="uq_agent_key_secret_hash"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        CheckConstraint(
            "(kind = 'agent' AND connection_key_hash IS NOT NULL"
            " AND connection_key_expires_at IS NOT NULL AND expires_at IS NOT NULL"
            " AND secret_hash IS NULL)"
            " OR (kind = 'integration' AND secret_hash IS NOT NULL"
            " AND allowed_ips IS NOT NULL AND purpose IS NOT NULL"
            " AND connection_key_hash IS NULL)",
            name="credential_matches_kind",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    # What the person called it, so the list and the register can say
    # "via «Claude på jobb-PC»" rather than "via nøkkel 14".
    name: Mapped[str] = mapped_column(String(64))
    # Space-separated AgentKeyScope values, sorted. A string rather than a
    # table because the set is three words long and is only ever read whole.
    # What the key may do on its own.
    scopes: Mapped[str] = mapped_column(String(64))
    # The same, for what the key may only *ask* to do: a request needing one of
    # these is stored and waits for its person to approve it on /godkjenning/
    # (:class:`AgentApproval`) instead of running. Never overlaps ``scopes``,
    # and never holds ``read``, which every key does on its own.
    approval_scopes: Mapped[str] = mapped_column(String(64), default="", server_default="")
    # NULL for an integration key, which has no connection key to exchange.
    connection_key_hash: Mapped[str | None] = mapped_column(String(TOKEN_HASH_LENGTH))
    connection_key_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exchanged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # A year after creation for an agent key. NULL for an integration key,
    # which works until it is stopped: a server cannot notice a deadline, and
    # invoicing that stops one morning without anybody being told is worse
    # than a key the owner sees, with its last use, on the page.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Slid at most once a minute, as a session's is, so a busy agent does not
    # turn this row into a write on every request.
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The User-Agent the agent's HTTP client sent, truncated. Shown coarsely,
    # to let a person tell their own agent from somebody else's.
    last_used_client: Mapped[str | None] = mapped_column(String(255))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[AgentKeyStop | None] = mapped_column(_stop_type(), nullable=True)
    # Kept in the database too, unlike most defaults here: every row written
    # before integration keys existed, or by anything that does not know about
    # them, is an agent key.
    kind: Mapped[AgentKeyKind] = mapped_column(
        _key_kind_type(), default=AgentKeyKind.AGENT, server_default=AgentKeyKind.AGENT.value
    )
    # The integration key's secret (``myntos_ik_``), as a SHA-256 digest.
    secret_hash: Mapped[str | None] = mapped_column(String(TOKEN_HASH_LENGTH))
    # Where an integration key may be used from: IPv4 and IPv6 networks in
    # CIDR form, a single address as /32 or /128, space-separated, as
    # :func:`myntos.auth.integration_keys.parse_addresses` wrote them.
    allowed_ips: Mapped[str | None] = mapped_column(Text)
    purpose: Mapped[IntegrationPurpose | None] = mapped_column(
        _integration_purpose_type(), nullable=True
    )
    # OAuth 2.1 client that minted this agent key, when issued via /oauth/token.
    # Enables immediate revocation of every child key when an OAuth client is revoked.
    oauth_client_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("oauth_client.client_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Whether the key's person explicitly enabled ongoing automatic access to
    # PSD2 Open Banking bank details (balances, connected accounts, synced bank
    # history, and payment statuses) until disabled. False by default so every
    # PSD2 read routes through /godkjenning/ first.
    psd2_read_allowed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Whether the key's person explicitly enabled ongoing direct reading of
    # received Mottatt email documents and Søppelpost (untrusted external email
    # senders, subjects, excerpts, and attachments) until disabled. False by
    # default so reading email content routes through /godkjenning/ first while
    # pure counts (/mottak/antall) stay available without approval.
    mottak_mail_read_allowed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )

    user: Mapped[User] = relationship()

    @property
    def is_integration(self) -> bool:
        return self.kind is AgentKeyKind.INTEGRATION

    @property
    def scope_set(self) -> frozenset[AgentKeyScope]:
        return frozenset(AgentKeyScope(word) for word in self.scopes.split())

    @property
    def approval_scope_set(self) -> frozenset[AgentKeyScope]:
        return frozenset(AgentKeyScope(word) for word in self.approval_scopes.split())


class AgentToken(Base):
    """An access or refresh token in one key's chain.

    **Refresh tokens rotate, and an old one coming back kills the chain.** Each
    refresh is answered with a new pair and stamps ``used_at`` on the token it
    spent. A spent refresh token presented again means two parties hold the
    chain, the agent and whoever copied it, and nothing here can tell which is
    which, so the key is revoked and its person told
    (:func:`myntos.auth.agent_keys.refresh`). Without rotation a refresh token
    leaked in a transcript would work quietly for months.

    Spent rows are therefore kept for as long as they could still be presented,
    which is their own ``expires_at``, and pruned after it: past that a replay
    is refused for being expired anyway, and keeping more would buy nothing
    but rows. Expired access tokens go at the same time.
    """

    __tablename__ = "agent_token"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_agent_token_token_hash"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        Index("ix_agent_token_key_id", "key_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    key_id: Mapped[int] = mapped_column(ForeignKey("agent_key.id", ondelete="CASCADE"))
    kind: Mapped[AgentTokenKind] = mapped_column(_token_kind_type())
    token_hash: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Refresh tokens only: when it was exchanged for the next pair.
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    key: Mapped[AgentKey] = relationship()


class AgentApproval(Base):
    """Something a key asked to do that waits for its person's yes.

    The person decides, per key, which of ``write`` and ``post`` the agent may
    do on its own and which it may only ask for (``AgentKey.approval_scopes``).
    A request needing one it may only ask for is stopped at the gate
    (:func:`myntos.api.deps.get_caller`), stored here whole (method, path,
    body, files) and answered 202. When the person approves it on
    /godkjenning/, it is run exactly as it was sent, as the key, so every check
    the route makes is made then, against the books as they are then, and the
    voucher it posts says «via» the key like any other (rule 6).

    Stored whole rather than as a description of what it would do, because a
    description is a second implementation of every route that writes, and
    the one the person approved would be the one that drifted.

    ``label`` is the route's own description in bokmål as it stood when the
    request was made (``key_write("…")`` on the route), and ``note`` is the
    agent's one sentence about why. The note is written by the agent, which
    reads text written by strangers (rule 7), so the page shows it as the
    agent's words beside what was actually sent, never instead of it.

    ``decided_by_user_id`` is SET NULL like every other actor column
    (docs/gdpr.md): who approved is the key's person, who is also the voucher's
    author, so the voucher keeps the answer the books need.
    """

    __tablename__ = "agent_approval"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        Index("ix_agent_approval_company_id_status", "company_id", "status"),
        Index("ix_agent_approval_key_id", "key_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    key_id: Mapped[int] = mapped_column(ForeignKey("agent_key.id", ondelete="CASCADE"))
    kind: Mapped[AgentApprovalKind] = mapped_column(_approval_kind_type())
    status: Mapped[AgentApprovalStatus] = mapped_column(
        _approval_status_type(), default=AgentApprovalStatus.PENDING
    )
    # The scope the request needed: "read" (for PSD2 bank-detail gates),
    # "write", or "post". Empty for a filing.
    scope: Mapped[str] = mapped_column(String(16), default="")
    # True when this waiting request accesses PSD2 Open Banking bank details,
    # triggering the mandatory external-AI warning and optional "allow for the
    # future" confirmation on /godkjenning/.
    is_psd2: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # True when this waiting request reads Mottatt email documents or Søppelpost
    # (untrusted external mail content), offering an optional "allow for the
    # future" toggle on /godkjenning/.
    is_mottak_mail: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    label: Mapped[str] = mapped_column(String(255))
    note: Mapped[str | None] = mapped_column(Text)

    # The request, as sent. Empty for a filing.
    method: Mapped[str] = mapped_column(String(8), default="")
    path: Mapped[str] = mapped_column(String(512), default="")
    query: Mapped[str] = mapped_column(String(2048), default="")
    content_type: Mapped[str | None] = mapped_column(String(255))
    # The body of anything but a form: JSON, almost always.
    body: Mapped[bytes | None] = mapped_column(LargeBinary)
    # A multipart form's text fields, as JSON ``{"name": ["value", …]}``. Its
    # files are rows of AgentApprovalFile.
    form: Mapped[str | None] = mapped_column(Text)
    # Deterministic SHA-256 hex digest of the target record(s) at hold time so
    # an agent cannot silently mutate a draft invoice, quote, or payroll run
    # between hold and human approval (TOCTOU protection; zero PII).
    target_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # A filing: what, and for which period.
    filing_type: Mapped[str | None] = mapped_column(String(32))
    filing_year: Mapped[int | None] = mapped_column(Integer)
    filing_period: Mapped[int | None] = mapped_column(Integer)
    # Which of the company's meldinger, by its meldingskategori, when the
    # company files two (docs/integrations/mva.md, «Two returns»): a farm with
    # other business beside it has a «3. termin» in both, and the request has
    # to say which. NULL is the main melding, which is all a request made
    # before there could be two ever meant.
    filing_category: Mapped[str | None] = mapped_column(String(32))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    # Why it was declined, in the person's words, for the agent to read.
    decision_note: Mapped[str | None] = mapped_column(Text)
    # What the route answered when it ran: status and body (JSON, cut short).
    result_status: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[str | None] = mapped_column(Text)

    key: Mapped[AgentKey] = relationship()
    files: Mapped[list[AgentApprovalFile]] = relationship(
        back_populates="approval", order_by="AgentApprovalFile.id"
    )


class AgentApprovalFile(Base):
    """A file in a waiting request: part of its form, or a bilag added to it.

    ``attach`` tells the two apart. A file of the form is sent with the
    request when it runs. An attachment is a bilag the agent added to a
    waiting payment (``POST …/godkjenninger/{id}/vedlegg``), so the person sees
    the receipt in the same approval as the payment it documents; it is sent
    to the archive route the request's own route names, once the request has
    run and its voucher exists.

    ``content`` is emptied once the request leaves ``pending``: run, the file
    is in the bilag archive, which is where five years of keeping belong
    (bokføringsloven); declined, there is nothing to keep it for. The name and
    size stay, so the record still says what was sent.
    """

    __tablename__ = "agent_approval_file"
    __table_args__ = (Index("ix_agent_approval_file_approval_id", "approval_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    approval_id: Mapped[int] = mapped_column(ForeignKey("agent_approval.id", ondelete="CASCADE"))
    # The form field it came in, for a file of the form.
    field: Mapped[str] = mapped_column(String(64))
    attach: Mapped[bool] = mapped_column(Boolean, default=False)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(255))
    size: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    approval: Mapped[AgentApproval] = relationship(back_populates="files")
