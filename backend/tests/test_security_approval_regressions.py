"""Regression tests for auth, approvals, OCR query scoping, attestering, and worker guards.

Covers:
- Approval fingerprint precision & completeness:
  - Unrelated MVA/next-year vouchers do not cancel waiting approvals.
  - A-melding end date/reason/FTE mutations flip the approval fingerprint.
  - Aksjonærregister opening-holding redistributions (100/0 -> 1/99) flip the fingerprint.
  - Årsregnskap notes, account mapping, prior-year overrides, and contact/representative
    edits flip the approval fingerprint.
- OCR matching query scoping: only matched KID/settled SalesDocuments are loaded.
- Mandatory 2FA session enforcement: password-only login is refused even if the user
  owns a passkey; passkey/TOTP login succeeds; in-session 2FA enrollment stamps the session.
- Quote share link agent protection: requires human approval and redacts token/portal_url
  for quote links and quote emails requested by agent keys.
- Two-person supplier invoice approval covers bank account across pain.001 and ZTL.
- Local development background worker guard (`uvicorn --reload` + `Makefile`).
- Concurrent agent refresh within the 30-second grace window does not revoke valid siblings.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos import main as myntos_main
from myntos.aarsregnskap.models import AarsregnskapDraft
from myntos.aksjonaer.models import ShareClass, Shareholder, ShareOpeningHolding
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import agent_keys, totp
from myntos.auth.agent_keys import StoppedForReuse
from myntos.auth.approval_fingerprints import compute_target_fingerprint
from myntos.auth.passkeys import b64url_encode
from myntos.core import clock, doc_mail
from myntos.core.clock import utc_now
from myntos.domain.bank.ocr import build_nets_ocr_file
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.identity.models import UserSession
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employment
from tests._ztl_test_helpers import (
    BROWSER_UA,
    CREDITOR_NO,
    CREDITOR_NO_2,
    FakeZtlServer,
    _setup_ready_account,
)
from tests._ztl_test_helpers import (
    fake_ztl as fake_ztl,
)
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    agent_header,
    join_company,
    register,
    verify_latest_email,
    write,
)
from tests.test_dokument_portal import portal_client as portal_client
from tests.test_faktura_api import create_draft, issue
from tests.test_lonn import (
    TENOR_FNR_1,
)
from tests.test_lonn import (
    payroll_pii_key as payroll_pii_key,
)
from tests.test_passkeys_oauth_mcp import (
    _make_assertion,
    _make_es256_attestation,
    _verify_email,
)

YEAR = utc_now().year
PRIOR_YEAR = YEAR - 1


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _run_db(client: TestClient, coro_fn: Any) -> Any:
    factory = _sessions(client)

    async def _go() -> Any:
        async with factory() as db:
            res = await coro_fn(db)
            await db.commit()
            return res

    return asyncio.run(_go())


def _create_company(
    client: TestClient,
    *,
    email: str = "reg-owner@example.no",
    orgnr: str = "910000004",
    name: str = "Regresjon AS",
    first_year: int = PRIOR_YEAR,
    bank_account: str = "15062033158",
) -> tuple[dict[str, Any], dict[str, Any]]:
    sess = register(client, email, full_name="Eier Regresjon")
    org_id = int(sess["memberships"][0]["organization_id"])
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": first_year,
            "address_line": "Karl Johans gate 22",
            "postal_code": "0159",
            "city": "Oslo",
            "vat_registered": True,
            "in_foretaksregisteret": True,
            "bank_account": bank_account,
            "organisation_form": "AS",
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json()), sess


# --- 1. Approval fingerprints: unrelated vouchers & full filing coverage -------


def test_mva_and_year_end_fingerprints_ignore_unrelated_vouchers(client: TestClient) -> None:
    """Posting vouchers outside the MVA term or in a later year keeps waiting approvals valid."""
    company, _ = _create_company(client, email="fp-unrelated@example.no", first_year=PRIOR_YEAR)
    cid = int(company["id"])

    async def _fp(path: str, body: dict[str, Any]) -> str | None:
        async with _sessions(client)() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            return await compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                path,
                body=json.dumps(body).encode("utf-8"),
            )

    mva_path = f"/api/v1/companies/{cid}/mva/termin/send"
    mva_body = {"aar": YEAR, "termin": 1}
    mva_before = asyncio.run(_fp(mva_path, mva_body))

    aars_path = f"/api/v1/companies/{cid}/aarsregnskap/send"
    aars_body = {"aar": PRIOR_YEAR}
    aars_before = asyncio.run(_fp(aars_path, aars_body))

    skatt_path = f"/api/v1/companies/{cid}/skattemelding/kontroll"
    skatt_body = {"aar": PRIOR_YEAR}
    skatt_before = asyncio.run(_fp(skatt_path, skatt_body))

    # Post an unrelated voucher in term 2 (April) of YEAR with a VAT code.
    term2_voucher = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{YEAR}-04-15",
            "gross_amount": "1000.00",
            "tax_code": "1",
            "description": "Kontorrekvisita i termin 2",
        },
    )
    assert term2_voucher.status_code == 201, term2_voucher.text

    # Post a non-VAT bank transfer inside term 1 (January) of YEAR.
    non_vat_term1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": f"{YEAR}-01-20",
            "description": "Intern overføring uten MVA",
            "explanation": "Overføring mellom kasse og bank uten mva-påvirkning.",
            "lines": [
                {"account_number": "1920", "debit": "500.00", "credit": "0.00"},
                {"account_number": "1900", "debit": "0.00", "credit": "500.00"},
            ],
        },
    )
    assert non_vat_term1.status_code == 201, non_vat_term1.text

    # None of these unrelated vouchers should cancel term-1 MVA or PRIOR_YEAR year-end approvals.
    assert asyncio.run(_fp(mva_path, mva_body)) == mva_before
    assert asyncio.run(_fp(aars_path, aars_body)) == aars_before
    assert asyncio.run(_fp(skatt_path, skatt_body)) == skatt_before

    # Posting a VAT-bearing voucher inside term 1 MUST flip the term-1 MVA fingerprint.
    term1_vat = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{YEAR}-01-25",
            "gross_amount": "1250.00",
            "tax_code": "1",
            "description": "Varekjøp med MVA i termin 1",
        },
    )
    assert term1_vat.status_code == 201, term1_vat.text
    assert asyncio.run(_fp(mva_path, mva_body)) != mva_before


def test_amelding_aksjonaer_and_aarsregnskap_fingerprints_detect_full_payload_edits(
    client: TestClient,
    payroll_pii_key: str,
) -> None:
    """Filing fingerprints must cover A-melding employment details, RF-1086 holdings,
    and Årsregnskap notes/mappings/comparatives/contacts.
    """
    del payroll_pii_key
    company, _ = _create_company(client, email="fp-full@example.no", first_year=PRIOR_YEAR)
    cid = int(company["id"])

    async def _fp(path: str, body: dict[str, Any]) -> str | None:
        async with _sessions(client)() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            return await compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                path,
                body=json.dumps(body).encode("utf-8"),
            )

    # --- A. A-melding: end_date / end_reason / fte_percent mutations ---
    emp_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Kari Ansatt", "fnr": TENOR_FNR_1},
    )
    assert emp_res.status_code == 201, emp_res.text
    emp_id = int(emp_res.json()["id"])
    af_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": f"{PRIOR_YEAR}-01-01",
            "monthly_salary": "50000.00",
            "occupation_code": "2512101",
            "fte_percent": "100.00",
            "hours_per_week": "37.50",
        },
    )
    assert af_res.status_code == 201, af_res.text

    am_path = f"/api/v1/companies/{cid}/amelding/send"
    am_body = {"year": PRIOR_YEAR, "month": 6}
    am_initial = asyncio.run(_fp(am_path, am_body))
    assert am_initial is not None

    async def _set_emp_end(db: AsyncSession) -> None:
        employment = await db.scalar(select(Employment).where(Employment.employee_id == emp_id))
        assert employment is not None
        employment.end_date = date(PRIOR_YEAR, 6, 30)
        employment.end_reason = "arbeidstakerHarSagtOppSelv"

    _run_db(client, _set_emp_end)
    am_after_end = asyncio.run(_fp(am_path, am_body))
    assert am_after_end != am_initial

    async def _change_emp_fte(db: AsyncSession) -> None:
        employment = await db.scalar(select(Employment).where(Employment.employee_id == emp_id))
        assert employment is not None
        employment.fte_percent = Decimal("60.00")

    _run_db(client, _change_emp_fte)
    am_after_fte = asyncio.run(_fp(am_path, am_body))
    assert am_after_fte != am_after_end

    # --- B. Aksjonærregister: opening holdings 100/0 -> 1/99 (same total 100!) ---
    async def _seed_share_register(db: AsyncSession) -> tuple[int, int, int]:
        sc = ShareClass(
            company_id=cid,
            code="01",
            name="Ordinære aksjer",
            opening_year=PRIOR_YEAR - 1,
            opening_shares=100,
            opening_par_value=Decimal("300.000000"),
            opening_share_capital=Decimal("30000.00"),
            opening_paid_in_capital=Decimal("30000.00"),
            opening_paid_in_premium=Decimal("0.00"),
        )
        sh_a = Shareholder(
            company_id=cid,
            kind="person",
            name="Aksjonær A",
            national_id="01018012345",
            country_code="NO",
        )
        sh_b = Shareholder(
            company_id=cid,
            kind="person",
            name="Aksjonær B",
            national_id="02028012345",
            country_code="NO",
        )
        db.add_all([sc, sh_a, sh_b])
        await db.flush()
        h_a = ShareOpeningHolding(
            company_id=cid, share_class_id=sc.id, shareholder_id=sh_a.id, shares=100
        )
        h_b = ShareOpeningHolding(
            company_id=cid, share_class_id=sc.id, shareholder_id=sh_b.id, shares=0
        )
        db.add_all([h_a, h_b])
        await db.flush()
        return sc.id, h_a.id, h_b.id

    sc_id, ha_id, hb_id = _run_db(client, _seed_share_register)
    aks_path = f"/api/v1/companies/{cid}/aksjonaer/send"
    aks_body = {"aar": PRIOR_YEAR, "share_class_id": sc_id}
    aks_before = asyncio.run(_fp(aks_path, aks_body))

    async def _flip_holdings(db: AsyncSession) -> None:
        h_a = await db.get(ShareOpeningHolding, ha_id)
        h_b = await db.get(ShareOpeningHolding, hb_id)
        assert h_a is not None and h_b is not None
        h_a.shares = 1
        h_b.shares = 99

    _run_db(client, _flip_holdings)
    aks_after = asyncio.run(_fp(aks_path, aks_body))
    assert aks_after != aks_before

    # --- C. Årsregnskap: notes, account mapping, prior-year overrides, contact details ---
    aars_path = f"/api/v1/companies/{cid}/aarsregnskap/send"
    aars_body = {"aar": PRIOR_YEAR}
    aars_0 = asyncio.run(_fp(aars_path, aars_body))

    async def _seed_or_edit_draft(db: AsyncSession, **updates: Any) -> None:
        draft = await db.scalar(
            select(AarsregnskapDraft).where(
                AarsregnskapDraft.company_id == cid,
                AarsregnskapDraft.year == PRIOR_YEAR,
            )
        )
        if draft is None:
            draft = AarsregnskapDraft(company_id=cid, year=PRIOR_YEAR)
            db.add(draft)
        for k, v in updates.items():
            setattr(draft, k, v)

    # 1) Note text change
    _run_db(
        client,
        lambda db: _seed_or_edit_draft(db, notes={"regnskapsprinsipper": "Endret notetekst"}),
    )
    aars_1 = asyncio.run(_fp(aars_path, aars_body))
    assert aars_1 != aars_0

    # 2) Account mapping change
    _run_db(client, lambda db: _seed_or_edit_draft(db, account_mapping={"6800": "annenDriftskost"}))
    aars_2 = asyncio.run(_fp(aars_path, aars_body))
    assert aars_2 != aars_1

    # 3) Prior-year comparative override change
    _run_db(
        client,
        lambda db: _seed_or_edit_draft(db, prior_year_overrides={"salgsinntekt": 250000}),
    )
    aars_3 = asyncio.run(_fp(aars_path, aars_body))
    assert aars_3 != aars_2

    # 4) Contact / representative change
    _run_db(
        client,
        lambda db: _seed_or_edit_draft(
            db,
            confirming_representative="Daglig Leder",
            contact_email="regnskap@example.no",
        ),
    )
    aars_4 = asyncio.run(_fp(aars_path, aars_body))
    assert aars_4 != aars_3


# --- 2. OCR matching loads only matched KID / settled invoices -----------------


def test_ocr_evaluate_items_loads_only_matched_sales_documents(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_evaluate_items must not load unrelated SalesDocuments when matching OCR KIDs."""
    company, _ = _create_company(client, email="ocr-scope@example.no", first_year=YEAR)
    cid = int(company["id"])

    # Enable OCR on the company's bank account so issued invoices get KID references.
    bank_acct_id = int(company["bank_accounts"][0]["id"])
    upd_bank = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_acct_id}",
        json={"ocr_enabled": True, "ocr_kid_format": "unik", "ocr_kid_length": 10},
    )
    assert upd_bank.status_code == 200, upd_bank.text

    # Issue 6 invoices; only the 1st invoice's KID will appear in the OCR file.
    issued_docs: list[dict[str, Any]] = []
    for i in range(6):
        draft = create_draft(
            client,
            cid,
            buyer_name=f"Kunde {i} AS",
            lines=[
                {
                    "description": f"Konsulent {i}",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        )
        issued_resp = issue(client, cid, draft["id"])
        assert issued_resp.status_code == 201, issued_resp.text
        issued_docs.append(issued_resp.json())

    target = issued_docs[0]
    target_kid = str(target["payment_reference"])
    assert target_kid

    seen_doc_counts: list[int] = []
    real_settlements = faktura_payments.settlements

    async def _spy_settlements(
        db: AsyncSession,
        *,
        company: Company,
        documents: Any,
    ) -> Any:
        docs_list = list(documents)
        seen_doc_counts.append(len(docs_list))
        return await real_settlements(db, company=company, documents=docs_list)

    monkeypatch.setattr(faktura_payments, "settlements", _spy_settlements)

    ocr_bytes = build_nets_ocr_file(
        agreement_id="123456789",
        account_number=company["bank_accounts"][0]["account"],
        transmission_no="0000001",
        payments=[
            (
                target_kid,
                Decimal(str(target["gross_total"])),
                date(YEAR, 2, 10),
                "12345678903",
            )
        ],
    )
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/ocr/importer",
        files={"file": ("ocr.txt", ocr_bytes, "text/plain")},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["matched_count"] == 1
    assert seen_doc_counts and all(c == 1 for c in seen_doc_counts), (
        f"Expected only the 1 matching invoice to be loaded, got counts={seen_doc_counts}"
    )


# --- 3. Mandatory 2FA cannot be satisfied with password-only login -------------


def test_required_2fa_blocks_password_only_login_even_when_user_owns_passkey(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owning a passkey must NOT satisfy mandatory 2FA on a password-only browser session."""
    from cryptography.fernet import Fernet

    from myntos.core.config import get_settings

    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    company, _ = _create_company(client, email="mfa-enforced@example.no", first_year=YEAR)
    cid = int(company["id"])
    _verify_email(client, email="mfa-enforced@example.no")

    # Enable mandatory 2FA on the company.
    pol = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/sikkerhet/2fa-policy",
        json={"require_2fa_all": True, "require_2fa_accountants": True},
    )
    assert pol.status_code == 200, pol.text

    # Before enrolling any 2FA, books are blocked.
    assert client.get(f"/api/v1/companies/{cid}/kontoplan").status_code == 403

    # Register a passkey in the current session -> stamps session.mfa_verified_at so
    # the user is immediately unblocked in their enrollment session.
    begin = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/begin",
        json={"password": PASSWORD},
    )
    assert begin.status_code == 200, begin.text
    opts = begin.json()
    priv = ec.generate_private_key(ec.SECP256R1())
    cred_id = secrets.token_bytes(32)
    cred_id_b64 = b64url_encode(cred_id)
    att = _make_es256_attestation(private_key=priv, rp_id=opts["rp"]["id"], credential_id=cred_id)
    cd = json.dumps(
        {"type": "webauthn.create", "challenge": opts["challenge"], "origin": TEST_ORIGIN}
    ).encode("utf-8")
    fin = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": cred_id_b64,
            "client_data_json": b64url_encode(cd),
            "attestation_object": b64url_encode(att),
            "device_name": "Touch ID",
        },
    )
    assert fin.status_code == 201, fin.text
    assert client.get(f"/api/v1/companies/{cid}/kontoplan").status_code == 200

    # Now log in from a fresh browser client using PASSWORD ONLY (despite owning a passkey!).
    pw_client = TestClient(client.app, base_url=TEST_ORIGIN)
    pw_login = write(
        pw_client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "mfa-enforced@example.no", "password": PASSWORD},
    )
    assert pw_login.status_code == 200, pw_login.text

    # Password-only session MUST be refused on the 2FA-required company!
    blocked = pw_client.get(f"/api/v1/companies/{cid}/kontoplan")
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["code"] == "two_factor_required"
    assert "passnøkkel" in blocked.json()["detail"].lower()

    # GET /companies must also redact books-only fields when the session lacks MFA.
    listed = pw_client.get("/api/v1/companies")
    assert listed.status_code == 200
    comp_entry = next(c for c in listed.json() if c["id"] == cid)
    assert comp_entry["bank_accounts"] == []

    # Now log in with the PASSKEY from a fresh client -> MUST SUCCEED!
    pk_client = TestClient(client.app, base_url=TEST_ORIGIN)
    l_begin = pk_client.post(
        "/api/v1/auth/passkeys/login/begin",
        json={"email": "mfa-enforced@example.no"},
        headers={"Origin": TEST_ORIGIN},
    )
    assert l_begin.status_code == 200, l_begin.text
    l_opts = l_begin.json()
    cd_b64, ad_b64, sig_b64 = _make_assertion(
        private_key=priv,
        rp_id=l_opts["rpId"],
        challenge=l_opts["challenge"],
        origin=TEST_ORIGIN,
        sign_count=1,
    )
    l_fin = pk_client.post(
        "/api/v1/auth/passkeys/login/finish",
        json={
            "credential_id": cred_id_b64,
            "client_data_json": cd_b64,
            "authenticator_data": ad_b64,
            "signature": sig_b64,
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert l_fin.status_code == 200, l_fin.text
    assert pk_client.get(f"/api/v1/companies/{cid}/kontoplan").status_code == 200

    # Verify session rows carry exact auth_method and mfa_verified_at.
    async def _check_sessions(db: AsyncSession) -> list[tuple[str | None, bool]]:
        rows = list(await db.scalars(select(UserSession).order_by(UserSession.id.asc())))
        return [(r.auth_method, r.mfa_verified_at is not None) for r in rows]

    sess_flags = _run_db(client, _check_sessions)
    assert ("password", False) in sess_flags
    assert ("passkey", True) in sess_flags

    # Also test in-session TOTP confirmation stamps mfa_verified_at on a password session.
    totp_start = write(pw_client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert totp_start.status_code == 200, totp_start.text
    secret = totp_start.json()["secret"]
    code = totp.totp_code(secret, now=utc_now())
    totp_confirm = write(pw_client, "POST", "/api/v1/account/totp/confirm", json={"code": code})
    assert totp_confirm.status_code == 200, totp_confirm.text
    assert pw_client.get(f"/api/v1/companies/{cid}/kontoplan").status_code == 200
    get_settings.cache_clear()


# --- 4. Quote share link requires approval and redacts quote token for agents ---


def test_agent_cannot_obtain_quote_share_link_token_even_after_approval(
    portal_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Agent keys must require approval for delingslenker and never receive quote tokens."""
    company, _ = _create_company(portal_client, email="quote-sec@example.no", first_year=YEAR)
    cid = int(company["id"])
    _verify_email(portal_client, email="quote-sec@example.no")

    # Create a customer party and an open quote (tilbud).
    party = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS", "email": "kunde@example.no"},
    )
    assert party.status_code == 201, party.text
    pid = int(party.json()["id"])

    quote = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "party_id": pid,
            "customer_name": "Kunde AS",
            "issue_date": date(YEAR, 3, 1).isoformat(),
            "valid_until": date(YEAR, 4, 1).isoformat(),
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "1",
                    "unit_price": "10000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert quote.status_code == 201, quote.text
    qid = int(quote.json()["id"])

    # Human session receives token and portal_url directly.
    human_link = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": qid, "expires_in_days": 14},
    )
    assert human_link.status_code == 201, human_link.text
    assert human_link.json()["token"]
    assert human_link.json()["portal_url"]

    # Agent key with write+post scopes MUST still be routed to human approval (202).
    hdrs = agent_header(portal_client, cid, scopes=("read", "write", "post"))
    agent_req = portal_client.post(
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": qid, "expires_in_days": 14},
        headers=hdrs,
    )
    assert agent_req.status_code == 202, agent_req.text
    approval_id = int(agent_req.json()["approval_id"])

    # Even after human approval, the replay result MUST redact token and portal_url for quotes!
    approved = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    replay_body = approved.json()["result"]
    assert replay_body["token"] is None
    assert replay_body["portal_url"] is None

    # Agent reading the approval record also sees no quote token or URL.
    seen_by_agent = portal_client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}",
        headers=hdrs,
    )
    assert seen_by_agent.status_code == 200
    assert seen_by_agent.json()["result"]["token"] is None
    assert seen_by_agent.json()["result"]["portal_url"] is None

    # Sending a quote email via agent key (after approval) must also omit portal_url.
    monkeypatch.setenv("EEA_DOC_MAIL_HTTP_URL", "https://mail.eea.example/send")
    monkeypatch.setenv("EEA_DOC_MAIL_HTTP_API_KEY", "test-eea-key")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos.no")
    monkeypatch.setattr(
        doc_mail,
        "_http_client",
        lambda _timeout: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"ok": True}))
        ),
    )
    mail_req = portal_client.post(
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "tilbud",
            "document_ref_id": qid,
            "recipient_email": "kunde@example.no",
            "include_portal_link": True,
        },
        headers=hdrs,
    )
    assert mail_req.status_code == 202, mail_req.text
    mail_approval_id = int(mail_req.json()["approval_id"])
    mail_approved = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{mail_approval_id}/godkjenn",
        json={"files": []},
    )
    assert mail_approved.status_code == 200, mail_approved.text
    assert mail_approved.json()["result"]["portal_url"] is None


# --- 5. Two-person bill approval covers supplier bank account ------------------


def test_two_person_bill_approval_enforces_bank_account_on_pain001_and_ztl(
    client: TestClient,
    fake_ztl: FakeZtlServer,
) -> None:
    """Paying an approved supplier invoice to a different bank account must be refused."""
    company, _ = _create_company(client, email="att-eier@example.no", first_year=YEAR)
    cid = int(company["id"])
    verify_latest_email(client)

    # Invite two other members: a bookkeeper who submits and an admin who co-approves.
    join_company(client, cid, email="att-innsender@example.no", role="member")
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": "att-eier@example.no", "password": PASSWORD},
        ).status_code
        == 200
    )
    join_company(client, cid, email="att-godkjenner2@example.no", role="admin")
    # Sign back in as owner.
    login_owner = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "att-eier@example.no", "password": PASSWORD},
    )
    assert login_owner.status_code == 200

    # Create a two-person payment-blocking rule for supplier invoices >= 1 000 kr.
    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "To-trinns over 1000 kr",
            "document_kind": "leverandorfaktura",
            "min_amount": "1000.00",
            "require_two_approvers": True,
            "block_payment_until_approved": True,
        },
    )
    assert rule.status_code == 201, rule.text

    # Create supplier with Account A and invoice.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "name": "Leverandør Konto AS",
            "orgnr": "915933149",
            "bank_account": CREDITOR_NO,
        },
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    today = date.today()
    due_d = today + timedelta(days=5)
    while due_d.weekday() >= 5:
        due_d += timedelta(days=1)
    inv_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": "INV-BANK-1",
            "invoice_date": today.isoformat(),
            "due_date": due_d.isoformat(),
            "supplier_bank_account": CREDITOR_NO,
            "lines": [
                {
                    "type_code": "varekjop",
                    "gross_amount": "5000.00",
                    "tax_code": "1",
                    "description": "Varer",
                }
            ],
        },
    )
    assert inv_res.status_code == 201, inv_res.text
    inv_id = int(inv_res.json()["id"])

    # Bookkeeper submits for approval -> snapshots approved_bank_account = CREDITOR_NO.
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": "att-innsender@example.no", "password": PASSWORD},
        ).status_code
        == 200
    )
    sub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv_id},
    )
    assert sub.status_code == 201, sub.text
    req_id = int(sub.json()["id"])
    assert sub.json()["approved_bank_account"] == CREDITOR_NO

    # Approver 1 (owner) approves.
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": "att-eier@example.no", "password": PASSWORD},
        ).status_code
        == 200
    )
    a1 = write(
        client, "POST", f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn"
    )
    assert a1.status_code == 200, a1.text

    # Approver 2 (admin) approves -> reaches GODKJENT.
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": "att-godkjenner2@example.no", "password": PASSWORD},
        ).status_code
        == 200
    )
    a2 = write(
        client, "POST", f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn"
    )
    assert a2.status_code == 200, a2.text
    assert a2.json()["status"] == "godkjent"
    assert a2.json()["approved_bank_account"] == CREDITOR_NO

    # Switch back to owner and test payment blocking against Account B (different account!).
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": "att-eier@example.no", "password": PASSWORD},
        ).status_code
        == 200
    )

    # 1) pain.001 payment batch to Account B MUST be refused with 409!
    source_bank_id = int(company["bank_accounts"][0]["id"])
    bad_pain = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_bank_id,
            "execution_date": due_d.isoformat(),
            "supplier_items": [
                {
                    "supplier_invoice_id": inv_id,
                    "creditor_account": CREDITOR_NO_2,
                    "amount": "5000.00",
                    "remittance_info": "INV-BANK-1",
                }
            ],
        },
    )
    assert bad_pain.status_code == 409, bad_pain.text
    assert bad_pain.json()["code"] == "approval_required_before_payment"

    # 2) ZTL bank payment to Account B MUST also be refused with 409!
    _, connected_acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    bad_ztl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": connected_acct_id,
            "items": [
                {
                    "supplier_invoice_id": inv_id,
                    "creditor_name": "Leverandør Konto AS",
                    "creditor_account": CREDITOR_NO_2,
                    "amount": "5000.00",
                    "due_date": due_d.isoformat(),
                    "message": "INV-BANK-1",
                }
            ],
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert bad_ztl.status_code == 409, bad_ztl.text

    # 3) Paying to the APPROVED Account A (formatted with dots!) MUST SUCCEED!
    formatted_a = f"{CREDITOR_NO[:4]}.{CREDITOR_NO[4:6]}.{CREDITOR_NO[6:]}"
    ok_pain = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_bank_id,
            "execution_date": due_d.isoformat(),
            "supplier_items": [
                {
                    "supplier_invoice_id": inv_id,
                    "creditor_account": formatted_a,
                    "amount": "5000.00",
                    "remittance_info": "INV-BANK-1",
                }
            ],
        },
    )
    assert ok_pain.status_code == 201, ok_pain.text


# --- 6. Local backend background task guard -----------------------------------


def test_background_tasks_guard_disables_sweeps_under_reload_and_makefile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """uvicorn --reload in auto mode must not launch background sweeps; Makefile sets never."""
    real_is_reload = myntos_main._is_reload_process
    monkeypatch.delenv("MYNTOS_BACKGROUND_TASKS", raising=False)
    monkeypatch.delenv("RUN_MAIN", raising=False)
    monkeypatch.setattr(myntos_main, "_is_reload_process", lambda: False)
    assert myntos_main._background_tasks_mode() == "auto"

    # Under uvicorn --reload, auto resolves to disabling background leader lock.
    monkeypatch.setattr(myntos_main, "_is_reload_process", lambda: True)
    enabled_reload, lock_reload = asyncio.run(
        myntos_main._acquire_background_leader_lock(use_real_engine=True)
    )
    assert enabled_reload is False
    assert lock_reload is None

    # Explicit MYNTOS_BACKGROUND_TASKS=always overrides reload guard.
    monkeypatch.setenv("MYNTOS_BACKGROUND_TASKS", "always")
    assert myntos_main._background_tasks_mode() == "always"
    enabled_always, _ = asyncio.run(
        myntos_main._acquire_background_leader_lock(use_real_engine=True)
    )
    assert enabled_always is True

    # Explicit MYNTOS_BACKGROUND_TASKS=never disables even without reload.
    monkeypatch.setenv("MYNTOS_BACKGROUND_TASKS", "never")
    monkeypatch.setattr(myntos_main, "_is_reload_process", lambda: False)
    assert myntos_main._background_tasks_mode() == "never"
    enabled_never, _ = asyncio.run(
        myntos_main._acquire_background_leader_lock(use_real_engine=True)
    )
    assert enabled_never is False

    # _is_reload_process detects RUN_MAIN=true and --reload flag in sys.argv.
    monkeypatch.setattr(myntos_main, "_is_reload_process", real_is_reload)
    monkeypatch.setattr(sys, "argv", ["uvicorn", "myntos.main:app", "--reload"])
    assert myntos_main._is_reload_process() is True

    # Verify Makefile sets MYNTOS_BACKGROUND_TASKS ?= never for local `make backend`.
    makefile_path = Path(__file__).resolve().parents[2] / "Makefile"
    makefile_text = makefile_path.read_text(encoding="utf-8")
    assert "MYNTOS_BACKGROUND_TASKS ?= never" in makefile_text
    assert "MYNTOS_BACKGROUND_TASKS=$(MYNTOS_BACKGROUND_TASKS)" in makefile_text


# --- 7. Concurrent agent refresh within grace window ---------------------------


def test_concurrent_agent_refresh_within_grace_window_keeps_first_minted_token_valid(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two concurrent refreshes within 30s must not retire the first newly minted token,
    while replaying an old token after > 30s must still raise StoppedForReuse.
    """
    company, _ = _create_company(client, email="agent-race@example.no", first_year=YEAR)
    cid = int(company["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Race Agent", "scopes": ["read"]},
    )
    assert created.status_code == 201, created.text
    conn_key = created.json()["connection_key"]

    base_time = utc_now()
    current_time = [base_time]

    def _fake_now() -> Any:
        return current_time[0]

    monkeypatch.setattr(agent_keys, "utc_now", _fake_now)
    monkeypatch.setattr(clock, "utc_now", _fake_now)

    exchanged = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": conn_key},
    )
    assert exchanged.status_code == 200, exchanged.text
    r0 = exchanged.json()["refresh_token"]

    # Two concurrent workers refresh with R0 within the 30s grace window.
    current_time[0] = base_time + timedelta(seconds=5)
    ref1 = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": r0},
    )
    assert ref1.status_code == 200, ref1.text
    r1 = ref1.json()["refresh_token"]

    current_time[0] = base_time + timedelta(seconds=8)
    ref2 = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": r0},
    )
    assert ref2.status_code == 200, ref2.text

    # 60 seconds later (past the 30s grace window), using R1 (first minted) MUST SUCCEED!
    current_time[0] = base_time + timedelta(seconds=68)
    ref3 = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": r1},
    )
    assert ref3.status_code == 200, ref3.text

    # Replaying R0 past the grace window MUST STILL trigger StoppedForReuse and revoke the key!
    current_time[0] = base_time + timedelta(seconds=120)

    async def _replay_old(db: AsyncSession) -> None:
        outcome = await agent_keys.refresh(db, r0, client="test-agent")
        assert isinstance(outcome, StoppedForReuse)

    _run_db(client, _replay_old)
