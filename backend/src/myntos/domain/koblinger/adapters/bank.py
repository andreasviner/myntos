"""What a bank must offer to sync straight into ``/bank/``.

A bank connector delivers booked movements and balances, not webshop settlements.
The next bank is one subclass of :class:`BankConnectorAdapter` with three fetch
methods, plus its line in the registry. Everything else is the same for every bank
and lives outside the adapter: matching the bank's accounts to the company's,
currency, deduplication, the archived statement and KID settling in
:mod:`myntos.domain.koblinger.bank_connection_sync`, and what the rest of Myntos may
say about the account in :mod:`myntos.domain.bank.service.sources`.
"""

from __future__ import annotations

import re
from abc import abstractmethod
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

import httpx

from myntos.domain.koblinger.adapters.base import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorFieldSpec,
)
from myntos.domain.koblinger.canonical import AuthMode, CanonicalCommerceEvent
from myntos.domain.koblinger.errors import InvalidConnectorConfigError
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import BANK_ACCOUNT

_SEPARATORS_RE = re.compile(r"[\s.\-]")
_NORWEGIAN_IBAN_RE = re.compile(r"^NO\d{2}(?=\d{11}$)", re.IGNORECASE)


def normalize_account_number(raw: Any) -> str | None:
    """Reduce a Norwegian account number or IBAN to compact digits, when there is one."""
    if raw is None:
        return None
    return _NORWEGIAN_IBAN_RE.sub("", _SEPARATORS_RE.sub("", str(raw).strip())) or None


@dataclass(frozen=True)
class BankFeedAccount:
    """One account the bank lets this connection read."""

    #: Compact digits (:func:`normalize_account_number`), compared with the company's accounts.
    account_number: str
    #: How the bank's own API names the account, when that is not the account number.
    external_id: str
    name: str
    account_type: str | None = None
    currency: str = "NOK"
    #: The booked balance right now. Set it only when the bank says it includes every
    #: booked transaction and nothing more; leave it out when in doubt.
    current_balance: Decimal | None = None


@dataclass(frozen=True)
class BankFeedTransaction:
    """One booked movement. ``amount`` is positive; ``direction`` says which way it went."""

    booking_date: date
    direction: CashFlowDirection
    amount: Decimal
    currency: str = "NOK"
    #: The bank's stable id for the movement, the key that recognises it on the next sync.
    id: str | None = None
    value_date: date | None = None
    counterparty_name: str | None = None
    #: The text a person recognises the movement by.
    message: str | None = None
    #: Further texts, most telling first. Repeated ones are dropped by the sync.
    details: tuple[str | None, ...] = ()
    kid: str | None = None
    end_to_end_id: str | None = None
    #: What was paid in another currency before the bank converted it (a card purchase abroad).
    original_amount: Decimal | None = None
    original_currency: str | None = None
    #: The bank's own record, archived unchanged as documentation.
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BankFeedBatch:
    """The booked movements of one account over a period."""

    booked: tuple[BankFeedTransaction, ...]
    #: Reservations and incomplete records left out, so the sync can say how many.
    skipped_unbooked: int = 0


@dataclass(frozen=True)
class BankFeedBalance:
    """The bank's own booked balance at the start and end of one day."""

    as_of_date: date
    opening: Decimal | None
    closing: Decimal | None


def bank_config_fields(
    bank_name: str, *, placeholder: str = "1234.56.00000"
) -> tuple[ConnectorFieldSpec, ...]:
    """The two optional choices every bank connection has, worded with the bank's name."""
    return (
        ConnectorFieldSpec(
            key="account_number",
            label_nb=f"Kontonummer i {bank_name} (valgfritt)",
            label_en=f"{bank_name} account number (optional)",
            kind="text",
            required=False,
            placeholder=placeholder,
            help_nb=(
                f"La stå tomt for å synkronisere alle {bank_name}-kontoer som er registrert på "
                "selskapet. Oppgi 11 sifre for å begrense til en bestemt konto."
            ),
            help_en=(
                f"Leave blank to sync all {bank_name} accounts registered on this company. "
                "Enter 11 digits to limit syncing to a single account."
            ),
            resets_sync_cursor=True,
        ),
        ConnectorFieldSpec(
            key="bank_account_code",
            label_nb="Hovedbokskonto for bank (valgfritt)",
            label_en="Bank general ledger account (optional)",
            kind="text",
            required=False,
            default=BANK_ACCOUNT,
            placeholder=BANK_ACCOUNT,
            help_nb=(
                "Standard er 1920 (Bankinnskudd). Brukes som reserve dersom selskapet "
                "bare har en bankkonto uten direkte kontonummertreff."
            ),
            help_en=(
                "Defaults to 1920 (Bank deposits). Used as fallback if the company has "
                "a single bank account without an exact account number match."
            ),
        ),
    )


class BankConnectorAdapter(BaseConnectorAdapter):
    """Base class for every :attr:`~ConnectorCategory.BANK` connector.

    Give the manifest ``config_fields=bank_config_fields(name)``, set
    :attr:`api_version` and implement the three ``fetch_account*`` methods. They
    raise :class:`ConnectorAuthError` when the bank refuses the credentials and
    :class:`ConnectorSyncError` for any other failure, never a raw HTTP error text.
    """

    #: The version of the bank's API, for example ``v2``.
    api_version: str

    @property
    def statement_format(self) -> str:
        """The label stored on every statement from this bank (at most 16 characters).

        It is how Myntos later knows where a statement came from, so a bank that has
        gone live must keep it.
        """
        return f"{self.manifest.slug}-{self.api_version}"

    def statement_reference(self, account_number: str) -> str:
        """Which of the bank's accounts a statement was fetched from."""
        return f"{self.manifest.slug.upper()}-{account_number}"

    @abstractmethod
    async def fetch_accounts(
        self,
        *,
        credentials: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> list[BankFeedAccount]:
        """Every account the credentials give access to."""

    @abstractmethod
    async def fetch_account_transactions(
        self,
        *,
        credentials: dict[str, Any],
        account: BankFeedAccount,
        start_date: date,
        end_date: date,
        http_client: httpx.AsyncClient,
    ) -> BankFeedBatch:
        """All booked movements on ``account`` in ``[start_date, end_date]``, both included."""

    @abstractmethod
    async def fetch_account_balance(
        self,
        *,
        credentials: dict[str, Any],
        account: BankFeedAccount,
        as_of_date: date,
        http_client: httpx.AsyncClient,
    ) -> BankFeedBalance | None:
        """The booked balance on ``as_of_date``, or ``None`` when the bank has none to give."""

    def selected_account_number(self, config: dict[str, Any]) -> str | None:
        """The one account the connection is limited to, or ``None`` for all of them."""
        return normalize_account_number(config.get("account_number"))

    def select_accounts(
        self, accounts: list[BankFeedAccount], *, config: dict[str, Any]
    ) -> list[BankFeedAccount]:
        """Keep the account the connection is limited to, or refuse when the bank lacks it."""
        wanted = self.selected_account_number(config)
        if wanted is None:
            return accounts
        selected = [account for account in accounts if account.account_number == wanted]
        if selected:
            return selected
        name = self.manifest.name
        if not accounts:
            raise InvalidConnectorConfigError(f"Fant ingen kontoer i {name} for denne tilkoblingen")
        available = ", ".join(format_bank_account(acc.account_number) for acc in accounts[:5])
        raise InvalidConnectorConfigError(
            f"Fant ikke kontonummer {format_bank_account(wanted)} i {name} (fant: {available})"
        )

    def validate_inputs(
        self,
        *,
        auth_mode: AuthMode,
        credentials: dict[str, Any],
        config: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        clean_creds, clean_cfg = super().validate_inputs(
            auth_mode=auth_mode, credentials=credentials, config=config
        )
        number = normalize_account_number(clean_cfg.pop("account_number", None))
        if number is not None:
            if not (number.isascii() and number.isdigit() and len(number) == 11):
                raise InvalidConnectorConfigError(
                    f"Kontonummer i {self.manifest.name} må bestå av 11 sifre (norsk kontonummer)"
                )
            clean_cfg["account_number"] = number

        gl_account = str(clean_cfg.get("bank_account_code") or "").strip() or BANK_ACCOUNT
        if not (gl_account.isascii() and gl_account.isdigit() and len(gl_account) == 4):
            raise InvalidConnectorConfigError(
                "Hovedbokskonto for bank må bestå av fire sifre (for eksempel 1920)"
            )
        clean_cfg["bank_account_code"] = gl_account
        return clean_creds, clean_cfg

    async def test_connection(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> ConnectionTestResult:
        """List the accounts, and check that the chosen one is among them."""
        name = self.manifest.name
        accounts = await self.fetch_accounts(credentials=credentials, http_client=http_client)
        self.select_accounts(accounts, config=config)
        count = len(accounts)
        details = {
            "account_count": count,
            "accounts": [
                {
                    "account_number": acc.account_number,
                    "name": acc.name,
                    "type": acc.account_type,
                }
                for acc in accounts
            ],
        }
        if not accounts:
            return ConnectionTestResult(
                ok=True,
                message_nb=f"Tilkoblet {name} (0 kontoer funnet).",
                message_en=f"Connected to {name} (0 accounts found).",
                account_label=name,
                details=details,
            )
        joined = ", ".join(format_bank_account(acc.account_number) for acc in accounts[:4])
        more = count > 4
        return ConnectionTestResult(
            ok=True,
            message_nb=(
                f"Tilkoblet {name} ({count} {'konto' if count == 1 else 'kontoer'} funnet: "
                f"{joined}{' m.fl.' if more else ''})."
            ),
            message_en=(
                f"Connected to {name} ({count} {'account' if count == 1 else 'accounts'} found: "
                f"{joined}{' etc.' if more else ''})."
            ),
            account_label=f"{name} ({accounts[0].name})",
            details=details,
        )

    async def fetch_events(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        since: date,
        until: date,
        http_client: httpx.AsyncClient,
    ) -> list[CanonicalCommerceEvent]:
        """Always empty: a bank has statements, not settlements to stage on ``/oppgjor/``."""
        del credentials, config, since, until, http_client
        return []
