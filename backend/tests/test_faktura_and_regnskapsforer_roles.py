"""Exhaustive isolation and workflow tests for ``FAKTURA`` and ``REGNSKAPSFORER`` roles."""

from __future__ import annotations

import re
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from myntos.auth.company_2fa import PRIVILEGED_2FA_ROLES
from myntos.domain.identity.access import Permission, has_permission, permissions_for
from myntos.domain.identity.invitation_mail import invitation_mail
from myntos.domain.identity.models import OrganizationRole
from tests.conftest import app_openapi_schema, register, verify_latest_email, write

COMPANY_ORGNR = "910000004"
THIS_YEAR = date.today().year


def _new_client(base_client: TestClient) -> TestClient:
    return TestClient(base_client.app, base_url=str(base_client.base_url))


def _setup_owner_company(owner_client: TestClient, *, email: str) -> dict[str, Any]:
    session = register(
        owner_client,
        email=email,
        full_name="Ola Eier",
        organization_name="Nordlys Holding AS",
    )
    org_id = int(session["memberships"][0]["organization_id"])
    res = write(
        owner_client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": COMPANY_ORGNR,
            "name": "Nordlys Drift AS",
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    company: dict[str, Any] = res.json()
    return company


def _invite_and_accept_role(
    owner_client: TestClient,
    company_id: int,
    *,
    role: str,
    email: str,
    full_name: str,
    expect_email_verification: bool = False,
) -> tuple[TestClient, dict[str, Any]]:
    inv_res = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": email, "role": role, "full_name": full_name},
    )
    assert inv_res.status_code == 201, inv_res.text
    inv = inv_res.json()
    assert inv["role"] == role
    invite_url = inv["invite_url"]
    assert invite_url is not None
    parsed = urlparse(invite_url)
    token = parse_qs(parsed.fragment or parsed.query)["token"][0]

    member_client = _new_client(owner_client)
    register(
        member_client,
        email=email,
        full_name=full_name,
        organization_name=f"{full_name} privat",
    )
    if expect_email_verification:
        refused = write(
            member_client, "POST", "/api/v1/auth/invitations/accept", json={"token": token}
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "email_verification_required"
        verify_latest_email(member_client, email=email)
    acc = write(member_client, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert acc.status_code == 200, acc.text
    return member_client, inv


def test_faktura_and_regnskapsforer_permission_matrices_and_mail() -> None:
    assert permissions_for(OrganizationRole.FAKTURA) == frozenset(
        {
            Permission.INVOICES_READ,
            Permission.INVOICES_WRITE,
            Permission.QUOTES_READ,
            Permission.QUOTES_WRITE,
            Permission.CUSTOMERS_READ,
            Permission.CUSTOMERS_WRITE,
            Permission.PRODUCTS_READ,
            Permission.PRODUCTS_WRITE,
        }
    )
    for forbidden in (
        Permission.LEDGER_READ,
        Permission.LEDGER_WRITE,
        Permission.LEDGER_CLOSE,
        Permission.LEDGER_CHART,
        Permission.ORGANIZATION_READ,
        Permission.ORGANIZATION_MANAGE,
        Permission.ORGANIZATION_DELETE,
        Permission.MEMBER_READ,
        Permission.MEMBER_MANAGE,
        Permission.BILLING_MANAGE,
        Permission.INTEGRATION_MANAGE,
        Permission.AGENT_KEY_CREATE,
    ):
        assert not has_permission(OrganizationRole.FAKTURA, forbidden)

    assert OrganizationRole.REGNSKAPSFORER in PRIVILEGED_2FA_ROLES
    assert OrganizationRole.FAKTURA not in PRIVILEGED_2FA_ROLES
    assert has_permission(OrganizationRole.REGNSKAPSFORER, Permission.LEDGER_CLOSE)
    assert has_permission(OrganizationRole.REGNSKAPSFORER, Permission.LEDGER_CHART)
    assert has_permission(OrganizationRole.REGNSKAPSFORER, Permission.AGENT_KEY_CREATE)
    assert not has_permission(OrganizationRole.REGNSKAPSFORER, Permission.ORGANIZATION_MANAGE)
    assert not has_permission(OrganizationRole.REGNSKAPSFORER, Permission.MEMBER_MANAGE)
    assert not has_permission(OrganizationRole.REGNSKAPSFORER, Permission.ORGANIZATION_DELETE)
    assert not has_permission(OrganizationRole.REGNSKAPSFORER, Permission.BILLING_MANAGE)
    assert not has_permission(OrganizationRole.REGNSKAPSFORER, Permission.INTEGRATION_MANAGE)

    from datetime import UTC, datetime

    exp = datetime(2026, 9, 9, 12, 0, tzinfo=UTC)
    mail_nb = invitation_mail(
        to="salg@example.no",
        company="Nordlys Drift AS",
        role=OrganizationRole.FAKTURA,
        invite_url="https://app.example/invitasjon/#token=abc",
        expires_at=exp,
        language="nb",
    )
    assert "uten innsyn i regnskapet" in mail_nb.text
    assert mail_nb.html is not None
    assert "Åpne faktura for Nordlys Drift AS" in mail_nb.html

    mail_en = invitation_mail(
        to="sales@example.no",
        company="Nordlys Drift AS",
        role=OrganizationRole.FAKTURA,
        invite_url="https://app.example/invitasjon/#token=abc",
        expires_at=exp,
        language="en",
    )
    assert mail_en.html is not None
    assert "Open invoices for Nordlys Drift AS" in mail_en.html


def test_faktura_workflow_products_customers_and_zero_books_boundaries(client: TestClient) -> None:
    company = _setup_owner_company(client, email="eier-faktura@nordlys.no")
    cid = int(company["id"])

    cust_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Fjord Bygg AS",
            "orgnr": "915933149",
            "address_line": "Brygga 4",
            "postal_code": "5003",
            "city": "Bergen",
        },
    )
    assert cust_res.status_code == 201, cust_res.text
    customer_id = int(cust_res.json()["id"])

    sup_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Hemmelig Leverandør AS", "orgnr": "915933149"},
    )
    assert sup_res.status_code == 201, sup_res.text
    supplier_id = int(sup_res.json()["id"])

    prod_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={
            "name": "Konsulenttime",
            "unit": "timer",
            "unit_price": "1200.00",
            "cost_price": "550.00",
            "tax_code": "3",
        },
    )
    assert prod_res.status_code == 201, prod_res.text
    product_id = int(prod_res.json()["id"])

    seller_client, _ = _invite_and_accept_role(
        client,
        cid,
        role="faktura",
        email="fakturamedarbeider@nordlys.no",
        full_name="Marte Faktura",
    )

    # Company metadata: exposes seller bank account (without PSD2/ledger metadata) & VAT status
    co_res = seller_client.get(f"/api/v1/companies/{cid}")
    assert co_res.status_code == 200, co_res.text
    co_body = co_res.json()
    assert co_body["role"] == "faktura"
    assert co_body["vat_registered"] is True
    assert len(co_body["bank_accounts"]) == 1
    assert co_body["bank_accounts"][0]["account"] == "15062033158"
    assert co_body["bank_accounts"][0]["bank_name"] is None
    assert co_body["bank_accounts"][0]["ledger_account_number"] is None
    assert co_body["unbooked_incoming_count"] == 0
    assert co_body["first_financial_year"] is None
    assert co_body["data_sharing"] == "none"
    assert co_body["setup_pending_steps"] == []

    # Parties: customers visible, suppliers hidden & refused
    parties_res = seller_client.get(f"/api/v1/companies/{cid}/parties")
    assert parties_res.status_code == 200
    assert {p["id"] for p in parties_res.json()} == {customer_id}
    assert seller_client.get(f"/api/v1/companies/{cid}/parties/{supplier_id}").status_code == 403

    # Products: full CRUD works, cost_price always redacted and never overwritten
    prod_list = seller_client.get(f"/api/v1/companies/{cid}/produkter")
    assert prod_list.status_code == 200
    assert prod_list.json()[0]["cost_price"] is None

    prod_patch = write(
        seller_client,
        "PATCH",
        f"/api/v1/companies/{cid}/produkter/{product_id}",
        json={"unit_price": "1350.00", "cost_price": "1.00"},
    )
    assert prod_patch.status_code == 200, prod_patch.text
    assert prod_patch.json()["unit_price"] == "1350.00"
    assert prod_patch.json()["cost_price"] is None

    owner_prod = client.get(f"/api/v1/companies/{cid}/produkter/{product_id}")
    assert owner_prod.status_code == 200
    assert owner_prod.json()["cost_price"] == "550.00"

    prod_create = write(
        seller_client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={
            "name": "Fastpris pakke",
            "unit": "stk",
            "unit_price": "4900.00",
            "cost_price": "999.00",
            "tax_code": "3",
        },
    )
    assert prod_create.status_code == 201, prod_create.text
    assert prod_create.json()["cost_price"] is None
    new_prod_id = int(prod_create.json()["id"])
    assert (
        write(
            seller_client, "DELETE", f"/api/v1/companies/{cid}/produkter/{new_prod_id}"
        ).status_code
        == 204
    )

    # Quote -> 1-click convert to draft invoice -> check -> issue -> PDF/EHF/pakkseddel/share link
    q_res = write(
        seller_client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "kind": "tilbud",
            "party_id": customer_id,
            "issue_date": f"{THIS_YEAR}-04-10",
            "valid_until": f"{THIS_YEAR}-04-24",
            "delivery_date": f"{THIS_YEAR}-04-10",
            "lines": [
                {
                    "description": "Konsulentarbeid",
                    "quantity": "4",
                    "unit": "timer",
                    "unit_price": "1350.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert q_res.status_code == 201, q_res.text
    quote_id = int(q_res.json()["id"])

    conv_res = write(
        seller_client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{quote_id}/til-faktura",
        json={"due_date": f"{THIS_YEAR}-04-24"},
    )
    assert conv_res.status_code == 201, conv_res.text
    invoice_id = int(conv_res.json()["invoice_id"])

    # Set delivery_place before issuing (§ 5-1)
    patch_inv = write(
        seller_client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{invoice_id}",
        json={"delivery_date": f"{THIS_YEAR}-04-10", "delivery_place": "Bergen"},
    )
    assert patch_inv.status_code == 200, patch_inv.text

    assert (
        seller_client.get(f"/api/v1/companies/{cid}/faktura/{invoice_id}/kontroll").status_code
        == 200
    )
    assert seller_client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").status_code == 200
    assert seller_client.get(f"/api/v1/companies/{cid}/faktura/nummerserie").status_code == 200

    issue_res = write(seller_client, "POST", f"/api/v1/companies/{cid}/faktura/{invoice_id}/utsted")
    assert issue_res.status_code == 201, issue_res.text

    assert seller_client.get(f"/api/v1/companies/{cid}/faktura/{invoice_id}/pdf").status_code == 200
    assert seller_client.get(f"/api/v1/companies/{cid}/faktura/{invoice_id}/ehf").status_code == 200
    assert (
        seller_client.get(
            f"/api/v1/companies/{cid}/utsendelse/faktura/{invoice_id}/pakkseddel.pdf"
        ).status_code
        == 200
    )
    assert (
        seller_client.get(f"/api/v1/companies/{cid}/faktura/{invoice_id}/purringer").status_code
        == 200
    )
    # EHF delivery status refresh (POST .../forsendelse/oppdater) must pass the FAKTURA wall
    # (404 peppol_transmission_not_found on an unsent invoice, never 403 permission_denied).
    ehf_refresh = write(
        seller_client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice_id}/forsendelse/oppdater",
    )
    assert ehf_refresh.status_code != 403, ehf_refresh.text

    # Share links & email logs: invoice + quote allowed, payslip/deadline email logs 403
    sl_res = write(
        seller_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": invoice_id},
    )
    assert sl_res.status_code == 201, sl_res.text
    link_id = int(sl_res.json()["id"])
    assert seller_client.get(f"/api/v1/companies/{cid}/utsendelse/delingslenker").status_code == 200
    assert (
        write(
            seller_client, "DELETE", f"/api/v1/companies/{cid}/utsendelse/delingslenker/{link_id}"
        ).status_code
        == 204
    )
    assert seller_client.get(f"/api/v1/companies/{cid}/utsendelse/epost/logg").status_code == 200
    assert (
        seller_client.get(
            f"/api/v1/companies/{cid}/utsendelse/epost/logg?document_kind=lonnsslipp"
        ).status_code
        == 403
    )
    assert (
        seller_client.get(
            f"/api/v1/companies/{cid}/utsendelse/epost/logg?document_kind=frist"
        ).status_code
        == 403
    )

    # Credit note works
    cn_res = write(
        seller_client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice_id}/kreditnota",
        json={"issue_date": f"{THIS_YEAR}-04-12", "reason": "Feil pris"},
    )
    assert cn_res.status_code == 201, cn_res.text

    # Payment booking, bad-debt write-off, invoice/Peppol settings, incoming EHF: 403
    for method, path, payload in (
        (
            "POST",
            f"/api/v1/companies/{cid}/faktura/{invoice_id}/innbetalinger",
            {"paid_on": f"{THIS_YEAR}-04-15", "amount": "100.00"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/faktura/{invoice_id}/refusjon",
            {"paid_on": f"{THIS_YEAR}-04-15", "amount": "100.00"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/faktura/{invoice_id}/tapsfor",
            {"written_off_on": f"{THIS_YEAR}-04-20"},
        ),
        (
            "PUT",
            f"/api/v1/companies/{cid}/faktura/nummerserie",
            {"number_format": "sequential", "next_number": 5000},
        ),
        ("PUT", f"/api/v1/companies/{cid}/utsendelse/purreplan", {"enabled": True}),
        (
            "PUT",
            f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
            {"recurring_default_channel": "epost"},
        ),
        ("POST", f"/api/v1/companies/{cid}/peppol", {}),
        ("POST", f"/api/v1/companies/{cid}/peppol/synkroniser", {}),
        ("GET", f"/api/v1/companies/{cid}/peppol/innkommende", None),
        ("POST", f"/api/v1/companies/{cid}/agent-keys", {"name": "bot", "scopes": ["read"]}),
    ):
        resp = (
            seller_client.get(path)
            if method == "GET"
            else write(seller_client, method, path, json=payload)
        )
        assert resp.status_code == 403, (
            f"Expected 403 for faktura on {method} {path}, got {resp.status_code}"
        )

    # Zero-books role must never appear in /klienter or /klienter/api-nokler
    klienter_res = seller_client.get("/api/v1/klienter")
    assert klienter_res.status_code == 200, klienter_res.text
    assert klienter_res.json()["clients"] == []
    klienter_keys_res = seller_client.get("/api/v1/klienter/api-nokler")
    assert klienter_keys_res.status_code == 200, klienter_keys_res.text
    assert klienter_keys_res.json()["clients"] == []
    assert (
        write(
            seller_client,
            "POST",
            "/api/v1/klienter/api-nokler/opprett",
            json={"company_ids": [cid], "name": "bot", "scopes": ["read"]},
        ).status_code
        == 403
    )
    assert (
        write(
            seller_client,
            "POST",
            "/api/v1/klienter/api-nokler/stopp",
            json={"keys": [{"company_id": cid, "key_id": 1}]},
        ).status_code
        == 403
    )


# Independent allowlist of company-scoped routes reachable by ``OrganizationRole.FAKTURA``.
# Maintained independently of ``deps_key_admission._is_allowed_faktura_path`` so any
# accidental widening of the production allowlist fails the exhaustive 403 sweep.
_ALLOWED_FAKTURA_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/v1/companies/{company_id}"),
        ("GET", "/api/v1/companies/{company_id}/faktura"),
        ("POST", "/api/v1/companies/{company_id}/faktura"),
        ("GET", "/api/v1/companies/{company_id}/faktura/epost-utseende/eksempel"),
        ("GET", "/api/v1/companies/{company_id}/faktura/logo"),
        ("GET", "/api/v1/companies/{company_id}/faktura/neste-nummer"),
        ("GET", "/api/v1/companies/{company_id}/faktura/nummerserie"),
        ("GET", "/api/v1/companies/{company_id}/faktura/utseende/eksempel"),
        ("GET", "/api/v1/companies/{company_id}/faktura/valutakurs"),
        ("DELETE", "/api/v1/companies/{company_id}/faktura/{document_id}"),
        ("GET", "/api/v1/companies/{company_id}/faktura/{document_id}"),
        ("PATCH", "/api/v1/companies/{company_id}/faktura/{document_id}"),
        ("GET", "/api/v1/companies/{company_id}/faktura/{document_id}/ehf"),
        ("POST", "/api/v1/companies/{company_id}/faktura/{document_id}/endre-dato"),
        ("POST", "/api/v1/companies/{company_id}/faktura/{document_id}/endre-dato/forhandsvis"),
        ("PATCH", "/api/v1/companies/{company_id}/faktura/{document_id}/forfallsdato"),
        ("GET", "/api/v1/companies/{company_id}/faktura/{document_id}/forsendelse"),
        ("POST", "/api/v1/companies/{company_id}/faktura/{document_id}/forsendelse/oppdater"),
        ("GET", "/api/v1/companies/{company_id}/faktura/{document_id}/kontroll"),
        ("POST", "/api/v1/companies/{company_id}/faktura/{document_id}/kopier"),
        ("POST", "/api/v1/companies/{company_id}/faktura/{document_id}/kreditnota"),
        ("GET", "/api/v1/companies/{company_id}/faktura/{document_id}/pdf"),
        ("GET", "/api/v1/companies/{company_id}/faktura/{document_id}/pdf-med-vedlegg"),
        ("GET", "/api/v1/companies/{company_id}/faktura/{document_id}/purringer"),
        ("POST", "/api/v1/companies/{company_id}/faktura/{document_id}/purringer"),
        ("POST", "/api/v1/companies/{company_id}/faktura/{document_id}/purringer/forhandsvis"),
        ("GET", "/api/v1/companies/{company_id}/faktura/{document_id}/purringer/{reminder_id}/pdf"),
        ("POST", "/api/v1/companies/{company_id}/faktura/{document_id}/send"),
        ("POST", "/api/v1/companies/{company_id}/faktura/{document_id}/utsted"),
        ("GET", "/api/v1/companies/{company_id}/faste-fakturaer"),
        ("POST", "/api/v1/companies/{company_id}/faste-fakturaer"),
        ("POST", "/api/v1/companies/{company_id}/faste-fakturaer/forhandsvis"),
        ("POST", "/api/v1/companies/{company_id}/faste-fakturaer/forhandsvis-pdf"),
        ("POST", "/api/v1/companies/{company_id}/faste-fakturaer/generer-forfalte"),
        ("GET", "/api/v1/companies/{company_id}/faste-fakturaer/oppsett"),
        ("DELETE", "/api/v1/companies/{company_id}/faste-fakturaer/{recurring_id}"),
        ("PATCH", "/api/v1/companies/{company_id}/faste-fakturaer/{recurring_id}"),
        ("PUT", "/api/v1/companies/{company_id}/faste-fakturaer/{recurring_id}/automatisering"),
        ("GET", "/api/v1/companies/{company_id}/faste-fakturaer/{recurring_id}/forhandsvis"),
        ("GET", "/api/v1/companies/{company_id}/faste-fakturaer/{recurring_id}/forhandsvis-pdf"),
        ("POST", "/api/v1/companies/{company_id}/faste-fakturaer/{recurring_id}/generer"),
        ("GET", "/api/v1/companies/{company_id}/faste-fakturaer/{recurring_id}/historikk"),
        ("POST", "/api/v1/companies/{company_id}/faste-fakturaer/{recurring_id}/kjor"),
        ("GET", "/api/v1/companies/{company_id}/parties"),
        ("POST", "/api/v1/companies/{company_id}/parties"),
        ("GET", "/api/v1/companies/{company_id}/parties/{party_pk}"),
        ("PATCH", "/api/v1/companies/{company_id}/parties/{party_pk}"),
        ("GET", "/api/v1/companies/{company_id}/peppol"),
        ("GET", "/api/v1/companies/{company_id}/peppol/mottaker"),
        ("POST", "/api/v1/companies/{company_id}/peppol/sendinger/{transmission_id}/avklar"),
        ("GET", "/api/v1/companies/{company_id}/produkter"),
        ("POST", "/api/v1/companies/{company_id}/produkter"),
        ("DELETE", "/api/v1/companies/{company_id}/produkter/{product_id}"),
        ("GET", "/api/v1/companies/{company_id}/produkter/{product_id}"),
        ("PATCH", "/api/v1/companies/{company_id}/produkter/{product_id}"),
        ("GET", "/api/v1/companies/{company_id}/sikkerhet/2fa-policy"),
        ("GET", "/api/v1/companies/{company_id}/tilbud"),
        ("POST", "/api/v1/companies/{company_id}/tilbud"),
        ("DELETE", "/api/v1/companies/{company_id}/tilbud/{quote_id}"),
        ("GET", "/api/v1/companies/{company_id}/tilbud/{quote_id}"),
        ("PATCH", "/api/v1/companies/{company_id}/tilbud/{quote_id}"),
        ("GET", "/api/v1/companies/{company_id}/tilbud/{quote_id}/pdf"),
        ("POST", "/api/v1/companies/{company_id}/tilbud/{quote_id}/status"),
        ("POST", "/api/v1/companies/{company_id}/tilbud/{quote_id}/til-faktura"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/delingslenker"),
        ("POST", "/api/v1/companies/{company_id}/utsendelse/delingslenker"),
        ("DELETE", "/api/v1/companies/{company_id}/utsendelse/delingslenker/{link_id}"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/epost/logg"),
        ("POST", "/api/v1/companies/{company_id}/utsendelse/epost/send"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/epost/status"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/faktura/{document_id}/pakkseddel.pdf"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg"),
        ("POST", "/api/v1/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg"),
        (
            "DELETE",
            "/api/v1/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg/{attachment_id}",
        ),
        (
            "GET",
            "/api/v1/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg/{attachment_id}",
        ),
        ("POST", "/api/v1/companies/{company_id}/utsendelse/inkasso/eksport"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/kundegrupper"),
        ("POST", "/api/v1/companies/{company_id}/utsendelse/kundegrupper"),
        ("DELETE", "/api/v1/companies/{company_id}/utsendelse/kundegrupper/{group_id}"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/kundegrupper/{group_id}"),
        ("PATCH", "/api/v1/companies/{company_id}/utsendelse/kundegrupper/{group_id}"),
        ("POST", "/api/v1/companies/{company_id}/utsendelse/kundegrupper/{group_id}/massefakturer"),
        ("POST", "/api/v1/companies/{company_id}/utsendelse/kundegrupper/{group_id}/medlemmer"),
        (
            "DELETE",
            "/api/v1/companies/{company_id}/utsendelse/kundegrupper/{group_id}/medlemmer/{party_id}",
        ),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/purreplan"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/purreplan/forfalte"),
        ("POST", "/api/v1/companies/{company_id}/utsendelse/purreplan/kjor"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/tilbud/{quote_id}/pakkseddel.pdf"),
    }
)


_NON_STANDARD_COMPANY_ID_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/v1/companies/slettede/{company_id}/gjenapne"),
        ("DELETE", "/api/v1/sandbox/{company_id}"),
        ("POST", "/api/v1/sandbox/{company_id}/nullstill"),
    }
)


def test_faktura_exhaustive_openapi_zero_books_wall(client: TestClient) -> None:
    """Every company route outside ``_ALLOWED_FAKTURA_ROUTES`` must return 403 for ``faktura``."""
    company = _setup_owner_company(client, email="eier-faktura-wall@nordlys.no")
    cid = int(company["id"])
    seller_client, _ = _invite_and_accept_role(
        client,
        cid,
        role="faktura",
        email="faktura-wall@nordlys.no",
        full_name="Wall Test",
    )

    schema = app_openapi_schema()
    all_company_id_routes = {
        (method.upper(), raw_path)
        for raw_path, operations in schema["paths"].items()
        if "{company_id}" in raw_path
        for method in operations
        if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}
    }
    live_company_routes = {
        pair
        for pair in all_company_id_routes
        if pair[1].startswith("/api/v1/companies/{company_id}")
    }
    other_company_id_routes = all_company_id_routes - live_company_routes
    assert other_company_id_routes == _NON_STANDARD_COMPANY_ID_ROUTES, (
        "Unexpected {company_id} routes outside /api/v1/companies/{company_id}: "
        f"unexpected={sorted(other_company_id_routes - _NON_STANDARD_COMPANY_ID_ROUTES)}, "
        f"missing={sorted(_NON_STANDARD_COMPANY_ID_ROUTES - other_company_id_routes)}"
    )
    stale = sorted(_ALLOWED_FAKTURA_ROUTES - live_company_routes)
    assert not stale, f"_ALLOWED_FAKTURA_ROUTES contains removed routes: {stale}"

    for verb, raw_path in sorted(other_company_id_routes):
        concrete_path = re.sub(r"\{[^}]+\}", "1", raw_path.replace("{company_id}", str(cid)))
        resp = write(seller_client, verb, concrete_path, json={})
        assert resp.status_code in {403, 404}, (
            f"FAKTURA zero-books breach on {verb} {raw_path}: got {resp.status_code} "
            f"{resp.text[:200]}"
        )

    checked = 0
    for verb, raw_path in sorted(live_company_routes):
        if (verb, raw_path) in _ALLOWED_FAKTURA_ROUTES:
            continue
        concrete_path = re.sub(r"\{[^}]+\}", "1", raw_path.replace("{company_id}", str(cid)))
        checked += 1
        if verb == "GET":
            resp = seller_client.get(concrete_path)
        else:
            resp = write(seller_client, verb, concrete_path, json={})
        assert resp.status_code == 403, (
            f"FAKTURA zero-books breach on {verb} {raw_path}: got {resp.status_code} "
            f"{resp.text[:200]}"
        )
    assert checked >= 200


def test_regnskapsforer_full_accounting_without_admin_or_delete(client: TestClient) -> None:
    company = _setup_owner_company(client, email="eier-regnskapsforer@nordlys.no")
    cid = int(company["id"])
    acc_client, _ = _invite_and_accept_role(
        client,
        cid,
        role="regnskapsforer",
        email="ekstern-regnskapsforer@byraa.no",
        full_name="Kari Regnskapsfører",
        expect_email_verification=True,
    )

    # Full bookkeeping, chart (LEDGER_CHART), closing (LEDGER_CLOSE), reports, agent keys
    co_res = acc_client.get(f"/api/v1/companies/{cid}")
    assert co_res.status_code == 200
    perms = set(co_res.json()["permissions"])
    assert {
        "ledger:read",
        "ledger:write",
        "ledger:close",
        "ledger:chart",
        "invoices:read",
        "invoices:write",
        "agent_key:create",
    } <= perms
    assert "organization:manage" not in perms
    assert "member:manage" not in perms
    assert "organization:delete" not in perms
    assert "billing:manage" not in perms
    assert "integration:manage" not in perms

    # Can edit chart of accounts (LEDGER_CHART)
    acc_create = write(
        acc_client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "3099", "description": "Annen salgsinntekt test"},
    )
    assert acc_create.status_code in (200, 201), acc_create.text

    # Can manage periods / close (LEDGER_CLOSE)
    period_res = acc_client.get(f"/api/v1/companies/{cid}/periodelas")
    assert period_res.status_code == 200, period_res.text
    lock_res = write(
        acc_client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 1, "note": "Avstemt av regnskapsfører"},
    )
    assert lock_res.status_code in (200, 201), lock_res.text

    # Can read members & company settings, but strictly 403 on modifying them
    assert acc_client.get(f"/api/v1/companies/{cid}/members").status_code == 200
    for method, path, payload in (
        ("PATCH", f"/api/v1/companies/{cid}", {"name": "Hacked AS"}),
        ("PUT", f"/api/v1/companies/{cid}/agent-access", {"enabled": True}),
        (
            "PUT",
            f"/api/v1/companies/{cid}/sikkerhet/2fa-policy",
            {"require_2fa_all": False, "require_2fa_accountants": False},
        ),
        ("PUT", f"/api/v1/companies/{cid}/datadeling", {"level": "none"}),
        (
            "POST",
            f"/api/v1/companies/{cid}/bankkontoer",
            {"account": "98765432103", "label": "Ny konto"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/webhooks",
            {
                "name": "hook",
                "url": "https://hooks.example.com/myntos",
                "events": ["faktura.utstedt"],
            },
        ),
        ("PUT", f"/api/v1/companies/{cid}/autopost/innstillinger", {"enabled": True}),
        ("PUT", f"/api/v1/companies/{cid}/mottak/epost-innstillinger", {"enabled": False}),
        ("PUT", f"/api/v1/companies/{cid}/peppol/mottak", {"enabled": True}),
        (
            "POST",
            f"/api/v1/companies/{cid}/invitations",
            {"email": "x@nordlys.no", "role": "viewer"},
        ),
        ("POST", f"/api/v1/companies/{cid}/peppol", {}),
        (
            "PUT",
            f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
            {"recurring_default_channel": "epost"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/integrasjonsnokler",
            {"name": "srv", "purpose": "faktura", "allowed_ips": ["1.2.3.4"]},
        ),
        ("GET", f"/api/v1/companies/{cid}/sletting", None),
        ("POST", f"/api/v1/companies/{cid}/sletting", {"company_name": "Nordlys Drift AS"}),
    ):
        resp = (
            acc_client.get(path)
            if method == "GET"
            else write(acc_client, method, path, json=payload)
        )
        assert resp.status_code == 403, (
            f"Expected 403 for regnskapsforer on {method} {path}, got {resp.status_code}"
        )
