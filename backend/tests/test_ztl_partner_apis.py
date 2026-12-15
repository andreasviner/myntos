"""Tests for ZTL V2 partner APIs, 1-click bank registration, FX proof PDFs, and closure hook.

Covers Workstream 2:
- Remaining ZTL V2 client methods: ``get_account_entry_details``, ``get_payment_progress_pdf``,
  ``list_onboarded_companies``, ``activate_company_subscription``, ``cancel_company_subscription``,
  ``validate_fx_payment``, ``verify_payee`` (including 404/405/501 graceful fallback), and
  TTL caching + ``clear_cache()`` on ``list_supported_company_types``.
- Pre-onboarding Norwegian company-form eligibility check and ``GET .../selskapstyper``.
- 1-click registration of discovered PSD2 accounts as ``CompanyBankAccount`` rows with GL
  auto-mapping (``1920``, ``1921``, ``1925``, ``2390``), custom GL validation, duplicate
  idempotency, company isolation (404), and human-only refusal for agent keys (403).
- Extended live ASPSP entry details (``GET .../transaksjoner/{transaction_id}/detaljer``).
- Cross-border FX payment progress PDF download (``GET .../kvittering.pdf``) and archival into
  ``dokumentarkiv`` (``POST .../arkiver-kvittering``), plus conflict checks on domestic/unsigned.
- Pre-flight FX payment validation (``POST .../valuta/valider``) with ``KEY_PREVIEW`` access.
- Company ZTL subscription deactivation (``POST .../abonnement/avslutt``) and best-effort
  ZTL subscription cancellation on company closure (``closure.close_company``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.errors import OpenBankingRemoteError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
)
from myntos.domain.ledger.models import Account, Company
from myntos.integrations import ztl, ztl_service
from tests.conftest import PASSWORD, agent_header, register, write
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    ORGNR_A,
    ORGNR_B,
    _create_company,
    _setup_ready_account,
)
from tests.test_ztl_sync import ExtendedFakeZtlServer

OSLO = ZoneInfo("Europe/Oslo")
SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<<>>\n%%EOF\n"
ACCOUNT_SECOND = "98765432103"
ACCOUNT_THIRD = "86011117947"
ACCOUNT_FOURTH = "76940524802"


def _next_business_day(days_ahead: int = 3) -> date:
    """Return a future weekday (Mon-Fri) so FX validation does not hit weekend closures."""
    d = date.today() + timedelta(days=days_ahead)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


@dataclass
class PartnerFakeZtlServer(ExtendedFakeZtlServer):
    """Extends :class:`ExtendedFakeZtlServer` with Workstream 2 ZTL V2 partner endpoints."""

    company_types_calls: int = 0
    company_types_status: int = 200
    onboarded_companies: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"organizationNumber": ORGNR_A, "activeSubscription": True},
            {"organizationNumber": ORGNR_B, "activeSubscription": False},
        ]
    )
    activated_subscriptions: list[tuple[str, str]] = field(default_factory=list)
    cancelled_subscriptions: list[tuple[str, str]] = field(default_factory=list)
    ais_registrations: list[tuple[str, str]] = field(default_factory=list)
    ais_registration_status: int = 201
    ais_registration_message: str = "Company already exists"
    consent_error_status: int | None = None
    consent_error_message: str = ""
    onboarding_status_not_found: bool = False
    cancel_subscription_status: int = 200
    entry_details_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    progress_pdf_bytes: bytes = SAMPLE_PDF
    progress_pdf_status: int = 200
    fx_validate_status: int = 200
    fx_validate_body: Any = None
    vop_status: int = 200
    vop_body: dict[str, Any] = field(
        default_factory=lambda: {
            "validationErrors": [],
            "verificationOfPayee": {
                "verificationId": "vop-123",
                "result": "Match",
                "checkedAt": "2026-06-15T10:00:00Z",
                "evidenceSource": "ASPSP",
                "evidenceScheme": "EPC_VOP",
                "matchedName": "Nordic Supplier AS",
                "reason": None,
            },
        }
    )

    def handle_api(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method.upper()
        body = self._json_body(request)
        headers_lower = {k.lower(): v for k, v in request.headers.items()}
        req_headers = {"ztl-request-id": f"ztl-ws2-{len(self.recorded_requests) + 1}"}

        # Optional consent error injection for testing ZTL 4xx classification
        if (
            self.consent_error_status is not None
            and method == "POST"
            and path == "/api/v2/consents"
        ):
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            return httpx.Response(
                self.consent_error_status,
                json={
                    "ztlRequestId": req_headers["ztl-request-id"],
                    "message": self.consent_error_message,
                },
                headers=req_headers,
            )

        # AIS-only company registration
        if method == "POST" and path == "/onboarding/registration":
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            cc = str((body or {}).get("country") or "")
            orgnr = str((body or {}).get("organizationNumber") or "")
            self.ais_registrations.append((cc, orgnr))
            if self.ais_registration_status == 400:
                return httpx.Response(
                    400,
                    json={
                        "ztlRequestId": req_headers["ztl-request-id"],
                        "message": self.ais_registration_message,
                    },
                    headers=req_headers,
                )
            if self.ais_registration_status == 409:
                return httpx.Response(
                    409,
                    json={"failure": "COMPANY_ALREADY_EXISTS", "message": "Already exists"},
                    headers=req_headers,
                )
            return httpx.Response(self.ais_registration_status, headers=req_headers)

        if self.onboarding_status_not_found and method == "GET" and path == "/onboarding/status":
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            return httpx.Response(
                404,
                json={"failure": "ONBOARDING_NOT_FOUND", "message": "Not found"},
                headers=req_headers,
            )

        # Supported company types (counting calls to assert TTL caching)
        if method == "GET" and path.startswith("/api/companies/supported/"):
            self.company_types_calls += 1
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            if self.company_types_status != 200:
                return httpx.Response(
                    self.company_types_status,
                    json={"message": "Discovery unavailable"},
                    headers=req_headers,
                )
            return httpx.Response(200, json=self.supported_company_types_no, headers=req_headers)

        # List onboarded companies
        if method == "GET" and path == "/api/companies":
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            return httpx.Response(200, json=self.onboarded_companies, headers=req_headers)

        # Activate company subscription
        if method == "PATCH" and path.startswith("/api/companies/subscription/activate/"):
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            parts = path.split("/")
            cc, orgnr = parts[-2], parts[-1]
            self.activated_subscriptions.append((cc, orgnr))
            return httpx.Response(200, json={}, headers=req_headers)

        # Cancel company subscription
        if method == "PATCH" and path.startswith("/api/companies/subscription/cancel/"):
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            parts = path.split("/")
            cc, orgnr = parts[-2], parts[-1]
            self.cancelled_subscriptions.append((cc, orgnr))
            if self.cancel_subscription_status == 404:
                return httpx.Response(
                    404,
                    json={"title": "Not Found", "detail": "Company subscription not found"},
                    headers=req_headers,
                )
            if self.cancel_subscription_status >= 400:
                return httpx.Response(
                    self.cancel_subscription_status,
                    json={"title": "Upstream error", "detail": "Temporary failure"},
                    headers=req_headers,
                )
            return httpx.Response(200, json={}, headers=req_headers)

        # Account entry details
        if (
            method == "GET"
            and path.startswith("/api/v2/accounts/")
            and "/entries/" in path
            and path.endswith("/details")
        ):
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            parts = path.split("/")
            tx_id = parts[-2]
            payload = self.entry_details_by_id.get(
                tx_id,
                {
                    "transactionId": tx_id,
                    "status": "BOOKED",
                    "type": "CREDIT",
                    "postedAmount": {"amount": "4500.00", "currency": "NOK"},
                    "bookingDateTime": "2026-06-10T08:15:00Z",
                    "valueDateTime": "2026-06-10T08:15:00Z",
                    "purposeText": "Faktura 2026-104",
                    "remittanceInformation": {
                        "reference": "2026112512",
                        "unstructured": ["Innbetaling kunde AS"],
                    },
                    "debtor": {"name": "Kunde AS", "account": {"bban": "12345678903"}},
                    "endToEndId": "E2E-TX-104",
                },
            )
            return httpx.Response(200, json=payload, headers=req_headers)

        # Payment progress PDF
        if (
            method == "GET"
            and path.startswith("/api/v2/payments/")
            and path.endswith("/progress-pdf")
        ):
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            if self.progress_pdf_status != 200:
                return httpx.Response(
                    self.progress_pdf_status,
                    json={"message": "Progress PDF unavailable", "failureCode": "NOT_FOUND"},
                    headers=req_headers,
                )
            return httpx.Response(
                200,
                content=self.progress_pdf_bytes,
                headers={"content-type": "application/pdf", **req_headers},
            )

        # FX payment pre-flight validate
        if method == "POST" and path == "/api/fx/payments/validate":
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            if self.fx_validate_status == 200:
                return httpx.Response(200, json={}, headers=req_headers)
            return httpx.Response(
                self.fx_validate_status,
                json=self.fx_validate_body,
                headers=req_headers,
            )

        # Verification of Payee (VoP)
        if method == "POST" and path == "/api/v2/verification-of-payee":
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            if self.vop_status in {404, 405, 501}:
                return httpx.Response(
                    self.vop_status,
                    json={"message": "Not implemented yet"},
                    headers=req_headers,
                )
            return httpx.Response(self.vop_status, json=self.vop_body, headers=req_headers)

        return super().handle_api(request)


@pytest.fixture
def partner_ztl(monkeypatch: pytest.MonkeyPatch) -> Iterator[PartnerFakeZtlServer]:
    """Configure sandbox ZTL credentials backed by :class:`PartnerFakeZtlServer`."""
    monkeypatch.setenv("ZTL_ENVIRONMENT", "sandbox")
    monkeypatch.setenv("ZTL_TEST_PARTNER_ID", "partner-test-id")
    monkeypatch.setenv("ZTL_TEST_CLIENT_ID", "client-test-id")
    monkeypatch.setenv("ZTL_TEST_SECRET", "super-secret-value-never-logged")
    monkeypatch.setenv("ZTL_TEST_SECRET_KEY_ID", "key-test-id")
    monkeypatch.delenv("ZTL_REQUIRE_PAID_PLAN", raising=False)
    get_settings.cache_clear()
    ztl.ZTL_CLIENT.clear_caches()

    server = PartnerFakeZtlServer()
    oidc_transport = httpx.MockTransport(server.handle_oidc)
    api_transport = httpx.MockTransport(server.handle_api)

    monkeypatch.setattr(
        ztl.ZTL_CLIENT,
        "_oidc_client",
        lambda base_url: httpx.AsyncClient(base_url=base_url, transport=oidc_transport),
    )
    monkeypatch.setattr(
        ztl.ZTL_CLIENT,
        "_api_client",
        lambda base_url: httpx.AsyncClient(base_url=base_url, transport=api_transport),
    )

    yield server

    ztl.ZTL_CLIENT.clear_caches()
    get_settings.cache_clear()


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _insert_discovered_account(
    client: TestClient,
    *,
    company_id: int,
    consent_id: int,
    external_account_id: str,
    bban: str | None,
    iban: str | None = None,
    currency: str = "NOK",
    name: str | None = "Driftskonto",
    account_type: str | None = "CURRENT",
    bic: str | None = "DNBANOKK",
) -> int:
    sessions = _sessions(client)

    async def _go() -> int:
        async with sessions() as db:
            row = BankConnectedAccount(
                company_id=company_id,
                consent_id=consent_id,
                provider=OpenBankingProviderCode.ZTL.value,
                external_account_id=external_account_id,
                company_bank_account_id=None,
                name=name,
                bic=bic,
                bban=bban,
                iban=iban,
                country="NO",
                account_type=account_type,
                currency=currency,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.add(row)
            await db.commit()
            await db.refresh(row)
            return row.id

    return asyncio.run(_go())


def _insert_instruction(
    client: TestClient,
    *,
    company_id: int,
    consent_id: int,
    connected_account_id: int,
    kind: str = BankPaymentKind.CROSS_BORDER.value,
    status: str = "InProgress",
    external_payment_id: str | None = "fx-ext-9001",
    end_to_end_id: str = "E2E-FX-9001",
) -> int:
    sessions = _sessions(client)

    async def _go() -> int:
        async with sessions() as db:
            row = BankPaymentInstruction(
                company_id=company_id,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=kind,
                consent_id=consent_id,
                connected_account_id=connected_account_id,
                external_payment_id=external_payment_id,
                end_to_end_id=end_to_end_id,
                source_account=ACCOUNT,
                source_currency="NOK",
                creditor_name="Example GmbH",
                creditor_account="DE89370400440532013000",
                creditor_bic="COBADEFFXXX",
                creditor_country="DE",
                amount="1250.00",
                currency="EUR",
                due_date=_next_business_day(),
                remittance_type="cross_border",
                message="Invoice 88",
                purpose_code="SUPP",
                status=status,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.add(row)
            await db.commit()
            await db.refresh(row)
            return row.id

    return asyncio.run(_go())


def _set_org_form(client: TestClient, company_id: int, organisation_form: str | None) -> None:
    sessions = _sessions(client)

    async def _go() -> None:
        async with sessions() as db:
            comp = await db.get(Company, company_id)
            assert comp is not None
            comp.organisation_form = organisation_form
            await db.commit()

    asyncio.run(_go())


# --- 1. ZTL V2 Client Methods & Caching -----------------------------------------


def test_ztl_partner_client_methods_and_caching(partner_ztl: PartnerFakeZtlServer) -> None:
    async def _run() -> None:
        # Company types caching + clear_cache()
        first = await ztl.ZTL_CLIENT.list_supported_company_types("NO")
        second = await ztl.ZTL_CLIENT.list_supported_company_types("NO")
        assert [c.code for c in first] == ["AS", "ASA", "ENK"]
        assert second == first
        assert partner_ztl.company_types_calls == 1

        ztl.ZTL_CLIENT.clear_cache()
        third = await ztl.ZTL_CLIENT.list_supported_company_types("NO")
        assert [c.code for c in third] == ["AS", "ASA", "ENK"]
        assert partner_ztl.company_types_calls == 2

        # Onboarded companies + activate / cancel subscription
        companies = await ztl.ZTL_CLIENT.list_onboarded_companies()
        assert len(companies) == 2
        assert companies[0].organization_number == ORGNR_A
        assert companies[0].active_subscription is True
        assert companies[1].active_subscription is False

        req_act = await ztl.ZTL_CLIENT.activate_company_subscription(
            country_code="NO", organization_number=ORGNR_B
        )
        assert req_act is not None
        assert partner_ztl.activated_subscriptions == [("NO", ORGNR_B)]

        req_can = await ztl.ZTL_CLIENT.cancel_company_subscription(
            country_code="NO", organization_number=ORGNR_A
        )
        assert req_can is not None
        assert partner_ztl.cancelled_subscriptions == [("NO", ORGNR_A)]

        # Entry details
        details = await ztl.ZTL_CLIENT.get_account_entry_details(
            consent_id="consent-1",
            account_id="acc-1",
            transaction_id="tx-42",
            psu=ztl.PsuContext(ip_address="127.0.0.1", user_agent=BROWSER_UA),
        )
        assert details["transactionId"] == "tx-42"
        assert details["postedAmount"]["amount"] == "4500.00"

        # Payment progress PDF (valid + non-PDF rejection)
        pdf_bytes, req_pdf = await ztl.ZTL_CLIENT.get_payment_progress_pdf("fx-ext-1")
        assert pdf_bytes.startswith(b"%PDF")
        assert req_pdf is not None

        partner_ztl.progress_pdf_bytes = b"<html>not a pdf</html>"
        with pytest.raises(OpenBankingRemoteError):
            await ztl.ZTL_CLIENT.get_payment_progress_pdf("fx-ext-1")
        partner_ztl.progress_pdf_bytes = SAMPLE_PDF

        # FX payment validation: 200 valid & 422 translated field errors
        ok, errs, req_val = await ztl.ZTL_CLIENT.validate_fx_payment({"amount": {"amount": "10"}})
        assert ok is True
        assert errs == []
        assert req_val is not None

        partner_ztl.fx_validate_status = 422
        partner_ztl.fx_validate_body = [
            {"code": "IbanBicMismatch", "reason": "IBAN does not match BIC", "path": "to.account"},
            {"code": "InvalidAmount", "reason": "Too low", "path": "amount"},
        ]
        ok2, errs2, _ = await ztl.ZTL_CLIENT.validate_fx_payment({"amount": {"amount": "0"}})
        assert ok2 is False
        assert any("IBAN" in e and "BIC/SWIFT" in e for e in errs2)
        assert any("Beløpet" in e for e in errs2)

        # Verification of Payee (VoP): available 200 + graceful 404/405/501 fallback
        vop_ok = await ztl.ZTL_CLIENT.verify_payee(
            beneficiary_name="Nordic Supplier AS",
            account="NO9386011117947",
            bic="DNBANOKK",
        )
        assert vop_ok.available is True
        assert vop_ok.result == "Match"
        assert vop_ok.matched_name == "Nordic Supplier AS"
        assert vop_ok.verification_id == "vop-123"

        for unavail_code in (404, 405, 501):
            partner_ztl.vop_status = unavail_code
            vop_na = await ztl.ZTL_CLIENT.verify_payee(
                beneficiary_name="Nordic Supplier AS",
                account="NO9386011117947",
            )
            assert vop_na.available is False
            assert vop_na.result is None
            assert vop_na.reason == "ENDPOINT_NOT_AVAILABLE"

    asyncio.run(_run())


# --- 2. Pre-Onboarding Org-Form Check & Supported Company Types Route -----------


def test_supported_company_types_route_and_pre_onboarding_check(
    client: TestClient, partner_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "orgform@example.no")
    company, _ = _create_company(client, orgnr=ORGNR_A, name="Forening Test", session=session)
    company_id = company["id"]

    # Supported legal form: AS
    _set_org_form(client, company_id, "AS")
    resp_as = client.get(
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/selskapstyper?land=NO"
    )
    assert resp_as.status_code == 200, resp_as.text
    body_as = resp_as.json()
    assert body_as["company_organisation_form"] == "AS"
    assert body_as["company_supported"] is True
    assert [t["code"] for t in body_as["company_types"]] == ["AS", "ASA", "ENK"]

    # Unsupported legal form: FLI -> selskapstyper says False & onboarding fails fast (422)
    _set_org_form(client, company_id, "FLI")
    resp_fli = client.get(
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/selskapstyper?land=NO"
    )
    assert resp_fli.status_code == 200
    assert resp_fli.json()["company_supported"] is False

    ob_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
    )
    assert ob_refused.status_code == 422, ob_refused.text
    assert ob_refused.json()["code"] == "invalid_open_banking_request"
    assert "FLI" in ob_refused.json()["detail"]
    assert "AS, ASA, ENK" in ob_refused.json()["detail"]
    # ZTL /onboarding must NOT have been called when pre-check rejects the form.
    assert not any(path == "/onboarding" for _, path, _ in partner_ztl.recorded_requests)

    # English translation works cleanly too.
    ob_refused_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
        headers={"Accept-Language": "en"},
    )
    assert ob_refused_en.status_code == 422
    assert "not supported for automatic bank integration" in ob_refused_en.json()["detail"]

    # Transient ZTL discovery error on company types does NOT block onboarding.
    ztl.ZTL_CLIENT.clear_cache()
    partner_ztl.company_types_status = 502
    ob_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
    )
    assert ob_ok.status_code == 201, ob_ok.text


# --- 3. 1-Click Register Discovered PSD2 Account --------------------------------


def test_register_connected_bank_account_gl_mapping_idempotency_and_boundaries(
    client: TestClient, partner_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "regacct@example.no")
    org_id = session["memberships"][0]["organization_id"]
    # Company A starts with NO registered bank accounts so first registered becomes primary (1920)
    comp_a_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR_A,
            "name": "RegKonto A AS",
            "first_financial_year": YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0150",
            "city": "Oslo",
            "vat_registered": True,
        },
    )
    assert comp_a_resp.status_code == 201, comp_a_resp.text
    company_a_id = comp_a_resp.json()["id"]

    # Seed GL accounts 1921, 1925, 2390 on Company A so auto-mapping rules can select them.
    for num, desc in (
        ("1921", "Sparekonto"),
        ("1925", "Valutakonto EUR"),
        ("2390", "Kassekreditt"),
    ):
        acc_r = write(
            client,
            "POST",
            f"/api/v1/companies/{company_a_id}/kontoplan",
            json={"number": num, "description": desc},
        )
        assert acc_r.status_code == 201, acc_r.text

    consent_a_id, _ = _setup_ready_account(client, partner_ztl, company_id=company_a_id)

    # 1) First discovered NOK account -> 1920, is_primary=True
    acct1_id = _insert_discovered_account(
        client,
        company_id=company_a_id,
        consent_id=consent_a_id,
        external_account_id="ext-reg-1",
        bban=ACCOUNT,
        iban=f"NO65{ACCOUNT}",
        currency="NOK",
        name="Hoveddriftskonto",
    )
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/kontoer/{acct1_id}/registrer-bankkonto",
        json={},
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["created"] is True
    assert b1["account_number"] == ACCOUNT
    assert b1["ledger_account_number"] == "1920"
    assert b1["is_primary"] is True
    assert b1["currency"] == "NOK"
    assert b1["connected_account"]["company_bank_account_id"] == b1["bank_account_id"]

    # Calling again is idempotent (created=False, same bank_account_id)
    r1_dup = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/kontoer/{acct1_id}/registrer-bankkonto",
        json={},
    )
    assert r1_dup.status_code == 200
    assert r1_dup.json()["created"] is False
    assert r1_dup.json()["bank_account_id"] == b1["bank_account_id"]

    # 2) Second NOK account -> auto-mapped to 1921, is_primary=False
    acct2_id = _insert_discovered_account(
        client,
        company_id=company_a_id,
        consent_id=consent_a_id,
        external_account_id="ext-reg-2",
        bban=ACCOUNT_SECOND,
        currency="NOK",
        name="Reservekonto",
    )
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/kontoer/{acct2_id}/registrer-bankkonto",
        json={},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["created"] is True
    assert r2.json()["ledger_account_number"] == "1921"
    assert r2.json()["is_primary"] is False

    # 3) Foreign currency EUR account -> auto-mapped to 1925
    acct3_id = _insert_discovered_account(
        client,
        company_id=company_a_id,
        consent_id=consent_a_id,
        external_account_id="ext-reg-3",
        bban=ACCOUNT_THIRD,
        currency="EUR",
        name="Eurokonto",
    )
    r3 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/kontoer/{acct3_id}/registrer-bankkonto",
        json={},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["ledger_account_number"] == "1925"
    assert r3.json()["currency"] == "EUR"

    # 4) Credit / overdraft account -> auto-mapped to 2390 and flagged is_bank_account=True
    acct4_id = _insert_discovered_account(
        client,
        company_id=company_a_id,
        consent_id=consent_a_id,
        external_account_id="ext-reg-4",
        bban=ACCOUNT_FOURTH,
        currency="NOK",
        name="Driftskreditt",
        account_type="CREDIT",
    )
    r4 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/kontoer/{acct4_id}/registrer-bankkonto",
        json={},
    )
    assert r4.status_code == 200, r4.text
    assert r4.json()["ledger_account_number"] == "2390"

    async def _check_gl_flag() -> bool:
        async with _sessions(client)() as db:
            gl = await db.scalar(
                select(Account).where(
                    Account.company_id == company_a_id, Account.account_number == "2390"
                )
            )
            return bool(gl and gl.is_bank_account)

    assert asyncio.run(_check_gl_flag()) is True

    # 5) Custom GL validation: missing GL -> 404, non-balance-sheet GL (6000) -> 422
    acct_custom_id = _insert_discovered_account(
        client,
        company_id=company_a_id,
        consent_id=consent_a_id,
        external_account_id="ext-reg-custom",
        bban="12345678903",
        currency="NOK",
        name="Egendefinert konto",
    )
    r_missing_gl = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/kontoer/{acct_custom_id}/registrer-bankkonto",
        json={"ledger_account_number": "1999"},
    )
    assert r_missing_gl.status_code == 404

    r_bad_gl = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/kontoer/{acct_custom_id}/registrer-bankkonto",
        json={"ledger_account_number": "6800"},
    )
    assert r_bad_gl.status_code == 422

    # 6) Invalid non-Norwegian account refused cleanly (422)
    acct_se_id = _insert_discovered_account(
        client,
        company_id=company_a_id,
        consent_id=consent_a_id,
        external_account_id="ext-reg-se",
        bban="50001234567",
        iban="SE4550000000058398257466",
        currency="SEK",
        name="Svensk konto",
    )
    r_bad = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/kontoer/{acct_se_id}/registrer-bankkonto",
        json={},
    )
    assert r_bad.status_code == 422

    # 6) Foreign company returns 404
    comp_b, _ = _create_company(client, orgnr=ORGNR_B, name="RegKonto B AS", session=session)
    r_foreign = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_b['id']}/betalinger/bankkobling/kontoer/{acct1_id}/registrer-bankkonto",
        json={},
    )
    assert r_foreign.status_code == 404

    # 7) Agent key strictly refused (403 not_for_agent_keys)
    headers = agent_header(client, company_a_id, scopes=["read", "write", "post"])
    r_agent = client.post(
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/kontoer/{acct1_id}/registrer-bankkonto",
        json={},
        headers=headers,
    )
    assert r_agent.status_code == 403
    assert r_agent.json()["code"] == "not_for_agent_keys"


# --- 4. Extended Entry Details --------------------------------------------------


def test_connected_account_entry_details_route(
    client: TestClient, partner_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "entrydet@example.no")
    comp_a, _ = _create_company(client, orgnr=ORGNR_A, name="Detalj A AS", session=session)
    comp_b, _ = _create_company(client, orgnr=ORGNR_B, name="Detalj B AS", session=session)
    _, acct_id = _setup_ready_account(client, partner_ztl, company_id=comp_a["id"])

    resp = client.get(
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/kontoer/{acct_id}/transaksjoner/tx-104/detaljer"
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["transaction_id"] == "tx-104"
    assert body["amount"] == "4500.00"
    assert body["remittance_reference"] == "2026112512"
    assert body["remittance_unstructured"] == ["Innbetaling kunde AS"]
    assert body["details"]["endToEndId"] == "E2E-TX-104"

    # Cross-company 404
    r_other = client.get(
        f"/api/v1/companies/{comp_b['id']}/betalinger/bankkobling/kontoer/{acct_id}/transaksjoner/tx-104/detaljer"
    )
    assert r_other.status_code == 404

    # Agent key with read scope holds for PSD2 approval by default, then succeeds once allowed
    headers = agent_header(client, comp_a["id"], scopes=["read"])
    detail_url = (
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/kontoer/"
        f"{acct_id}/transaksjoner/tx-104/detaljer"
    )
    r_agent_held = client.get(detail_url, headers=headers)
    assert r_agent_held.status_code == 202, r_agent_held.text
    assert r_agent_held.json()["code"] == "approval_pending"
    approval_id = r_agent_held.json()["approval_id"]
    r_approve = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/godkjenninger/{approval_id}/godkjenn",
        json={"files": [], "allow_psd2_future": True},
    )
    assert r_approve.status_code == 200, r_approve.text
    assert r_approve.json()["status"] == "done"
    assert r_approve.json()["result"]["details"]["endToEndId"] == "E2E-TX-104"

    r_agent = client.get(detail_url, headers=headers)
    assert r_agent.status_code == 200, r_agent.text


# --- 5. Cross-Border Payment Progress PDF Download & Archive --------------------


def test_payment_progress_pdf_download_and_archive(
    client: TestClient, partner_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "pdfproof@example.no")
    comp_a, _ = _create_company(client, orgnr=ORGNR_A, name="ValutaBevis A AS", session=session)
    comp_b, _ = _create_company(client, orgnr=ORGNR_B, name="ValutaBevis B AS", session=session)
    consent_id, acct_id = _setup_ready_account(client, partner_ztl, company_id=comp_a["id"])

    fx_id = _insert_instruction(
        client,
        company_id=comp_a["id"],
        consent_id=consent_id,
        connected_account_id=acct_id,
        kind=BankPaymentKind.CROSS_BORDER.value,
        status="Completed",
        external_payment_id="fx-pay-completed-1",
        end_to_end_id="E2E-PROOF-1",
    )
    dom_id = _insert_instruction(
        client,
        company_id=comp_a["id"],
        consent_id=consent_id,
        connected_account_id=acct_id,
        kind=BankPaymentKind.DOMESTIC.value,
        status="Completed",
        external_payment_id="dom-pay-1",
        end_to_end_id="E2E-DOM-1",
    )
    unsigned_fx_id = _insert_instruction(
        client,
        company_id=comp_a["id"],
        consent_id=consent_id,
        connected_account_id=acct_id,
        kind=BankPaymentKind.CROSS_BORDER.value,
        status="Unsigned",
        external_payment_id="fx-pay-unsigned-1",
        end_to_end_id="E2E-FX-UNSIG",
    )

    # Download valid PDF
    dl = client.get(
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/betalinger/{fx_id}/kvittering.pdf"
    )
    assert dl.status_code == 200, dl.text
    assert dl.headers["content-type"].startswith("application/pdf")
    assert "betalingsbevis-E2E-PROOF-1.pdf" in dl.headers["content-disposition"]
    assert dl.content == SAMPLE_PDF

    # Archive into dokumentarkiv
    arc = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/betalinger/{fx_id}/arkiver-kvittering",
    )
    assert arc.status_code == 201, arc.text
    arc_body = arc.json()
    assert arc_body["instruction_id"] == fx_id
    assert arc_body["filename"] == "betalingsbevis-E2E-PROOF-1.pdf"
    assert arc_body["content_type"] == "application/pdf"
    assert "Example GmbH" in arc_body["title"]

    # Confirm document exists in dokumentarkiv and returns exact bytes
    doc_id = arc_body["document_id"]
    listed = client.get(f"/api/v1/companies/{comp_a['id']}/dokumentarkiv")
    assert listed.status_code == 200
    assert doc_id in {d["id"] for d in listed.json()}
    fetched_file = client.get(f"/api/v1/companies/{comp_a['id']}/dokumentarkiv/{doc_id}/fil")
    assert fetched_file.status_code == 200
    assert fetched_file.content == SAMPLE_PDF

    # Domestic & Unsigned FX rejected cleanly (409)
    for bad_id in (dom_id, unsigned_fx_id):
        r_bad = client.get(
            f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/betalinger/{bad_id}/kvittering.pdf"
        )
        assert r_bad.status_code == 409
        assert r_bad.json()["code"] == "open_banking_conflict"

    # Cross-company isolation (404)
    r_foreign = client.get(
        f"/api/v1/companies/{comp_b['id']}/betalinger/bankkobling/betalinger/{fx_id}/kvittering.pdf"
    )
    assert r_foreign.status_code == 404


# --- 6. FX Pre-Flight Validation Route ------------------------------------------


def test_fx_preflight_validation_route(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = register(client, "fxval@example.no")
    comp_a, _ = _create_company(client, orgnr=ORGNR_A, name="ValutaVal A AS", session=session)
    comp_b, _ = _create_company(client, orgnr=ORGNR_B, name="ValutaVal B AS", session=session)
    _, acct_id = _setup_ready_account(client, partner_ztl, company_id=comp_a["id"])

    # Freeze Oslo clock to a Wednesday morning so FX validation is deterministic on any day.
    wed_morning = datetime(2026, 6, 10, 10, 15, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: wed_morning)

    payload = {
        "connected_account_id": acct_id,
        "item": {
            "creditor_name": "Example GmbH",
            "creditor_account": "DE89370400440532013000",
            "creditor_bic": "COBADEFFXXX",
            "creditor_country": "DE",
            "amount": "250.00",
            "currency": "EUR",
            "due_date": "2026-06-15",
            "message": "Invoice 2026-9",
        },
    }

    # Valid FX request (callable immediately via KEY_PREVIEW when key has PSD2 access)
    headers = agent_header(client, comp_a["id"], scopes=["read", "write"], psd2_read_allowed=True)
    ok_res = client.post(
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
        headers=headers,
    )
    assert ok_res.status_code == 200, ok_res.text
    assert ok_res.json()["valid"] is True
    assert ok_res.json()["errors"] == []

    # ZTL 422 validation errors -> valid=False with translated errors (nb & en)
    partner_ztl.fx_validate_status = 422
    partner_ztl.fx_validate_body = [{"code": "IbanBicMismatch", "reason": "Mismatch"}]
    bad_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
    )
    assert bad_nb.status_code == 200
    assert bad_nb.json()["valid"] is False
    assert any("IBAN" in e and "BIC/SWIFT" in e for e in bad_nb.json()["errors"])

    bad_en = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
        headers={"Accept-Language": "en"},
    )
    assert bad_en.status_code == 200
    assert bad_en.json()["valid"] is False
    assert any(
        "IBAN" in e and "BIC/SWIFT" in e and "does not match" in e for e in bad_en.json()["errors"]
    )

    # Weekend FX closure (Saturday Oslo time) -> valid=False locally without calling ZTL
    sat_oslo = datetime(2026, 6, 13, 14, 0, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: sat_oslo)
    calls_before = len(partner_ztl.recorded_requests)
    wk_res = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
    )
    assert wk_res.status_code == 200
    assert wk_res.json()["valid"] is False
    assert wk_res.json()["errors"]
    assert len(partner_ztl.recorded_requests) == calls_before

    # Foreign connected_account_id -> 404
    foreign_res = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_b['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
    )
    assert foreign_res.status_code == 404


# --- 7. Subscription Deactivation & Company Closure Hook ------------------------


def test_deactivate_ztl_subscription_and_agent_refusal(
    client: TestClient, partner_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "suboff@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="AvsluttSub AS", session=session)
    company_id = comp["id"]

    # Create Accepted onboarding + active consent
    ob = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
    )
    assert ob.status_code == 201
    consent_id, _ = _setup_ready_account(client, partner_ztl, company_id=company_id)

    # Agent key refused (403)
    headers = agent_header(client, company_id, scopes=["read", "write", "post"])
    r_agent = client.post(
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/abonnement/avslutt",
        json={},
        headers=headers,
    )
    assert r_agent.status_code == 403
    assert r_agent.json()["code"] == "not_for_agent_keys"

    # Human cancels subscription -> calls ZTL PATCH cancel, cancels onboarding & revokes consents
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/abonnement/avslutt",
        json={},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["remote_cancelled"] is True
    assert body["onboardings_updated"] >= 1
    assert body["consents_revoked"] >= 1
    assert ("NO", ORGNR_A) in partner_ztl.cancelled_subscriptions

    # Verify DB state
    async def _verify() -> tuple[str, str, bool]:
        async with _sessions(client)() as db:
            ob_row = await db.scalar(
                select(BankOnboarding)
                .where(BankOnboarding.company_id == company_id)
                .order_by(BankOnboarding.id.desc())
            )
            c_row = await db.get(BankConsent, consent_id)
            assert ob_row is not None and c_row is not None
            return ob_row.status, c_row.status, c_row.auto_sync_enabled

    ob_status, consent_status, auto_sync = asyncio.run(_verify())
    assert ob_status == "Cancelled"
    assert consent_status == BankConsentStatus.TILBAKEKALT.value
    assert auto_sync is False

    # 404 from ZTL is tolerated cleanly (remote_cancelled=False, HTTP 200)
    partner_ztl.cancel_subscription_status = 404
    res_404 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/abonnement/avslutt",
        json={},
    )
    assert res_404.status_code == 200
    assert res_404.json()["remote_cancelled"] is False


def test_company_closure_cancels_ztl_subscription_best_effort(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    session = register(client, "closeztl@example.no")

    # Case 1: Company with Accepted ZTL onboarding -> closure calls ZTL cancel
    comp_a, _ = _create_company(client, orgnr=ORGNR_A, name="StengMedZtl AS", session=session)
    comp_a_id = comp_a["id"]
    partner_ztl.onboarding_status = "Accepted"
    ob_a = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a_id}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
    )
    assert ob_a.status_code == 201
    assert ob_a.json()["status"] == "Accepted"

    close_a = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a_id}/sletting",
        json={"password": PASSWORD, "company_name": "StengMedZtl AS"},
    )
    assert close_a.status_code == 200, close_a.text
    assert ("NO", ORGNR_A) in partner_ztl.cancelled_subscriptions

    # Case 2: Remote ZTL failure during closure NEVER blocks closure and logs zero PII/orgnr
    comp_b, _ = _create_company(client, orgnr=ORGNR_B, name="StengFeilZtl AS", session=session)
    comp_b_id = comp_b["id"]
    ob_b = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_b_id}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
    )
    assert ob_b.status_code == 201
    assert ob_b.json()["status"] == "Accepted"

    partner_ztl.cancel_subscription_status = 502
    with caplog.at_level(logging.WARNING, logger="myntos.domain.identity.closure"):
        close_b = write(
            client,
            "POST",
            f"/api/v1/companies/{comp_b_id}/sletting",
            json={"password": PASSWORD, "company_name": "StengFeilZtl AS"},
        )
    assert close_b.status_code == 200, close_b.text
    assert ("NO", ORGNR_B) in partner_ztl.cancelled_subscriptions
    # Ensure warning logged safely without orgnr or secret
    warning_text = "\n".join(r.getMessage() for r in caplog.records)
    assert "Could not cancel ZTL subscription" in warning_text
    assert ORGNR_B not in warning_text
    assert "super-secret-value-never-logged" not in warning_text


def test_ais_only_onboarding_blocks_pis_and_upgrades_cleanly(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
) -> None:
    """AIS-only registration uses POST /onboarding/registration, blocks PIS, and upgrades."""
    session = register(client, "aisonly@example.no")
    company, _ = _create_company(client, orgnr=ORGNR_A, name="AisOnly AS", session=session)
    company_id = company["id"]

    # 1. Start AIS-only registration (no redirect_url required)
    reg = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={"ais_only": True},
    )
    assert reg.status_code == 201, reg.text
    reg_body = reg.json()
    assert reg_body["status"] == "Accepted"
    assert reg_body["ais_only"] is True
    assert reg_body["onboarding_url"] is None
    assert reg_body["external_onboarding_id"] is None
    assert ("NO", ORGNR_A) in partner_ztl.ais_registrations

    # 2. Idempotent repeat returns same row without calling ZTL again
    calls_before = len(partner_ztl.ais_registrations)
    reg_again = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={"ais_only": True},
    )
    assert reg_again.status_code == 201, reg_again.text
    assert reg_again.json()["id"] == reg_body["id"]
    assert len(partner_ztl.ais_registrations) == calls_before

    # 3. Refreshing onboarding status handles 404 from /onboarding/status cleanly
    partner_ztl.onboarding_status_not_found = True
    refreshed = client.get(
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding?oppdater=true"
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["status"] == "Accepted"
    assert refreshed.json()["ais_only"] is True
    partner_ztl.onboarding_status_not_found = False

    # 4. International payments enablement is refused while AIS-only (both nb and en)
    intl_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding/utland",
        json={"redirect_url": "https://myntos.no/organisasjon/?bank_flow=onboarding"},
    )
    assert intl_nb.status_code == 409, intl_nb.text
    assert intl_nb.json()["code"] == "open_banking_onboarding_required"
    assert "kun kontoinformasjon (AIS)" in intl_nb.json()["detail"]

    intl_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding/utland",
        json={"redirect_url": "https://myntos.no/organisasjon/?bank_flow=onboarding"},
        headers={"Accept-Language": "en"},
    )
    assert intl_en.status_code == 409
    assert "account information only (AIS)" in intl_en.json()["detail"]

    # 5. Outgoing payment initiation is refused while AIS-only
    due_date = _next_business_day().isoformat()
    pay_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/betalinger",
        json={
            "items": [
                {
                    "creditor_name": "Leverandor AS",
                    "creditor_account": ACCOUNT_SECOND,
                    "amount": "150.00",
                    "due_date": due_date,
                    "message": "Faktura 1",
                }
            ]
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert pay_nb.status_code == 409, pay_nb.text
    assert pay_nb.json()["code"] == "open_banking_onboarding_required"
    assert "Kun kontoinformasjon (AIS)" in pay_nb.json()["detail"]

    pay_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/betalinger",
        json={
            "items": [
                {
                    "creditor_name": "Leverandor AS",
                    "creditor_account": ACCOUNT_SECOND,
                    "amount": "150.00",
                    "due_date": due_date,
                    "message": "Faktura 1",
                }
            ]
        },
        headers={"User-Agent": BROWSER_UA, "Accept-Language": "en"},
    )
    assert pay_en.status_code == 409
    assert "Account information only (AIS)" in pay_en.json()["detail"]

    # 6. Upgrade from AIS-only to full bank integration (ais_only=False)
    partner_ztl.onboarding_status = "Accepted"
    upgrade = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={
            "redirect_url": "https://myntos.no/organisasjon/?bank_flow=onboarding",
            "ais_only": False,
        },
    )
    assert upgrade.status_code == 201, upgrade.text
    up_body = upgrade.json()
    assert up_body["ais_only"] is False
    assert up_body["status"] == "Accepted"
    assert up_body["onboarding_url"] is not None

    # 7. Downgrading an active full onboarding directly back to AIS-only returns 409
    downgrade = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={"ais_only": True},
    )
    assert downgrade.status_code == 409, downgrade.text
    assert downgrade.json()["code"] == "open_banking_conflict"

    # 8. Full onboarding requires redirect_url (422 if omitted)
    company_b, _ = _create_company(client, orgnr=ORGNR_B, name="FullReq AS", session=session)
    missing_redirect = write(
        client,
        "POST",
        f"/api/v1/companies/{company_b['id']}/betalinger/bankkobling/onboarding",
        json={"ais_only": False},
    )
    assert missing_redirect.status_code == 422, missing_redirect.text
    assert missing_redirect.json()["code"] == "invalid_open_banking_request"


def test_ais_only_stays_active_during_pending_and_cancelled_payment_upgrade(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
) -> None:
    """Starting or cancelling a ZTL full upgrade never breaks an active AIS-only feed."""
    session = register(client, "aisupgrade@example.no")
    company, _ = _create_company(client, orgnr=ORGNR_A, name="AisUpgrade AS", session=session)
    company_id = company["id"]

    # 1. Enable read-only bank feed (AIS-only)
    reg = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={"ais_only": True},
    )
    assert reg.status_code == 201, reg.text

    status_ais = client.get(f"/api/v1/companies/{company_id}/betalinger/bankkobling").json()
    assert status_ais["ais_ready"] is True
    assert status_ais["payments_enabled"] is False
    assert status_ais["payments_onboarding"] is None

    # 2. Start upgrading to full payments (remains pending at ZTL)
    partner_ztl.onboarding_status = "Created"
    upgrade = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={
            "redirect_url": "https://myntos.no/organisasjon/?bank_flow=onboarding",
            "ais_only": False,
        },
    )
    assert upgrade.status_code == 201, upgrade.text
    assert upgrade.json()["status"] == "Created"

    # Read-only feed stays ready while full payments stay blocked until Accepted
    status_pending = client.get(f"/api/v1/companies/{company_id}/betalinger/bankkobling").json()
    assert status_pending["ais_ready"] is True
    assert status_pending["payments_enabled"] is False
    assert status_pending["payments_onboarding"] is not None
    assert status_pending["payments_onboarding"]["status"] == "Created"

    due_date = _next_business_day().isoformat()
    pay_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/betalinger",
        json={
            "items": [
                {
                    "creditor_name": "Leverandor AS",
                    "creditor_account": ACCOUNT_SECOND,
                    "amount": "120.00",
                    "due_date": due_date,
                    "message": "Faktura 99",
                }
            ]
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert pay_blocked.status_code == 409, pay_blocked.text
    assert pay_blocked.json()["code"] == "open_banking_onboarding_required"

    # 3. Cancel the pending ZTL payment upgrade -> AIS-only still stays active
    partner_ztl.onboarding_status = "Rejected"
    cancel = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding/avbryt",
    )
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["status"] == "Rejected"

    status_after_cancel = client.get(
        f"/api/v1/companies/{company_id}/betalinger/bankkobling"
    ).json()
    assert status_after_cancel["ais_ready"] is True
    assert status_after_cancel["payments_enabled"] is False
    assert status_after_cancel["payments_onboarding"] is None

    # Overview keeps onboarding_status = Accepted while read-only AIS is active
    overview = client.get(f"/api/v1/companies/{company_id}/betalinger/bankkobling/oversikt").json()
    assert overview["onboarding_status"] == "Accepted"

    # 4. Retry full upgrade and reach Accepted -> both AIS and payments are now enabled
    partner_ztl.onboarding_status = "Accepted"
    upgrade_done = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={
            "redirect_url": "https://myntos.no/organisasjon/?bank_flow=onboarding",
            "ais_only": False,
        },
    )
    assert upgrade_done.status_code == 201, upgrade_done.text
    status_full = client.get(f"/api/v1/companies/{company_id}/betalinger/bankkobling").json()
    assert status_full["ais_ready"] is True
    assert status_full["payments_enabled"] is True
    assert status_full["payments_onboarding"]["status"] == "Accepted"


def test_ais_only_refuses_while_full_onboarding_active_and_surfaces_ztl_400_duplicate(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
) -> None:
    """Switching to read-only never silently cancels an active ZTL onboarding and maps 400 dup."""
    session = register(client, "aisswitch@example.no")
    company_a, _ = _create_company(client, orgnr=ORGNR_A, name="ActiveDraft AS", session=session)
    company_a_id = company_a["id"]

    # 1. Start full ZTL onboarding (stays Created)
    partner_ztl.onboarding_status = "Created"
    started = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/onboarding",
        json={
            "redirect_url": "https://myntos.no/organisasjon/?bank_flow=onboarding",
            "ais_only": False,
        },
    )
    assert started.status_code == 201, started.text
    assert started.json()["status"] == "Created"

    # 2. Clicking read-only while full onboarding is active refuses cleanly without cancelling
    cancel_calls_before = sum(
        1 for m, p, _ in partner_ztl.recorded_requests if m == "POST" and p.endswith("/cancel")
    )
    blocked_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/onboarding",
        json={"ais_only": True},
    )
    assert blocked_nb.status_code == 409, blocked_nb.text
    assert blocked_nb.json()["code"] == "open_banking_conflict"
    assert "avbryt den først" in blocked_nb.json()["detail"].lower()

    blocked_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a_id}/betalinger/bankkobling/onboarding",
        json={"ais_only": True},
        headers={"Accept-Language": "en"},
    )
    assert blocked_en.status_code == 409, blocked_en.text
    assert "cancel it first" in blocked_en.json()["detail"].lower()
    cancel_calls_after = sum(
        1 for m, p, _ in partner_ztl.recorded_requests if m == "POST" and p.endswith("/cancel")
    )
    assert cancel_calls_after == cancel_calls_before

    # 3. Upstream HTTP 400 {"message": "Company already exists"} translates to clear 409
    company_c, _ = _create_company(client, orgnr=ORGNR_B, name="RemoteDup AS", session=session)
    partner_ztl.ais_registration_status = 400
    dup_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{company_c['id']}/betalinger/bankkobling/onboarding",
        json={"ais_only": True},
    )
    assert dup_nb.status_code == 409, dup_nb.text
    assert dup_nb.json()["code"] == "open_banking_conflict"
    assert "ZTLs onboarding-register" in dup_nb.json()["detail"]

    dup_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company_c['id']}/betalinger/bankkobling/onboarding",
        json={"ais_only": True},
        headers={"Accept-Language": "en"},
    )
    assert dup_en.status_code == 409, dup_en.text
    assert "ZTL's onboarding registry" in dup_en.json()["detail"]
    partner_ztl.ais_registration_status = 201


def test_ais_only_registration_log_classification_and_pii_redaction(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Expected 400 'Company already exists' stays at WARNING; other 400s log redacted ERROR."""
    session = register(client, "aislogs@example.no")
    company, _ = _create_company(client, orgnr=ORGNR_A, name="AisLog AS", session=session)

    # 1. Expected ZTL registry conflict -> WARNING only (never pollutes /drift/ server_error)
    partner_ztl.ais_registration_status = 400
    partner_ztl.ais_registration_message = f"Company {ORGNR_A} already exists"
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="myntos.integrations.ztl"):
        dup = write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/betalinger/bankkobling/onboarding",
            json={"ais_only": True},
        )
    assert dup.status_code == 409, dup.text
    ztl_records = [r for r in caplog.records if r.name == "myntos.integrations.ztl"]
    assert ztl_records, "Expected a WARNING record for handled AIS duplicate conflict"
    assert all(r.levelno == logging.WARNING for r in ztl_records)
    warning_msg = "\n".join(r.getMessage() for r in ztl_records)
    assert "reason=Company <num> already exists" in warning_msg
    assert ORGNR_A not in warning_msg

    # 2. Genuine upstream 400 failure -> stays at ERROR with scrubbed zero-PII reason
    partner_ztl.ais_registration_message = (
        f"Partner not enabled for AIS registration org {ORGNR_A} "
        "iban NO9386011117947 mail user@example.no"
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="myntos.integrations.ztl"):
        failed = write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/betalinger/bankkobling/onboarding",
            json={"ais_only": True},
        )
    assert failed.status_code == 422, failed.text
    err_records = [
        r
        for r in caplog.records
        if r.name == "myntos.integrations.ztl" and r.levelno >= logging.ERROR
    ]
    assert err_records, "Non-duplicate ZTL 400 must still be logged at ERROR"
    err_msg = "\n".join(r.getMessage() for r in err_records)
    assert (
        "reason=Partner not enabled for AIS registration org <num> iban <iban> mail <email>"
        in err_msg
    )
    assert ORGNR_A not in err_msg
    assert "NO9386011117947" not in err_msg
    assert "user@example.no" not in err_msg

    partner_ztl.ais_registration_status = 201
    partner_ztl.ais_registration_message = "Company already exists"


def test_dnb_business_user_id_validation_and_upstream_400_warning_log(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """DNB business consents validate 2 letters + 5 digits upfront and log ZTL 400 at WARNING."""
    session = register(client, "dnbuserid@example.no")
    company, _ = _create_company(client, orgnr=ORGNR_A, name="DnbConsent AS", session=session)
    company_id = company["id"]

    # 1. Submitting an 11-digit national ID on DNB BUSINESS is caught upfront (nb + en)
    calls_before = len(partner_ztl.recorded_requests)
    bad_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "bic": "DNBANOKK",
            "bank_user_id": "010190 12345",
            "country_code": "NO",
            "usage": "BUSINESS",
            "redirect_uri": "https://myntos.no/organisasjon/?bank_flow=consent",
            "valid_days": 180,
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert bad_nb.status_code == 422, bad_nb.text
    assert "7-tegns bruker-ID" in bad_nb.json()["detail"]
    assert "TB12345" in bad_nb.json()["detail"]
    assert len(partner_ztl.recorded_requests) == calls_before

    bad_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "bic": "DNBANOKK",
            "bank_user_id": "01019012345",
            "country_code": "NO",
            "usage": "BUSINESS",
            "redirect_uri": "https://myntos.no/organisasjon/?bank_flow=consent",
            "valid_days": 180,
        },
        headers={"User-Agent": BROWSER_UA, "Accept-Language": "en"},
    )
    assert bad_en.status_code == 422, bad_en.text
    assert "7-character corporate user ID" in bad_en.json()["detail"]

    # 2. Lowercase + spaces on DNB BUSINESS normalizes cleanly to uppercase before calling ZTL
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "bic": "DNBANOKK",
            "bank_user_id": "tb 12345",
            "country_code": "NO",
            "usage": "BUSINESS",
            "redirect_uri": "https://myntos.no/organisasjon/?bank_flow=consent",
            "valid_days": 180,
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert ok.status_code == 201, ok.text
    consent_calls = [
        body
        for m, p, body in partner_ztl.recorded_requests
        if m == "POST" and p == "/api/v2/consents"
    ]
    assert consent_calls and consent_calls[-1]["userId"] == "TB12345"

    # 3. Direct ZTL Invalid userId 400 logs at WARNING (never ERROR) and maps cleanly
    partner_ztl.consent_error_status = 400
    partner_ztl.consent_error_message = (
        "Invalid userId (DNB requires userId with 2 characters and 5 digits)"
    )
    caplog.clear()
    try:
        with caplog.at_level(logging.WARNING, logger="myntos.integrations.ztl"):
            upstream_bad = write(
                client,
                "POST",
                f"/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke",
                json={
                    "provider": "ztl",
                    "bic": "DNBANOKK",
                    "bank_user_id": "TB12345",
                    "country_code": "NO",
                    "usage": "BUSINESS",
                    "redirect_uri": "https://myntos.no/organisasjon/?bank_flow=consent",
                    "valid_days": 180,
                },
                headers={"User-Agent": BROWSER_UA},
            )
    finally:
        partner_ztl.consent_error_status = None
        partner_ztl.consent_error_message = ""

    assert upstream_bad.status_code == 422, upstream_bad.text
    assert "DNB Bedrift krever din 7-tegns bruker-ID" in upstream_bad.json()["detail"]
    ztl_logs = [r for r in caplog.records if r.name == "myntos.integrations.ztl"]
    assert ztl_logs, "Expected WARNING log for ZTL 400 Invalid userId"
    assert all(r.levelno == logging.WARNING for r in ztl_logs)
