"""External integration settings mixin (Peppol, ZTL Open Banking, commerce connectors, Brreg).

Kept in its own module so :mod:`myntos.core.config` stays modular while
preserving identical environment-variable names and defaults on :class:`Settings`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, SecretStr


class IntegrationSettingsMixin(BaseModel):
    """Peppol/Ademico, ZTL Open Banking, third-party commerce connectors, and Brreg settings."""

    # --- Ademico (the Peppol access point for sending and receiving EHF) ---
    # Optional like Løynd: without credentials and the environment token nothing
    # is sent or received, and the invoice page offers the XML to download as
    # before. Supports OAuth2 client credentials (preferred: ADEMICO_CLIENT_ID +
    # ADEMICO_CLIENT_SECRET + ADEMICO_TOKEN) and legacy Basic Auth (ADEMICO_USER
    # + ADEMICO_PASSWORD + ADEMICO_TOKEN). One account for the whole deployment;
    # each Myntos company is a legal entity under it, created when an admin
    # registers it (myntos.api.v1.peppol). Ademico Software is in Belgium and
    # hosts in the EEA: docs/integrations/peppol.md.
    ademico_client_id: str | None = None
    ademico_client_secret: SecretStr | None = None
    ademico_oauth2_token_url: str = "https://peppol-oauth2.ademico-software.com/oauth2/token"  # noqa: S105 - public OAuth2 token endpoint URL, not a secret
    ademico_oauth2_scope: str = "peppol/document"
    ademico_user: str | None = None
    ademico_password: SecretStr | None = None
    ademico_token: SecretStr | None = None
    # Explicit API base URL override. Left unset, OAuth2 uses
    # https://peppol-api.ademico-software.com and Basic Auth uses
    # https://peppol-api1.ademico-software.com/domibus (Ademico V2 splits hosts
    # by auth mechanism).
    ademico_api_base_url: str | None = None
    # OpenPeppol's production BDXL SML DNS zone, queried directly (public DNS
    # NAPTR + SMP HTTP metadata) to check whether a Norwegian buyer can receive
    # EHF before issuing an invoice. Test environments use
    # ``participant.sml.test.tech.peppol.org``.
    peppol_sml_zone: str = "participant.sml.prod.tech.peppol.org"
    # Ademico pushes every event (a delivery, a buyer's answer, a received EHF)
    # to ademico_webhook_url with Basic Auth: user "ademico", password this
    # secret. Ademico cannot sign a body, so this is all that tells its push
    # from anyone else's, and a push is read back from Ademico before it is
    # believed anyway (myntos.integrations.peppol_sync). Unset, the webhook
    # answers 503 and the sweep below carries everything, thirty minutes late.
    ademico_webhook_secret: SecretStr | None = None
    # What `python -m myntos.integrations.peppol_sync on` tells Ademico to call.
    # Leave unset to derive ``{public_api_url}/api/v1/webhooks/ademico``.
    ademico_webhook_url: str | None = None
    # The sweep behind the webhook: how often Myntos drains Ademico's pull
    # queue and checks its document list for anything no push brought. Not the
    # primary delivery path; wall-clock aligned at 30 min; 0 turns it off.
    peppol_sweep_interval_seconds: int = 1800

    # --- Open Banking / PSD2 (ZTL Payment V2, optional) ---
    # Explicit environment selection: credentials, consents, and resource IDs
    # never cross environments, and production hosts are never derived by
    # string-editing sandbox URLs.
    ztl_environment: Literal["sandbox", "production"] = "sandbox"
    ztl_partner_id: str | None = None
    ztl_client_id: str | None = None
    ztl_client_secret: SecretStr | None = None
    ztl_secret: SecretStr | None = None
    ztl_secret_key_id: str | None = None
    ztl_test_partner_id: str | None = None
    ztl_test_client_id: str | None = None
    ztl_test_secret: SecretStr | None = None
    ztl_test_secret_key_id: str | None = None
    # Optional explicit endpoint overrides; when unset, defaults follow
    # ``ztl_environment`` cleanly (sandbox vs production).
    ztl_api_base_url: str | None = None
    ztl_oidc_base_url: str | None = None
    ztl_onboarding_base_url: str | None = None
    ztl_oauth_scope: str | None = None
    # Inbound ZTL lifecycle webhooks (``POST /api/v1/webhooks/ztl``).
    # Signing secret is used as raw UTF-8 bytes for HMAC-SHA256 over
    # ``{timestamp}.{raw_body}`` (never Base64-decoded).
    ztl_webhook_signing_secret: SecretStr | None = None
    ztl_webhook_bearer_token: SecretStr | None = None
    ztl_webhook_tolerance_seconds: int = 300
    # Default target URL registered by ``python -m myntos.integrations.ztl_sync on``.
    # Leave unset to derive ``{public_api_url}/api/v1/webhooks/ztl``.
    ztl_webhook_url: str | None = None
    # Background recurring-invoice sweep cadence (seconds) for unattended
    # auto_utkast and auto_send templates; 0 disables the loop.
    recurring_invoice_sweep_interval_seconds: int = 1800
    # Background auto-purring sweep cadence (seconds) for enabled purreplan
    # schedules during daytime Oslo hours; 0 disables the loop.
    auto_purring_sweep_interval_seconds: int = 3600
    # Background ZTL sweep cadence (seconds) for polling non-final onboardings,
    # payments, consent expiries, and unattended AIS syncs; 0 disables the loop.
    ztl_sweep_interval_seconds: int = 3600

    # --- Third-party webshop, payment & POS connectors (koblinger) ---
    # Background commerce connector sweep cadence (seconds); wall-clock aligned
    # to UTC ticks so serverless Postgres sleeps between bursts; 0 disables.
    connector_sweep_interval_seconds: int = 3600
    # Optional platform OAuth 2.0 app credentials for third-party webshop/POS
    # connectors. All Wave-1 connectors work out of the box with merchant API
    # keys or signed webhooks when unset.
    shopify_client_id: str = ""
    shopify_client_secret: SecretStr = SecretStr("")
    stripe_connect_client_id: str = ""
    stripe_connect_client_secret: SecretStr = SecretStr("")
    zettle_client_id: str = ""
    zettle_client_secret: SecretStr = SecretStr("")
    sumup_client_id: str = ""
    sumup_client_secret: SecretStr = SecretStr("")

    # PSD2 RTS Art. 36(5): maximum unattended AIS syncs per Oslo calendar day
    # per connected bank account when the PSU is not present. Default 2 keeps
    # unattended traffic safely inside banks' 4/24h cap even when a bank counts
    # entries + balances as two separate accesses (2 x 2 = 4).
    ztl_auto_sync_max_per_day: int = 2
    # Optional comma-separated Oslo wall-clock times (HH:MM) for unattended AIS
    # syncs (e.g. ``00:15,12:15``; empty string disables fixed clock slots and
    # uses pure interval pacing). When unset, derives ``ztl_auto_sync_max_per_day``
    # evenly spaced Oslo slots anchored at 00:15 (default: 00:15 and 12:15) so
    # midnight 00:00 bank bookings settle before the overnight sync runs.
    ztl_auto_sync_times_oslo: str | None = None
    # Paid-plan enforcement for live PSD2 bank integration (which incurs
    # per-company onboarding/connectivity fees in production). Unset defaults
    # to ``True`` in production and ``False`` in sandbox.
    ztl_require_paid_plan: bool | None = None
    # Pay-per-payment transaction fees (NOK excl. VAT, 25% MVA added on the
    # monthly section 5-1 invoice once closed-month unbilled fees reach the
    # threshold). International payments are free (0.00 NOK).
    ztl_domestic_payment_fee_nok: Decimal = Decimal("2.50")
    ztl_payroll_payment_fee_nok: Decimal = Decimal("5.00")
    ztl_international_payment_fee_nok: Decimal = Decimal("0.00")
    ztl_fee_billing_threshold_nok: Decimal = Decimal("100.00")
    # Explicit billing agreement requirement before initiating or approving
    # outgoing PSD2 payments. Unset follows ``ztl_paid_plan_required`` (True in
    # production, False in sandbox).
    ztl_require_fee_agreement: bool | None = None

    @property
    def ztl_paid_plan_required(self) -> bool:
        """Whether live ZTL PSD2 operations require a paid subscription tier."""
        if self.ztl_require_paid_plan is not None:
            return self.ztl_require_paid_plan
        return self.ztl_environment == "production"

    @property
    def ztl_fee_agreement_required(self) -> bool:
        """Whether outgoing PSD2 payments require an accepted fee billing agreement."""
        if self.ztl_require_fee_agreement is not None:
            return self.ztl_require_fee_agreement
        return self.ztl_paid_plan_required

    @property
    def ztl_webhook_configured(self) -> bool:
        """Whether an HMAC signing secret is set for inbound ZTL webhooks."""
        return bool(
            self.ztl_webhook_signing_secret is not None
            and self.ztl_webhook_signing_secret.get_secret_value().strip()
        )

    @property
    def effective_ademico_webhook_url(self) -> str:
        """Ademico Peppol webhook target URL (explicit setting, else derived API URL)."""
        if self.ademico_webhook_url:
            return self.ademico_webhook_url.strip()
        from myntos.core import brand

        return f"{brand.public_api_url(self)}/api/v1/webhooks/ademico"  # type: ignore[arg-type]

    @property
    def effective_ztl_webhook_url(self) -> str:
        """ZTL Open Banking webhook target URL (explicit setting, else derived API URL)."""
        if self.ztl_webhook_url:
            return self.ztl_webhook_url.strip()
        from myntos.core import brand

        return f"{brand.public_api_url(self)}/api/v1/webhooks/ztl"  # type: ignore[arg-type]

    # --- Enhetsregisteret (Brønnøysundregistrene) ---
    # Open data, no credentials. Configurable only so tests can point it at a
    # stub instead of the real register.
    brreg_api_base_url: str = "https://data.brreg.no/enhetsregisteret/api"
    brreg_regnskap_api_base_url: str = "https://data.brreg.no/regnskapsregisteret/regnskap"
