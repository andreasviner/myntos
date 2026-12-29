"""Pass 1 security & correctness regression tests for ``be-aksjonaer``.

Covers:
1. Stale SQLAlchemy identity-map on ``ShareOpeningHolding`` across shareholder
   create/update responses (``service.set_opening_holding`` + ``register.py``).
2. Memory/CPU DoS via huge negative-exponent decimals (``1e-999999999``,
   ``0e-999999999``) and bool/float coercion in ``_clean_event_details``.
3. RF-1086 XSD bounds for 16-char ``Aksjeutbytte-datadef-29169`` (``Tekst15``),
   per-line par-value deltas in Underskjema Post 27/29 (``BelopDesimal1506``),
   and ``AksjonarLandkode`` 2-letter guard.
4. Blocking non-zero share capital when ``closing.shares == 0`` (non-liquidated).
5. ``send_aksjonaer`` TOCTOU reload/delete safety under lock after Maskinporten
   token fetch, plus redacting raw exception text in ``_record_aborted``.
6. Enforcing ``expected_orgnr`` on live Skatteetaten RF-1086 prefill.
7. Idempotent race recovery on ``POST /aksjonaer/hent-fra-register``.
8. RF-1086 XML/ZIP and Brreg snapshot parser hardening (5000-digit year,
   fractional share count rejection, bounded error snippets, oversized single
   upload cap, extreme Brreg capital values).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from lxml import etree

from myntos.aksjonaer import compute, register_prefill, service, xmlwriter
from myntos.aksjonaer.errors import DuplicateShareClassError, InvalidAksjonaerDataError
from myntos.api.v1 import aksjonaer as aksjonaer_api
from myntos.integrations import brreg
from myntos.integrations.skatteetaten import aksjonaer as ske_aksjonaer
from tests.conftest import write
from tests.test_aksjonaer_api import (
    ORGNR,
    SIBLING_ORGNR,
    TENOR_FNR_1,
    _approve_systembruker,
    _as_company,
    _configure_altinn_and_ske,
    _seed_register,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "aksjonaer"
UNDER_XSD = etree.XMLSchema(
    etree.parse(str(FIXTURES_DIR / "aksjonaerregisteroppgaveUnderskjema.xsd"))
)


def _dummy_company() -> Any:
    return SimpleNamespace(
        id=1,
        orgnr=ORGNR,
        name="Test AS",
        organisation_form="AS",
        address_line="Storgata 1",
        postal_code="0155",
        city="Oslo",
        email="post@test.example",
        phone=None,
    )


def _dummy_holder(hid: int = 1, **overrides: Any) -> Any:
    data: dict[str, Any] = {
        "id": hid,
        "kind": "person",
        "name": "Kari Nordmann",
        "national_id": TENOR_FNR_1,
        "orgnr": None,
        "foreign_id": None,
        "address": None,
        "postal_code": None,
        "city": None,
        "country_code": "NO",
        "email": None,
        "is_own_shares": False,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


# --- 1. Stale opening_holdings identity map on POST/PATCH shareholder -----------


def test_create_and_update_shareholder_returns_fresh_opening_holdings(client: TestClient) -> None:
    company = _as_company(client)
    cid = company["id"]
    sc_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser",
        json={
            "code": "01",
            "name": "Ordinære aksjer",
            "opening_year": 2025,
            "opening_shares": 1000,
            "opening_par_value": "30",
            "opening_share_capital": "30000.00",
            "opening_paid_in_capital": "30000.00",
        },
    )
    assert sc_res.status_code == 201, sc_res.text
    sc_id = int(sc_res.json()["id"])

    # Creating a shareholder with opening_holdings must echo them immediately (not {}).
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer",
        json={
            "kind": "person",
            "name": "Kari Nordmann",
            "national_id": TENOR_FNR_1,
            "opening_holdings": {str(sc_id): 500},
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["opening_holdings"] == {str(sc_id): 500}
    hid = int(created.json()["id"])

    # Clearing opening_holdings to 0 must immediately remove it in the PATCH response.
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer/{hid}",
        json={"opening_holdings": {str(sc_id): 0}},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["opening_holdings"] == {}

    # Setting opening_holdings back from 0 to 1000 must reflect immediately too.
    restored = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer/{hid}",
        json={"opening_holdings": {str(sc_id): 1000}},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["opening_holdings"] == {str(sc_id): 1000}


# --- 2. _clean_event_details OOM DoS & bool/float hardening ---------------------


def test_clean_event_details_bounds_negative_exponents_and_rejects_bool_float() -> None:
    cleaned = service._clean_event_details(
        {
            "counterparty_par_value": "1e-999999999",
            "parent_par_value": "0e-999999999",
            "paid_in_capital_change": "20000.50",
            "counterparty_shares": 100,
        }
    )
    assert cleaned == {
        "counterparty_par_value": "0",
        "parent_par_value": "0",
        "paid_in_capital_change": "20000.5",
        "counterparty_shares": 100,
    }

    with pytest.raises(InvalidAksjonaerDataError):
        service._clean_event_details({"counterparty_shares": True})
    with pytest.raises(InvalidAksjonaerDataError):
        service._clean_event_details({"counterparty_shares": 1.9})
    with pytest.raises(InvalidAksjonaerDataError):
        service._clean_event_details({"counterparty_par_value": True})


# --- 3. RF-1086 XSD bounds (Aksjeutbytte Tekst15, per-line par delta, country) --


def test_dividend_16_char_amount_and_line_par_delta_blocked_by_xsd_bounds() -> None:
    comp = _dummy_company()
    h1 = _dummy_holder(1)

    # 1234567890123.45 has 15 digits but 16 chars with '.'; exceeds Tekst15 maxLength=15.
    amt = Decimal("1234567890123.45")
    div_ev = SimpleNamespace(
        id=1,
        event_type="utbytte",
        subtype="Y",
        event_date=date(2026, 5, 1),
        description=None,
        total_shares=None,
        par_value_after=None,
        total_amount=amt,
        premium_amount=None,
        amount_per_share=Decimal("1234567890.12345"),
        details=None,
        lines=[
            SimpleNamespace(
                id=1,
                shareholder_id=1,
                role="mottaker",
                shares=1000,
                amount=amt,
                paid_in_premium=None,
                withholding_tax=None,
                withholding_tax_rate=None,
                withholding_tax_country=None,
                counterparty_national_id=None,
                counterparty_orgnr=None,
            )
        ],
    )
    sc_div = SimpleNamespace(
        id=1,
        code="01",
        name="Ordinære aksjer",
        isin=None,
        opening_year=2025,
        opening_shares=1000,
        opening_par_value=Decimal("30"),
        opening_share_capital=Decimal("30000.00"),
        opening_paid_in_capital=Decimal("30000.00"),
        opening_paid_in_premium=Decimal("0.00"),
        opening_holdings=[SimpleNamespace(shareholder_id=1, shares=1000)],
        events=[div_ev],
    )
    res_div = compute.compute_year(
        company=comp,
        year=2026,
        share_classes=[sc_div],  # type: ignore[list-item]
        shareholders=[h1],
        contact_email="post@test.example",
    )
    assert res_div.blocked
    assert any(f.code == "verdi_overstiger_xsd_grense" for f in res_div.classes[0].findings)

    # Post 29 per-line delta_par = 1000000000000 / 1 = 13 int digits > BelopDesimal1506 max 11.
    big_amt = Decimal("1000000000000.00")
    par_ev = SimpleNamespace(
        id=2,
        event_type="kapitalforhoyelse_palydende",
        subtype="6",
        event_date=date(2026, 6, 1),
        description=None,
        total_shares=None,
        par_value_after=Decimal("1000000030"),
        total_amount=big_amt,
        premium_amount=None,
        amount_per_share=None,
        details=None,
        lines=[
            SimpleNamespace(
                id=2,
                shareholder_id=1,
                role="mottaker",
                shares=1,
                amount=big_amt,
                paid_in_premium=None,
                withholding_tax=None,
                withholding_tax_rate=None,
                withholding_tax_country=None,
                counterparty_national_id=None,
                counterparty_orgnr=None,
            )
        ],
    )
    sc_par = SimpleNamespace(
        id=1,
        code="01",
        name="Ordinære aksjer",
        isin=None,
        opening_year=2025,
        opening_shares=1000,
        opening_par_value=Decimal("30"),
        opening_share_capital=Decimal("30000.00"),
        opening_paid_in_capital=Decimal("30000.00"),
        opening_paid_in_premium=Decimal("0.00"),
        opening_holdings=[SimpleNamespace(shareholder_id=1, shares=1000)],
        events=[par_ev],
    )
    res_par = compute.compute_year(
        company=comp,
        year=2026,
        share_classes=[sc_par],  # type: ignore[list-item]
        shareholders=[h1],
        contact_email="post@test.example",
    )
    assert res_par.blocked
    assert any(f.code == "verdi_overstiger_xsd_grense" for f in res_par.classes[0].findings)


def test_underskjema_omits_malformed_country_code_to_preserve_xsd() -> None:
    comp = _dummy_company()
    h1 = _dummy_holder(1, country_code="NOR")  # invalid 3-letter legacy value
    sc = SimpleNamespace(
        id=1,
        code="01",
        name="Ordinære aksjer",
        isin=None,
        opening_year=2025,
        opening_shares=100,
        opening_par_value=Decimal("300"),
        opening_share_capital=Decimal("30000.00"),
        opening_paid_in_capital=Decimal("30000.00"),
        opening_paid_in_premium=Decimal("0.00"),
        opening_holdings=[SimpleNamespace(shareholder_id=1, shares=100)],
        events=[],
    )
    cy = compute.compute_year(
        company=comp,
        year=2026,
        share_classes=[sc],  # type: ignore[list-item]
        shareholders=[h1],
        contact_email="post@test.example",
    )
    xml = xmlwriter.build_underskjema(cy.classes[0], cy.classes[0].shareholders[0], comp)
    doc = etree.fromstring(xml.encode("utf-8"))
    UNDER_XSD.assertValid(doc)
    assert doc.findtext(".//AksjonarLandkode-datadef-17740") is None


# --- 4. Non-zero share capital with zero shares must block ----------------------


def test_zero_shares_with_nonzero_share_capital_is_blocked() -> None:
    comp = _dummy_company()
    h1 = _dummy_holder(1)
    ev = SimpleNamespace(
        id=1,
        event_type="kapitalforhoyelse_palydende",
        subtype="6",
        event_date=date(2026, 4, 1),
        description=None,
        total_shares=None,
        par_value_after=None,
        total_amount=Decimal("30000.00"),
        premium_amount=None,
        amount_per_share=None,
        details=None,
        lines=[
            SimpleNamespace(
                id=1,
                shareholder_id=1,
                role="mottaker",
                shares=0,
                amount=Decimal("30000.00"),
                paid_in_premium=None,
                withholding_tax=None,
                withholding_tax_rate=None,
                withholding_tax_country=None,
                counterparty_national_id=None,
                counterparty_orgnr=None,
            )
        ],
    )
    sc = SimpleNamespace(
        id=1,
        code="01",
        name="Ordinære aksjer",
        isin=None,
        opening_year=None,
        opening_shares=0,
        opening_par_value=Decimal("0"),
        opening_share_capital=Decimal("0.00"),
        opening_paid_in_capital=Decimal("0.00"),
        opening_paid_in_premium=Decimal("0.00"),
        opening_holdings=[],
        events=[ev],
    )
    cy = compute.compute_year(
        company=comp,
        year=2026,
        share_classes=[sc],  # type: ignore[list-item]
        shareholders=[h1],
        contact_email="post@test.example",
    )
    assert cy.blocked
    assert any(f.code == "aksjekapital_stemmer_ikke" for f in cy.classes[0].findings)


# --- 5. send_aksjonaer TOCTOU reload & _record_aborted secret redaction ---------


def test_send_aksjonaer_rechecks_register_after_token_fetch_and_redacts_abort_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_altinn_and_ske(monkeypatch)
    monkeypatch.setattr(aksjonaer_api, "_today", lambda: date(2027, 1, 15))
    company = _as_company(client)
    cid = company["id"]
    sc_id, h1_id, _ = _seed_register(client, cid)
    _approve_systembruker(client, cid, monkeypatch)

    # Simulate a concurrent mutation wiping h1's national_id while Maskinporten
    # token fetch is in flight; send_aksjonaer must recompute under the lock and
    # refuse with 409 aksjonaer_not_ready instead of sending invalid/stale XML.
    from sqlalchemy import update

    from myntos.aksjonaer.models import Shareholder
    from myntos.api.v1.saft_innlesing import get_import_sessions

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    class MutatingTokenProvider:
        async def get_access_token(self, scopes: Any, **kwargs: Any) -> str:
            del scopes, kwargs
            async with sessions() as db:
                await db.execute(
                    update(Shareholder).where(Shareholder.id == h1_id).values(national_id=None)
                )
                await db.commit()
            return "stub-mp-token"

    monkeypatch.setattr(aksjonaer_api, "get_token_provider", MutatingTokenProvider)

    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "aksjonaer_not_ready"

    # Restore national_id, then trigger an unexpected RuntimeError carrying raw FNR
    # during submit_underskjema to verify _record_aborted never persists raw str(err).
    async def restore_fnr() -> None:
        async with sessions() as db:
            await db.execute(
                update(Shareholder).where(Shareholder.id == h1_id).values(national_id=TENOR_FNR_1)
            )
            await db.commit()

    assert client.portal is not None
    client.portal.call(restore_fnr)

    class SimpleProvider:
        async def get_access_token(self, scopes: Any, **kwargs: Any) -> str:
            del scopes, kwargs
            return "stub-mp-token"

    monkeypatch.setattr(aksjonaer_api, "get_token_provider", SimpleProvider)

    async def fake_hoved(*args: Any, **kwargs: Any) -> str:
        del args, kwargs
        return "11111111-2222-3333-4444-555555555555"

    async def crashing_under(*args: Any, **kwargs: Any) -> None:
        del args, kwargs
        raise RuntimeError(f"internal leak {TENOR_FNR_1} secret-sql")

    monkeypatch.setattr(ske_aksjonaer, "submit_hovedskjema", fake_hoved)
    monkeypatch.setattr(ske_aksjonaer, "submit_underskjema", crashing_under)

    crashed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True},
    )
    assert crashed.status_code == 500

    overview = client.get(f"/api/v1/companies/{cid}/aksjonaer", params={"aar": 2026}).json()
    assert len(overview["filings"]) == 1
    err_text = overview["filings"][0]["error"]
    assert "RuntimeError" in err_text
    assert TENOR_FNR_1 not in err_text
    assert "secret-sql" not in err_text


def test_send_aksjonaer_returns_404_if_share_class_deleted_during_token_fetch(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_altinn_and_ske(monkeypatch)
    monkeypatch.setattr(aksjonaer_api, "_today", lambda: date(2027, 1, 15))
    company = _as_company(client)
    cid = company["id"]
    sc_id, _, _ = _seed_register(client, cid)
    _approve_systembruker(client, cid, monkeypatch)

    from sqlalchemy import delete

    from myntos.aksjonaer.models import ShareClass
    from myntos.api.v1.saft_innlesing import get_import_sessions

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    class DeletingTokenProvider:
        async def get_access_token(self, scopes: Any, **kwargs: Any) -> str:
            del scopes, kwargs
            async with sessions() as db:
                await db.execute(delete(ShareClass).where(ShareClass.id == sc_id))
                await db.commit()
            return "stub-mp-token"

    monkeypatch.setattr(aksjonaer_api, "get_token_provider", DeletingTokenProvider)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True},
    )
    assert res.status_code == 404, res.text
    assert res.json()["code"] == "share_class_not_found"


# --- 6. Live Skatteetaten prefill enforces expected_orgnr -----------------------


def test_live_prefill_rejects_mismatched_company_orgnr(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_altinn_and_ske(monkeypatch)
    company = _as_company(client)
    cid = company["id"]
    _approve_systembruker(client, cid, monkeypatch)

    wrong_org_hoved = (
        '<Skjema skjemanummer="890" blankettnummer="RF-1086">'
        "<GenerellInformasjon-grp-2587><Selskap-grp-2588>"
        f"<EnhetOrganisasjonsnummer-datadef-18>{SIBLING_ORGNR}</EnhetOrganisasjonsnummer-datadef-18>"
        "<AksjeType-datadef-17659>01</AksjeType-datadef-17659>"
        "<Inntektsar-datadef-692>2026</Inntektsar-datadef-692>"
        "</Selskap-grp-2588></GenerellInformasjon-grp-2587>"
        "<Selskapsopplysninger-grp-2589>"
        "<AksjerMvAntallFjoraret-datadef-29166>100</AksjerMvAntallFjoraret-datadef-29166>"
        "</Selskapsopplysninger-grp-2589></Skjema>"
    )

    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200,
                    json={
                        "totalItems": 1,
                        "totalPages": 1,
                        "currentPage": 0,
                        "oppgaveStatus": "GODKJENT",
                        "dokumenter": [
                            {"aksjeklasse": "01", "namespace": "", "dokument": wrong_org_hoved}
                        ],
                    },
                )
            )
        ),
    )

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/prefill",
        json={"aar": 2026},
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "invalid_aksjonaer_data"


# --- 7. Idempotent recovery on hent-fra-register DuplicateShareClassError race --


def test_hent_fra_register_recovers_idempotently_from_concurrent_class_creation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _as_company(client)
    cid = company["id"]

    async def fake_lookup(target: str) -> brreg.RegisteredUnit:
        return brreg.RegisteredUnit(
            orgnr=target,
            name="Fjord Tech AS",
            organisation_form="AS",
            organisation_form_description="Aksjeselskap",
            address_line="Bryggen 5",
            postal_code="5003",
            city="BERGEN",
            registered_in_vat_register=False,
            registered_in_foretaksregisteret=True,
            bankrupt=False,
            under_liquidation=False,
            established_on="2026-01-15",
            capital=brreg.Capital(amount="30000.00", currency="NOK", shares=3000),
        )

    async def fake_roles(target: str, *, parent_orgnr: str | None = None) -> list[brreg.Role]:
        del target, parent_orgnr
        return []

    monkeypatch.setattr(brreg, "lookup_unit", fake_lookup)
    monkeypatch.setattr(brreg, "fetch_roles", fake_roles)

    real_create = service.create_share_class

    async def racing_create(db: Any, **kwargs: Any) -> Any:
        # Simulate another transaction having inserted class 01 right before our INSERT.
        await real_create(db, **kwargs)
        raise DuplicateShareClassError("aksjeklasse 01 finnes allerede i selskapet")

    monkeypatch.setattr(service, "create_share_class", racing_create)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/hent-fra-register",
        json={"aar": 2026, "opprett_aksjeklasse": True},
    )
    assert res.status_code == 200, res.text
    assert res.json()["share_class_created"] is False
    assert res.json()["share_class"]["code"] == "01"


# --- 8. XML/ZIP & Brreg parser hardening ----------------------------------------


def test_prefill_xml_parser_hardening_year_digits_fractional_shares_and_error_cap() -> None:
    # 5000-digit Inntektsar must not trigger Python int_max_str_digits ValueError (500).
    huge_year_xml = (
        '<Skjema skjemanummer="890" blankettnummer="RF-1086">'
        "<GenerellInformasjon-grp-2587><Selskap-grp-2588>"
        "<AksjeType-datadef-17659>01</AksjeType-datadef-17659>"
        f"<Inntektsar-datadef-692>{'9' * 5000}</Inntektsar-datadef-692>"
        "</Selskap-grp-2588></GenerellInformasjon-grp-2587>"
        "<Selskapsopplysninger-grp-2589>"
        "<AksjerMvAntallFjoraret-datadef-29166>100</AksjerMvAntallFjoraret-datadef-29166>"
        "</Selskapsopplysninger-grp-2589></Skjema>"
    )
    parsed = xmlwriter.parse_prefill_documents([(None, huge_year_xml)], for_year=2026, strict=True)
    assert len(parsed.share_classes) == 1
    assert parsed.share_classes[0].opening_shares == 100

    # Fractional share count must be rejected rather than silently truncated to 10.
    frac_xml = (
        '<Skjema skjemanummer="923" blankettnummer="RF-1086-U">'
        "<SelskapsOgAksjonaropplysninger-grp-3987><NorskUtenlandskAksjonar-grp-3988>"
        "<AksjonarNavn-datadef-1153>Fractional Holder</AksjonarNavn-datadef-1153>"
        "<AksjonarLandkode-datadef-17740>NO</AksjonarLandkode-datadef-17740>"
        "</NorskUtenlandskAksjonar-grp-3988></SelskapsOgAksjonaropplysninger-grp-3987>"
        "<AntallAksjerUtbytteOgTilbakebetalingAvTidligereInnbetaltKapit-grp-3990>"
        "<AntallAksjerPerAksjonar-grp-3989>"
        "<AksjerAntallFjoraret-datadef-29168>10.5</AksjerAntallFjoraret-datadef-29168>"
        "</AntallAksjerPerAksjonar-grp-3989>"
        "</AntallAksjerUtbytteOgTilbakebetalingAvTidligereInnbetaltKapit-grp-3990></Skjema>"
    )
    with pytest.raises(InvalidAksjonaerDataError):
        xmlwriter.parse_prefill_documents([(None, frac_xml)], for_year=2026, strict=True)

    # Whole number formatted as "10.00" is still accepted as 10.
    whole_xml = frac_xml.replace(">10.5<", ">10.00<")
    parsed_ok = xmlwriter.parse_prefill_documents([(None, whole_xml)], for_year=2026, strict=True)
    assert parsed_ok.shareholders[0].opening_shares == 10

    # Huge malformed numeric value yields a bounded error message (< 200 chars).
    giant_bad = f"<Root><Val>{'X' * 50_000}</Val></Root>"
    root = etree.fromstring(giant_bad.encode("utf-8"))
    with pytest.raises(InvalidAksjonaerDataError) as exc_info:
        xmlwriter._find_decimal(root, "Val")
    assert len(str(exc_info.value)) < 200


def test_register_prefill_handles_extreme_capital_without_crashing() -> None:
    res = register_prefill.build_register_prefill(
        unit={"capital": {"amount": "1e50", "currency": "NOK", "shares": 100}},
        roles=[],
        fetched_at=datetime.now(UTC),
        year=2026,
    )
    assert res.share_capital is None
    assert res.par_value is None
    assert res.par_value_exact is False


def test_import_aksjonaer_xml_rejects_oversized_single_zip_with_size_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from myntos.api.v1.aksjonaer import prefill_docs

    company = _as_company(client)
    cid = company["id"]

    async def fake_read_capped(upload: Any, *, max_bytes: int) -> bytes:
        del upload
        return b"PK\x03\x04" + b"0" * (max_bytes - 3)

    monkeypatch.setattr(prefill_docs, "read_upload_capped", fake_read_capped)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/importer-xml",
        files=[("files", ("big.zip", b"PK\x03\x04dummy", "application/zip"))],
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "invalid_aksjonaer_data"
    assert "25 MB" in res.json()["detail"]
