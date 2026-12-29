"""Exhaustive security isolation and workflow tests for ``OrganizationRole.TILBUD``.

Proves the hard zero-books boundary for ``OrganizationRole.TILBUD`` (``tilbud``):
1. Exhaustive OpenAPI scan: every company route outside quotes/order
   confirmations (excluding invoice conversion), customer-only parties,
   read-only products, quote-only delivery/pakkseddel, logo, and 2FA policy
   returns 403 ``permission_denied`` (never 2xx).
2. Quotes & order confirmations workflow works end-to-end: create, list, edit,
   status transitions, PDF download, pakkseddel PDF download, quote share link
   create/list/revoke, and quote email status/logg.
3. Converting a quote to an invoice (``POST /tilbud/{id}/til-faktura``) is
   strictly refused with 403.
4. Parties are strictly scoped to ``party_type="kunde"`` (suppliers hidden from
   list and refused with 403 on GET/POST/PATCH), products are read-only with
   ``cost_price`` redacted to ``None``, and invoice share links / email logs are
   strictly refused with 403.
5. ``GET /companies`` exposes Brreg VAT registration flags needed for accurate
   quote VAT defaults while redacting bank accounts, unbooked inbox counts,
   data sharing, BCC, and setup steps.
6. ``tilbud`` cannot mint AI agent keys (``agent_key:create`` absent) and is
   excluded from accounting client overview KPIs.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from myntos.domain.identity.access import Permission, has_permission, permissions_for
from myntos.domain.identity.models import OrganizationRole
from tests.conftest import app_openapi_schema, register, write

COMPANY_ORGNR = "910000004"
THIS_YEAR = date.today().year


def _new_client(base_client: TestClient) -> TestClient:
    return TestClient(base_client.app, base_url=str(base_client.base_url))


def _setup_owner_company(owner_client: TestClient) -> dict[str, Any]:
    session = register(
        owner_client,
        email="eier-tilbud@nordlys.no",
        full_name="Ola Eier",
        organization_name="Nordlys Salg Holding AS",
    )
    org_id = int(session["memberships"][0]["organization_id"])
    res = write(
        owner_client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": COMPANY_ORGNR,
            "name": "Nordlys Prosjekt AS",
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


def _invite_and_accept_tilbud(
    owner_client: TestClient,
    company_id: int,
    *,
    email: str = "selger@nordlys.no",
    full_name: str = "Per Selger",
) -> tuple[TestClient, dict[str, Any]]:
    inv_res = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={
            "email": email,
            "role": "tilbud",
            "full_name": full_name,
        },
    )
    assert inv_res.status_code == 201, inv_res.text
    inv = inv_res.json()
    assert inv["role"] == "tilbud"
    invite_url = inv["invite_url"]
    assert invite_url is not None
    parsed = urlparse(invite_url)
    token = parse_qs(parsed.fragment or parsed.query)["token"][0]

    seller_client = _new_client(owner_client)
    register(
        seller_client,
        email=email,
        full_name=full_name,
        organization_name=f"{full_name} privat",
    )
    acc = write(seller_client, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert acc.status_code == 200, acc.text
    return seller_client, inv


def test_tilbud_role_permissions_matrix() -> None:
    held = permissions_for(OrganizationRole.TILBUD)
    assert held == frozenset(
        {
            Permission.QUOTES_READ,
            Permission.QUOTES_WRITE,
            Permission.CUSTOMERS_READ,
            Permission.CUSTOMERS_WRITE,
            Permission.PRODUCTS_READ,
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
        assert not has_permission(OrganizationRole.TILBUD, forbidden)


def test_tilbud_workflow_and_strict_master_data_boundaries(client: TestClient) -> None:
    company = _setup_owner_company(client)
    cid = int(company["id"])

    # Owner seeds a customer, a supplier, a product with cost_price, and an issued invoice
    cust_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Fjord Bygg AS", "orgnr": "915933149"},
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
            "name": "Rådgivningstime",
            "unit": "timer",
            "unit_price": "1250.00",
            "cost_price": "480.00",
            "tax_code": "3",
        },
    )
    assert prod_res.status_code == 201, prod_res.text
    product_id = int(prod_res.json()["id"])

    inv_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": customer_id,
            "issue_date": f"{THIS_YEAR}-03-01",
            "due_date": f"{THIS_YEAR}-03-15",
            "delivery_date": f"{THIS_YEAR}-03-01",
            "delivery_place": "Oslo",
            "lines": [
                {
                    "description": "Konsulentbistand",
                    "quantity": "2",
                    "unit_code": "HUR",
                    "unit_price": "1250.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert inv_draft.status_code == 201, inv_draft.text
    inv_id = int(inv_draft.json()["id"])
    inv_issue = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{inv_id}/utsted")
    assert inv_issue.status_code in {200, 201}, inv_issue.text

    inv_share = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": inv_id},
    )
    assert inv_share.status_code == 201, inv_share.text
    inv_share_id = int(inv_share.json()["id"])

    seller_client, _inv = _invite_and_accept_tilbud(client, cid)

    # 1. GET /companies redacts financial/bank/inbox fields while keeping VAT flags for quotes
    comps_res = seller_client.get("/api/v1/companies")
    assert comps_res.status_code == 200, comps_res.text
    seller_comp = next(row for row in comps_res.json() if row["id"] == cid)
    assert seller_comp["role"] == "tilbud"
    assert seller_comp["vat_registered"] is True
    assert seller_comp["bank_accounts"] == []
    assert seller_comp["unbooked_incoming_count"] == 0
    assert seller_comp["invoice_bcc_email"] is None
    assert seller_comp["first_financial_year"] is None
    assert "ledger:read" not in seller_comp["permissions"]
    assert "quotes:write" in seller_comp["permissions"]

    # 2. Quotes & order confirmations full lifecycle works
    q_res = write(
        seller_client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "kind": "tilbud",
            "party_id": customer_id,
            "issue_date": f"{THIS_YEAR}-04-01",
            "valid_until": f"{THIS_YEAR}-04-30",
            "lines": [
                {
                    "product_id": product_id,
                    "description": "Rådgivningstime",
                    "quantity": "8",
                    "unit": "timer",
                    "unit_price": "1250.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert q_res.status_code == 201, q_res.text
    quote_id = int(q_res.json()["id"])

    assert seller_client.get(f"/api/v1/companies/{cid}/tilbud").status_code == 200
    assert seller_client.get(f"/api/v1/companies/{cid}/tilbud/{quote_id}").status_code == 200
    assert seller_client.get(f"/api/v1/companies/{cid}/tilbud/{quote_id}/pdf").status_code == 200
    assert (
        seller_client.get(
            f"/api/v1/companies/{cid}/utsendelse/tilbud/{quote_id}/pakkseddel.pdf"
        ).status_code
        == 200
    )

    # Update & promote to order confirmation works
    upd = write(
        seller_client,
        "PATCH",
        f"/api/v1/companies/{cid}/tilbud/{quote_id}",
        json={"intro_text": "Takk for hyggelig prat."},
    )
    assert upd.status_code == 200, upd.text
    promote = write(
        seller_client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{quote_id}/status",
        json={"status": "ordrebekreftelse"},
    )
    assert promote.status_code == 200, promote.text
    assert promote.json()["kind"] == "ordrebekreftelse"

    # Quote share link create/list/revoke works; invoice share link create/list/revoke returns 403
    q_link_res = write(
        seller_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": quote_id},
    )
    assert q_link_res.status_code == 201, q_link_res.text
    q_link_id = int(q_link_res.json()["id"])

    links_res = seller_client.get(f"/api/v1/companies/{cid}/utsendelse/delingslenker")
    assert links_res.status_code == 200
    assert all(row["document_kind"] == "tilbud" for row in links_res.json())
    assert not any(row["id"] == inv_share_id for row in links_res.json())

    assert (
        seller_client.get(
            f"/api/v1/companies/{cid}/utsendelse/delingslenker?document_kind=faktura"
        ).status_code
        == 403
    )
    assert (
        write(
            seller_client,
            "POST",
            f"/api/v1/companies/{cid}/utsendelse/delingslenker",
            json={"document_kind": "faktura", "sales_document_id": inv_id},
        ).status_code
        == 403
    )
    assert (
        write(
            seller_client,
            "DELETE",
            f"/api/v1/companies/{cid}/utsendelse/delingslenker/{inv_share_id}",
        ).status_code
        == 403
    )
    assert (
        write(
            seller_client,
            "DELETE",
            f"/api/v1/companies/{cid}/utsendelse/delingslenker/{q_link_id}",
        ).status_code
        == 204
    )

    # Quote email status & logg work; invoice email send/logg return 403
    assert seller_client.get(f"/api/v1/companies/{cid}/utsendelse/epost/status").status_code == 200
    assert seller_client.get(f"/api/v1/companies/{cid}/utsendelse/epost/logg").status_code == 200
    assert (
        seller_client.get(
            f"/api/v1/companies/{cid}/utsendelse/epost/logg?document_kind=faktura"
        ).status_code
        == 403
    )
    assert (
        write(
            seller_client,
            "POST",
            f"/api/v1/companies/{cid}/utsendelse/epost/send",
            json={
                "document_kind": "faktura",
                "document_ref_id": inv_id,
                "recipient_email": "kunde@example.no",
            },
        ).status_code
        == 403
    )

    # 3. Converting quote to invoice is strictly refused (403)
    conv_res = write(
        seller_client, "POST", f"/api/v1/companies/{cid}/tilbud/{quote_id}/til-faktura"
    )
    assert conv_res.status_code == 403, conv_res.text

    # 4. Customers-only party isolation
    parties_list = seller_client.get(f"/api/v1/companies/{cid}/parties")
    assert parties_list.status_code == 200
    party_names = {p["name"] for p in parties_list.json()}
    assert "Fjord Bygg AS" in party_names
    assert "Hemmelig Leverandør AS" not in party_names

    assert (
        seller_client.get(f"/api/v1/companies/{cid}/parties?party_type=leverandor").status_code
        == 403
    )
    assert seller_client.get(f"/api/v1/companies/{cid}/parties/{supplier_id}").status_code == 403
    assert seller_client.get(f"/api/v1/companies/{cid}/parties/{customer_id}").status_code == 200
    assert (
        write(
            seller_client,
            "POST",
            f"/api/v1/companies/{cid}/parties",
            json={"party_type": "leverandor", "name": "Forbudt Leverandør AS"},
        ).status_code
        == 403
    )
    assert (
        write(
            seller_client,
            "PATCH",
            f"/api/v1/companies/{cid}/parties/{supplier_id}",
            json={"name": "Hacket"},
        ).status_code
        == 403
    )
    new_cust = write(
        seller_client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Ny Salgskunde AS"},
    )
    assert new_cust.status_code == 201, new_cust.text

    # 5. Products read-only with cost_price redacted
    prods = seller_client.get(f"/api/v1/companies/{cid}/produkter")
    assert prods.status_code == 200
    assert len(prods.json()) == 1
    assert prods.json()[0]["cost_price"] is None
    one_prod = seller_client.get(f"/api/v1/companies/{cid}/produkter/{product_id}")
    assert one_prod.status_code == 200
    assert one_prod.json()["cost_price"] is None
    assert (
        write(
            seller_client,
            "POST",
            f"/api/v1/companies/{cid}/produkter",
            json={"name": "Forbudt produkt", "unit_price": "100.00", "tax_code": "3"},
        ).status_code
        == 403
    )
    assert (
        write(
            seller_client,
            "PATCH",
            f"/api/v1/companies/{cid}/produkter/{product_id}",
            json={"unit_price": "1.00"},
        ).status_code
        == 403
    )
    assert (
        write(
            seller_client, "DELETE", f"/api/v1/companies/{cid}/produkter/{product_id}"
        ).status_code
        == 403
    )

    # 6. Excluded from /klienter & /klienter/api-nokler and cannot mint/stop agent keys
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
    assert (
        write(
            seller_client,
            "POST",
            f"/api/v1/companies/{cid}/agent-keys",
            json={"name": "bot", "scopes": ["read"]},
        ).status_code
        == 403
    )


_ALLOWED_TILBUD_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/v1/companies/{company_id}"),
        ("GET", "/api/v1/companies/{company_id}/sikkerhet/2fa-policy"),
        ("GET", "/api/v1/companies/{company_id}/faktura/logo"),
        ("GET", "/api/v1/companies/{company_id}/tilbud"),
        ("POST", "/api/v1/companies/{company_id}/tilbud"),
        ("GET", "/api/v1/companies/{company_id}/tilbud/{quote_id}"),
        ("PATCH", "/api/v1/companies/{company_id}/tilbud/{quote_id}"),
        ("DELETE", "/api/v1/companies/{company_id}/tilbud/{quote_id}"),
        ("POST", "/api/v1/companies/{company_id}/tilbud/{quote_id}/status"),
        ("GET", "/api/v1/companies/{company_id}/tilbud/{quote_id}/pdf"),
        ("GET", "/api/v1/companies/{company_id}/parties"),
        ("POST", "/api/v1/companies/{company_id}/parties"),
        ("GET", "/api/v1/companies/{company_id}/parties/{party_pk}"),
        ("PATCH", "/api/v1/companies/{company_id}/parties/{party_pk}"),
        ("GET", "/api/v1/companies/{company_id}/produkter"),
        ("GET", "/api/v1/companies/{company_id}/produkter/{product_id}"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/delingslenker"),
        ("POST", "/api/v1/companies/{company_id}/utsendelse/delingslenker"),
        ("DELETE", "/api/v1/companies/{company_id}/utsendelse/delingslenker/{link_id}"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/epost/status"),
        ("POST", "/api/v1/companies/{company_id}/utsendelse/epost/send"),
        ("GET", "/api/v1/companies/{company_id}/utsendelse/epost/logg"),
        (
            "GET",
            "/api/v1/companies/{company_id}/utsendelse/tilbud/{quote_id}/pakkseddel.pdf",
        ),
    }
)


_NON_STANDARD_COMPANY_ID_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/v1/companies/slettede/{company_id}/gjenapne"),
        ("DELETE", "/api/v1/sandbox/{company_id}"),
        ("POST", "/api/v1/sandbox/{company_id}/nullstill"),
    }
)


def test_tilbud_role_exhaustive_openapi_zero_books_wall(client: TestClient) -> None:
    """Every non-tilbud company route in the live OpenAPI schema MUST return 403."""
    company = _setup_owner_company(client)
    cid = int(company["id"])
    seller_client, _ = _invite_and_accept_tilbud(client, cid, email="wall-tilbud@nordlys.no")

    schema = app_openapi_schema()
    all_company_id_routes = {
        (method_lower.upper(), path_tpl)
        for path_tpl, operations in schema["paths"].items()
        if "{company_id}" in path_tpl
        for method_lower in operations
        if method_lower.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}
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
    stale = sorted(_ALLOWED_TILBUD_ROUTES - live_company_routes)
    assert not stale, f"_ALLOWED_TILBUD_ROUTES contains removed routes: {stale}"

    for method, path_tpl in sorted(other_company_id_routes):
        concrete = re.sub(r"\{[^}]+\}", "1", path_tpl.replace("{company_id}", str(cid)))
        resp = write(seller_client, method, concrete, json={})
        assert resp.status_code in {403, 404}, (
            f"Expected 403/404 for tilbud role on {method} {path_tpl}, "
            f"got {resp.status_code}: {resp.text[:200]}"
        )

    checked = 0
    for method, path_tpl in sorted(live_company_routes):
        if (method, path_tpl) in _ALLOWED_TILBUD_ROUTES:
            continue
        concrete = re.sub(r"\{[^}]+\}", "1", path_tpl.replace("{company_id}", str(cid)))
        checked += 1
        if method == "GET":
            resp = seller_client.get(concrete)
        else:
            resp = write(seller_client, method, concrete, json={})
        assert resp.status_code == 403, (
            f"Expected 403 for tilbud role on {method} {path_tpl}, "
            f"got {resp.status_code}: {resp.text[:200]}"
        )

    assert checked >= 150, f"Expected broad OpenAPI company route scan, only checked {checked}"
