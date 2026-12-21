"""Pydantic request and response schemas for ID-porten / Altinn ``/skatt`` routes."""

from __future__ import annotations

from pydantic import BaseModel, Field

from myntos.auth.idporten.client import IdPortenPurpose


class MobileIdPortenStartRequest(BaseModel):
    """Optional purpose narrowing the scopes asked of ID-porten from mobile."""

    purpose: IdPortenPurpose | None = None


class MobileIdPortenStartResponse(BaseModel):
    """One-time launch URL for completing ID-porten in a mobile auth sheet."""

    launch_url: str
    callback_url: str
    expires_at: str


class GovernmentLoginStatus(BaseModel):
    """What the frontend needs to decide whether to offer a submission."""

    # False when ID-porten or the token key is unconfigured. The UI must not
    # offer a login it cannot complete.
    available: bool
    # Whether a usable authorization exists right now (matching ``purpose`` when
    # the caller asked for a specific purpose).
    logged_in: bool
    # Ordered list of ID-porten purposes covered across all live unspent logins
    # currently held by this user (e.g. ``["identitet", "bekreft"]``).
    purposes: list[str] = Field(default_factory=list)
    # The person who authorized, when there is one. Shown so a user can see
    # *who* is about to file - a regnskapsforer may hold several logins.
    pid: str | None = None
    acr: str | None = None
    expires_at: str | None = None
    # The durable link, which outlives the authorization above. ``linked`` stays
    # true after the token expires: the question "have you shown us who you
    # are" has a different answer from "can you file right now", and the
    # interface asks both.
    linked: bool = False
    # The name ID-porten gave, when the deployment requests the ``profile``
    # scope. Null otherwise, and the interface says "bekreftet" without a name
    # rather than inventing one.
    linked_name: str | None = None
    linked_at: str | None = None


class AuthorizedPartyResponse(BaseModel):
    """One company the logged-in person may report for.

    Deliberately narrower than what Altinn returns. Three things are dropped on
    the way through:

    - **``personId``.** Altinn lists person parties too, and identifies them by
      fødselsnummer. A picker of companies has no use for one, and a
      fødselsnummer that reaches a browser is a fødselsnummer in a screenshot,
      a bug report and a proxy log.
    - **Parties with no organisasjonsnummer.** Myntos keeps books for entities
      that have one. Everything else in the list is a person, and a person's
      skattemelding is not a set of books.
    - **Parties the person cannot actually act for**: the hierarchy
      placeholders Altinn includes solely so a tree can be drawn
      (``onlyHierarchyElementWithNoAccess``). Offering those would be offering
      a 403 dressed up as a choice. Deleted organizations the person still
      holds rights for *are* kept, marked with ``is_deleted=True``, because a
      dissolved company still owes its final skattemelding (forhåndsfastsetting).

    ``roles`` is passed on as Altinn's own role codes (``DAGL``, ``REGN``,
    ``LEDE``...), kept for backward compatibility alongside Altinn 3
    ``access_packages`` (tilgangspakker). Untranslated on purpose: both are
    what Altinn shows the same person in its own interface, and a helpful
    paraphrase here would be a second vocabulary for one fact. From 2026-12-01
    Altinn roles stop counting in access checks and tilgangspakker replace
    them, so a party may carry ``access_packages`` with an empty ``roles``
    list.
    """

    orgnr: str
    name: str
    # Altinn's own key for the party. The instance a filing eventually lands in
    # is created under it, so it travels with the choice rather than being
    # looked up again later.
    party_id: int
    # "AS", "ENK", "BEDR"... the same code Enhetsregisteret uses, when Altinn
    # knows it. Shown next to the name because a main unit and its subunit
    # frequently share one.
    unit_type: str | None
    # The main unit this is a subunit of, when it is one. A regnskapsfører
    # engaged for one department of a group needs to see which.
    parent_orgnr: str | None
    roles: list[str] = Field(
        description=(
            "Altinn role codes held for this party (for example DAGL, REGN, LEDE). "
            "Kept untranslated for backward compatibility alongside Altinn 3 "
            "access_packages (tilgangspakker)."
        ),
    )
    access_packages: list[str] = Field(
        default_factory=list,
        description=(
            "Altinn 3 access packages (tilgangspakker) held for this party "
            "(for example merverdiavgift, skatt-naering). Tilgangspakker replace "
            "Altinn roles in access checks from 2026-12-01, so a party may have "
            "access_packages even when roles is empty."
        ),
    )
    is_deleted: bool = Field(
        default=False,
        description=(
            "True when Altinn marks this company as deleted (isDeleted). Kept "
            "so dissolved companies can still be set up and confirmed for "
            "their final tax return, while being clearly marked in the picker."
        ),
    )
    # True when another organization has already confirmed ownership of this
    # orgnr: the "selskapet har allerede et regnskap registrert" case. Said
    # here, next to the choice, so the person is warned when they pick it
    # rather than when the confirmation asks afterwards. Which organization
    # holds the claim is never disclosed: the
    # caller is not a member of it, and the way in is to ask them, not us.
    claimed: bool = False


class DelegatedClientResponse(BaseModel):
    """One client organisation delegated to the signed-in person in Altinn."""

    orgnr: str
    name: str
    unit_type: str | None = None
    provider_name: str | None = None
    provider_orgnr: str | None = None
    access_packages: list[str] = Field(
        default_factory=list,
        description="Altinn 3 access packages (tilgangspakker) delegated for this client.",
    )
    roles: list[str] = Field(
        default_factory=list,
        description="Altinn role codes delegated for this client, when present.",
    )
    already_in_myntos: bool = False
    company_id: int | None = None
