"""Discovery, company onboarding, bank consents, and AIS accounts/entries endpoints for ZTL V2."""

from __future__ import annotations

import time
from datetime import date
from typing import Any

from myntos.domain.bank.errors import OpenBankingNotFoundError, OpenBankingRemoteError
from myntos.domain.ledger.posting import ORE, ZERO

from .errors import (
    _is_company_already_exists_detail,
    _parse_constraint,
    _parse_date,
    _parse_decimal,
    _parse_error_detail,
    _parse_sca,
    _redact_log_message,
    _safe_country_code,
    _safe_path_segment,
    _validate_https_url,
)
from .transport import _ZtlTransportBase
from .types import (
    _BANK_CACHE_TTL_SECONDS,
    PsuContext,
    ZtlAccount,
    ZtlAccountBalance,
    ZtlAccountEntry,
    ZtlBankBranch,
    ZtlConsentResponse,
    ZtlOnboardedCompany,
    ZtlOnboardingInitiation,
    ZtlOnboardingSigner,
    ZtlOnboardingStatus,
    ZtlSupportedBank,
    ZtlSupportedCompanyType,
    logger,
)


class _ZtlAisMixin(_ZtlTransportBase):
    """Discovery, company onboarding, BankID consent, and AIS accounts/balances/transactions."""

    # --- Discovery: banks, countries, currencies, requirements ------------------

    async def list_supported_banks(
        self, country_code: str = "NO", *, force_refresh: bool = False
    ) -> tuple[ZtlSupportedBank, ...]:
        cc = _safe_country_code(country_code)
        creds = self._require_credentials()
        cache_key = (creds.environment, cc)
        now = time.monotonic()
        if not force_refresh and cache_key in self._banks_cache:
            exp, cached = self._banks_cache[cache_key]
            if now < exp:
                return cached

        raw, _ = await self._request(
            "GET",
            f"/api/v2/banks/{cc}/supported",
            action_nb="henting av støttede banker",
        )
        if not isinstance(raw, list):
            raise OpenBankingRemoteError("ZTL Payment returnerte en ugyldig bankliste.")

        banks: list[ZtlSupportedBank] = []
        for row in raw:
            if not isinstance(row, dict):
                continue
            bic = str(row.get("bic") or "").strip().upper()
            name = str(row.get("name") or "").strip()
            if not bic or not name:
                continue
            products = tuple(str(p).strip() for p in (row.get("supportedProducts") or []) if p)
            branches_raw = row.get("branches") or []
            branches: list[ZtlBankBranch] = []
            if isinstance(branches_raw, list):
                for b in branches_raw:
                    if isinstance(b, dict) and b.get("branch"):
                        branches.append(
                            ZtlBankBranch(
                                name=str(b.get("name") or b["branch"]).strip(),
                                branch=str(b["branch"]).strip(),
                                constraints=_parse_constraint(b.get("constraints")),
                            )
                        )
            banks.append(
                ZtlSupportedBank(
                    bic=bic,
                    country_code=str(row.get("countryCode") or cc).strip().upper(),
                    name=name,
                    supported_products=products,
                    constraints=_parse_constraint(row.get("constraints")),
                    platform=str(row["platform"]).strip() if row.get("platform") else None,
                    bank_alliance=(
                        str(row["bankAlliance"]).strip() if row.get("bankAlliance") else None
                    ),
                    branches=tuple(branches),
                )
            )
        banks.sort(key=lambda b: b.name.lower())
        result = tuple(banks)
        self._banks_cache[cache_key] = (now + _BANK_CACHE_TTL_SECONDS, result)
        return result

    async def list_countries(self) -> list[dict[str, str]]:
        raw, _ = await self._request("GET", "/api/country", action_nb="henting av støttede land")
        if not isinstance(raw, list):
            return []
        return [
            {
                "country_code": str(r.get("countryCode") or "").upper(),
                "country_name": str(r.get("countryName") or ""),
            }
            for r in raw
            if isinstance(r, dict) and r.get("countryCode")
        ]

    async def list_currencies(self) -> list[dict[str, Any]]:
        raw, _ = await self._request(
            "GET", "/api/currencies", action_nb="henting av støttede valutaer"
        )
        if not isinstance(raw, list):
            return []
        out: list[dict[str, Any]] = []
        for r in raw:
            if not isinstance(r, dict) or not r.get("code"):
                continue
            out.append(
                {
                    "code": str(r["code"]).upper(),
                    "currency_name": str(r.get("currencyName") or r["code"]),
                    "iso_scale": int(r.get("isoScale") or 2),
                    "symbol": str(r.get("symbol") or r["code"]),
                    "max_forward_transaction_amount": str(
                        _parse_decimal(r.get("maxForwardTransactionAmount")) or ZERO
                    ),
                }
            )
        return out

    async def get_country_payment_requirements(self, country_code: str) -> dict[str, Any]:
        cc = _safe_country_code(country_code)
        raw, _ = await self._request(
            "GET",
            f"/api/country/{cc}/paymentrequirement",
            action_nb="henting av betalingskrav for mottakerland",
        )
        return raw if isinstance(raw, dict) else {}

    async def list_regulatory_reporting_codes(
        self, country_code: str = "NO"
    ) -> list[dict[str, Any]]:
        cc = _safe_country_code(country_code)
        raw, _ = await self._request(
            "GET",
            f"/api/v2/payments/regulatory-reporting/codes/{cc}",
            action_nb="henting av rapporteringskoder for utenlandsbetaling",
        )
        return raw if isinstance(raw, list) else []

    async def list_supported_company_types(
        self, country_code: str = "NO", *, force_refresh: bool = False
    ) -> tuple[ZtlSupportedCompanyType, ...]:
        cc = _safe_country_code(country_code)
        creds = self._require_credentials()
        cache_key = (creds.environment, cc)
        now = time.monotonic()
        if not force_refresh and cache_key in self._company_types_cache:
            exp, cached = self._company_types_cache[cache_key]
            if now < exp:
                return cached

        raw, _ = await self._request(
            "GET",
            f"/api/companies/supported/{cc}",
            action_nb="henting av støttede selskapsformer",
        )
        if not isinstance(raw, list):
            return ()
        out: list[ZtlSupportedCompanyType] = []
        for item in raw:
            if not isinstance(item, dict) or not item.get("code"):
                continue
            out.append(
                ZtlSupportedCompanyType(
                    code=str(item["code"]).strip(),
                    description=str(item.get("description") or "").strip(),
                )
            )
        result = tuple(out)
        self._company_types_cache[cache_key] = (now + _BANK_CACHE_TTL_SECONDS, result)
        return result

    async def list_onboarded_companies(self) -> list[ZtlOnboardedCompany]:
        """List companies onboarded under this ZTL partner (``GET /api/companies``)."""
        raw, _ = await self._request(
            "GET",
            "/api/companies",
            action_nb="henting av onboardede selskaper",
        )
        if not isinstance(raw, list):
            return []
        out: list[ZtlOnboardedCompany] = []
        for item in raw:
            if not isinstance(item, dict) or not item.get("organizationNumber"):
                continue
            out.append(
                ZtlOnboardedCompany(
                    organization_number=str(item["organizationNumber"]).strip(),
                    active_subscription=bool(item.get("activeSubscription", False)),
                )
            )
        return out

    async def activate_company_subscription(
        self, *, country_code: str, organization_number: str
    ) -> str | None:
        """Activate per-company ZTL subscription via
        ``PATCH /api/companies/subscription/activate/{countryCode}/{organizationNumber}``.
        """
        cc = _safe_country_code(country_code)
        orgnr = _safe_path_segment(organization_number, label="organisasjonsnummer")
        _, req_id = await self._request(
            "PATCH",
            f"/api/companies/subscription/activate/{cc}/{orgnr}",
            action_nb="aktivering av ZTL-abonnement",
            expect_no_content=True,
        )
        return req_id

    async def cancel_company_subscription(
        self, *, country_code: str, organization_number: str
    ) -> str | None:
        """Cancel per-company ZTL subscription via
        ``PATCH /api/companies/subscription/cancel/{countryCode}/{organizationNumber}``.
        """
        cc = _safe_country_code(country_code)
        orgnr = _safe_path_segment(organization_number, label="organisasjonsnummer")
        _, req_id = await self._request(
            "PATCH",
            f"/api/companies/subscription/cancel/{cc}/{orgnr}",
            action_nb="avslutning av ZTL-abonnement",
            expect_no_content=True,
        )
        return req_id

    # --- Company Onboarding -----------------------------------------------------

    async def initiate_onboarding(
        self,
        *,
        country_code: str,
        organization_number: str,
        redirect_url: str,
    ) -> ZtlOnboardingInitiation:
        raw, req_id = await self._request(
            "POST",
            "/onboarding",
            action_nb="oppstart av selskapsgodkjenning (onboarding)",
            json_body={
                "country": country_code.strip().upper(),
                "organizationNumber": organization_number.strip(),
                "redirectUrl": redirect_url,
            },
        )
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("url"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig onboarding-svar.")
        return ZtlOnboardingInitiation(
            onboarding_id=str(raw["id"]).strip(),
            url=_validate_https_url(str(raw["url"]), label="onboarding"),
            ztl_request_id=req_id,
        )

    async def register_company_ais_only(
        self,
        *,
        country_code: str,
        organization_number: str,
    ) -> str | None:
        """Register a company for Account Information Services (AIS) only via
        ``POST /onboarding/registration`` (HTTP 201, no signing redirect).

        ZTL's welcome service retains an organisation number once full
        ``POST /onboarding`` has ever been initiated (even after cancellation)
        and answers ``POST /onboarding/registration`` with HTTP 400
        ``{"message": "Company already exists"}`` (or HTTP 409). That expected
        registry conflict is translated to ``409 open_banking_conflict`` upstream,
        so it is logged at WARNING instead of ERROR while every other failure
        stays at ERROR.
        """
        action_nb = "registrering for kun kontoinformasjon (AIS)"
        response, req_id, creds = await self._send_request(
            "POST",
            "/onboarding/registration",
            action_nb=action_nb,
            json_body={
                "country": country_code.strip().upper(),
                "organizationNumber": organization_number.strip(),
            },
        )
        if 200 <= response.status_code < 300:
            return req_id

        last_error = _parse_error_detail(response)
        if response.status_code in (400, 409) and _is_company_already_exists_detail(last_error):
            logger.warning(
                "ZTL API POST /onboarding/registration refused existing company (%s): "
                "HTTP %d failure=%s reason=%s ztl-request-id=%s",
                creds.environment,
                last_error.http_status,
                last_error.failure_code or "none",
                _redact_log_message(last_error.message),
                last_error.ztl_request_id or "none",
            )
        else:
            logger.error(
                "ZTL API %s %s failed (%s): HTTP %d failure=%s reason=%s ztl-request-id=%s",
                "POST",
                "/onboarding/registration",
                creds.environment,
                last_error.http_status,
                last_error.failure_code or "none",
                _redact_log_message(last_error.message),
                last_error.ztl_request_id or "none",
            )
        self._raise_for_ztl_error(last_error, action_nb=action_nb)
        raise OpenBankingRemoteError(f"Uventet feil fra ZTL Payment ved {action_nb}.")

    async def get_onboarding_status(self, onboarding_id: str) -> ZtlOnboardingStatus:
        raw, req_id = await self._request(
            "GET",
            f"/onboarding/{_safe_path_segment(onboarding_id, label='onboarding-ID')}/status",
            action_nb="statusoppslag på onboarding",
        )
        return self._parse_onboarding_status(raw, req_id)

    async def get_onboarding_status_by_orgnr(
        self, *, country_code: str, organization_number: str
    ) -> ZtlOnboardingStatus:
        raw, req_id = await self._request(
            "GET",
            "/onboarding/status",
            action_nb="statusoppslag på onboarding via organisasjonsnummer",
            params={
                "country": country_code.strip().upper(),
                "organizationNumber": organization_number.strip(),
            },
        )
        return self._parse_onboarding_status(raw, req_id)

    def _parse_onboarding_status(self, raw: Any, req_id: str | None) -> ZtlOnboardingStatus:
        if not isinstance(raw, dict) or not raw.get("status"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig onboarding-statussvar."
            )
        signing_raw = raw.get("signingStatus")
        signing_status: str | None = None
        signers: list[ZtlOnboardingSigner] = []
        if isinstance(signing_raw, dict):
            signing_status = (
                str(signing_raw["onboardingSigningStatus"]).strip()
                if signing_raw.get("onboardingSigningStatus")
                else None
            )
            for s in signing_raw.get("signers") or []:
                if not isinstance(s, dict):
                    continue
                signing_url_raw = str(s.get("signingUrl") or "").strip()
                safe_signing_url: str | None = None
                if signing_url_raw:
                    try:
                        safe_signing_url = _validate_https_url(
                            signing_url_raw, label="signer-lenke"
                        )
                    except OpenBankingRemoteError:
                        safe_signing_url = None
                doc_sig = s.get("documentSignature")
                signed_time = (
                    str(doc_sig.get("signedTime"))
                    if isinstance(doc_sig, dict) and doc_sig.get("signedTime")
                    else None
                )
                # Intentionally omit personalNumber so national IDs are never stored or echoed.
                signers.append(
                    ZtlOnboardingSigner(
                        name=str(s.get("name") or "Signatar").strip(),
                        status=str(s.get("status") or "Unsigned").strip(),
                        signing_url=safe_signing_url,
                        signed_time=signed_time,
                    )
                )
        return ZtlOnboardingStatus(
            status=str(raw["status"]).strip(),
            signing_status=signing_status,
            signers=tuple(signers),
            ztl_request_id=req_id,
        )

    async def cancel_onboarding(self, onboarding_id: str) -> str | None:
        _, req_id = await self._request(
            "POST",
            f"/onboarding/{_safe_path_segment(onboarding_id, label='onboarding-ID')}/cancel",
            action_nb="avbryting av onboarding",
            expect_no_content=True,
        )
        return req_id

    async def enable_international_payments(
        self,
        *,
        country_code: str,
        organization_number: str,
        redirect_url: str,
    ) -> tuple[str | None, str | None]:
        raw, req_id = await self._request(
            "POST",
            "/onboarding/enable-international-payments",
            action_nb="aktivering av utenlandsbetalinger",
            json_body={
                "country": country_code.strip().upper(),
                "organizationNumber": organization_number.strip(),
                "redirectUrl": redirect_url,
            },
        )
        url: str | None = None
        if isinstance(raw, dict) and raw.get("url"):
            url = _validate_https_url(str(raw["url"]), label="utenlandsbetaling-onboarding")
        return url, req_id

    async def get_international_payments_status(
        self, *, country_code: str, organization_number: str
    ) -> tuple[str | None, str | None]:
        raw, req_id = await self._request(
            "GET",
            "/onboarding/international-payments-enablement/status",
            action_nb="status for utenlandsbetalinger",
            params={
                "country": country_code.strip().upper(),
                "organizationNumber": organization_number.strip(),
            },
        )
        if isinstance(raw, dict) and raw.get("status"):
            return str(raw["status"]).strip(), req_id
        return None, req_id

    # --- Bank Consent -----------------------------------------------------------

    async def create_consent(
        self,
        *,
        user_id: str,
        bic: str,
        callback_url: str,
        organization_number: str,
        psu: PsuContext,
        preferred_sca_method: str = "Redirect",
        bank_branch: str | None = None,
        usage: str = "BUSINESS",
    ) -> ZtlConsentResponse:
        body: dict[str, Any] = {
            "userId": user_id.strip(),
            "bic": bic.strip().upper(),
            "callbackUrl": callback_url,
            "organizationNumber": organization_number.strip(),
            "preferredScaMethod": preferred_sca_method,
            "usage": usage.strip().upper(),
        }
        if bank_branch:
            body["bankBranch"] = bank_branch.strip()
        raw, req_id = await self._request(
            "POST",
            "/api/v2/consents",
            action_nb="opprettelse av banksamtykke",
            json_body=body,
            psu=psu,
        )
        return self._parse_consent_response(raw, req_id)

    async def get_consent(
        self,
        *,
        consent_id: str,
        psu: PsuContext | None = None,
    ) -> ZtlConsentResponse:
        raw, req_id = await self._request(
            "GET",
            "/api/v2/consents",
            action_nb="henting av samtykkestatus",
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        return self._parse_consent_response(raw, req_id)

    async def revoke_consent(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
    ) -> str | None:
        _, req_id = await self._request(
            "DELETE",
            "/api/v2/consents",
            action_nb="tilbakekalling av banksamtykke",
            extra_headers={"consent-id": consent_id},
            psu=psu,
            expect_no_content=True,
        )
        return req_id

    def _parse_consent_response(self, raw: Any, req_id: str | None) -> ZtlConsentResponse:
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("status"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig samtykkesvar.")
        return ZtlConsentResponse(
            consent_id=str(raw["id"]).strip(),
            status=str(raw["status"]).strip(),
            sca=_parse_sca(raw.get("sca")),
            valid_until=_parse_date(raw.get("validUntil")),
            ztl_request_id=req_id,
        )

    # --- Accounts, Balances & Transactions (AIS) --------------------------------

    async def list_accounts(
        self,
        *,
        consent_id: str,
        psu: PsuContext | None = None,
    ) -> tuple[list[ZtlAccount], str | None]:
        raw, req_id = await self._request(
            "GET",
            "/api/v2/accounts",
            action_nb="henting av bankkontoer",
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        rows = raw.get("accounts") if isinstance(raw, dict) else []
        if not isinstance(rows, list):
            rows = []
        accounts: list[ZtlAccount] = []
        for item in rows:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            accounts.append(
                ZtlAccount(
                    account_id=str(item["id"]).strip(),
                    name=str(item["name"]).strip() if item.get("name") else None,
                    bic=str(item["bic"]).strip().upper() if item.get("bic") else None,
                    bban=str(item["bban"]).strip() if item.get("bban") else None,
                    iban=str(item["iban"]).strip().upper() if item.get("iban") else None,
                    country=str(item["country"]).strip().upper() if item.get("country") else None,
                    account_type=str(item["type"]).strip() if item.get("type") else None,
                    currency=str(item.get("currency") or "NOK").strip().upper(),
                    owner_name=str(item["ownerName"]).strip() if item.get("ownerName") else None,
                )
            )
        return accounts, req_id

    async def get_account_balance(
        self,
        *,
        consent_id: str,
        account_id: str,
        psu: PsuContext | None = None,
    ) -> ZtlAccountBalance:
        raw, req_id = await self._request(
            "GET",
            f"/api/v2/accounts/{_safe_path_segment(account_id, label='konto-ID')}/balance",
            action_nb="henting av kontosaldo",
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        bal = raw.get("balance") if isinstance(raw, dict) else {}
        booked = bal.get("booked") if isinstance(bal, dict) else None
        avail = bal.get("available") if isinstance(bal, dict) else None
        return ZtlAccountBalance(
            account_id=str(raw.get("id") or account_id) if isinstance(raw, dict) else account_id,
            booked_amount=_parse_decimal(booked.get("amount"))
            if isinstance(booked, dict)
            else None,
            booked_currency=(
                str(booked["currency"]).strip().upper()
                if isinstance(booked, dict) and booked.get("currency")
                else None
            ),
            available_amount=(
                _parse_decimal(avail.get("amount")) if isinstance(avail, dict) else None
            ),
            available_currency=(
                str(avail["currency"]).strip().upper()
                if isinstance(avail, dict) and avail.get("currency")
                else None
            ),
            ztl_request_id=req_id,
        )

    async def get_account_entries(
        self,
        *,
        consent_id: str,
        account_id: str,
        from_date: date | None = None,
        to_date: date | None = None,
        extended: bool = True,
        psu: PsuContext | None = None,
    ) -> tuple[list[ZtlAccountEntry], str | None]:
        params: dict[str, str] = {}
        if from_date is not None:
            params["fromDate"] = from_date.isoformat()
        if to_date is not None:
            params["toDate"] = to_date.isoformat()
        safe_account_id = _safe_path_segment(account_id, label="konto-ID")
        suffix = "/entries/extended" if extended else "/entries"
        try:
            raw, req_id = await self._request(
                "GET",
                f"/api/v2/accounts/{safe_account_id}{suffix}",
                action_nb="henting av kontotransaksjoner",
                params=params or None,
                extra_headers={"consent-id": consent_id},
                psu=psu,
            )
        except (OpenBankingNotFoundError, OpenBankingRemoteError):
            if not extended:
                raise
            raw, req_id = await self._request(
                "GET",
                f"/api/v2/accounts/{safe_account_id}/entries",
                action_nb="henting av kontotransaksjoner",
                params=params or None,
                extra_headers={"consent-id": consent_id},
                psu=psu,
            )

        rows = raw.get("accountEntries") if isinstance(raw, dict) else []
        if not isinstance(rows, list):
            rows = []

        entries: list[ZtlAccountEntry] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            posted_raw = row.get("postedAmount")
            posted: dict[str, Any] = posted_raw if isinstance(posted_raw, dict) else {}
            amount = _parse_decimal(posted.get("amount"))
            if amount is None or amount <= ZERO:
                continue
            currency = str(posted.get("currency") or "NOK").strip().upper()
            remit_raw = row.get("remittanceInformation")
            remit: dict[str, Any] = remit_raw if isinstance(remit_raw, dict) else {}
            cred_raw = row.get("creditor")
            cred: dict[str, Any] = cred_raw if isinstance(cred_raw, dict) else {}
            debt_raw = row.get("debtor")
            debt: dict[str, Any] = debt_raw if isinstance(debt_raw, dict) else {}
            unstructured_raw = remit.get("unstructured")
            if isinstance(unstructured_raw, list):
                unstructured_text = (
                    " ".join(
                        str(item).strip()
                        for item in unstructured_raw
                        if item is not None and str(item).strip()
                    )
                    or None
                )
            elif unstructured_raw:
                unstructured_text = str(unstructured_raw).strip() or None
            else:
                unstructured_text = None
            entries.append(
                ZtlAccountEntry(
                    transaction_id=(
                        str(row["transactionId"]).strip() if row.get("transactionId") else None
                    ),
                    amount=abs(amount).quantize(ORE),
                    currency=currency,
                    entry_type=str(row.get("type") or "Debit").strip(),
                    status=str(row.get("status") or "Booked").strip(),
                    booking_date=_parse_date(row.get("bookingDateTime")),
                    value_date=_parse_date(row.get("valueDateTime")),
                    purpose_text=(
                        str(row["purposeText"]).strip() if row.get("purposeText") else None
                    ),
                    remittance_reference=(
                        str(remit["reference"]).strip() if remit.get("reference") else None
                    ),
                    remittance_unstructured=unstructured_text,
                    creditor_name=str(cred["name"]).strip() if cred.get("name") else None,
                    creditor_account=(
                        str(cred.get("bban") or cred.get("iban") or "").strip() or None
                    ),
                    debtor_name=str(debt["name"]).strip() if debt.get("name") else None,
                    debtor_account=(
                        str(debt.get("bban") or debt.get("iban") or "").strip() or None
                    ),
                    end_to_end_id=(
                        str(row["endToEndId"]).strip() if row.get("endToEndId") else None
                    ),
                )
            )
        return entries, req_id

    async def get_account_entry_details(
        self,
        *,
        consent_id: str,
        account_id: str,
        transaction_id: str,
        psu: PsuContext | None = None,
    ) -> dict[str, Any]:
        """Fetch bank-provided extended details for one booked/pending transaction."""
        raw, _ = await self._request(
            "GET",
            (
                f"/api/v2/accounts/{_safe_path_segment(account_id, label='konto-ID')}"
                f"/entries/{_safe_path_segment(transaction_id, label='transaksjons-ID')}/details"
            ),
            action_nb="henting av transaksjonsdetaljer",
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        return dict(raw) if isinstance(raw, dict) else {}
