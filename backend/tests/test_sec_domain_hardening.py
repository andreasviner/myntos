"""Regression tests for domain, integration, XML, SSRF, and export security fixes."""

from __future__ import annotations

import asyncio
import io
import ipaddress
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.aarsregnskap.compute.notes import _parse_bool
from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingDocument
from myntos.amelding.models import AmeldingSubmission
from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import Settings
from myntos.domain.arsoppgjor import skattekort as landbruk_skattekort
from myntos.domain.arsoppgjor.errors import InvalidFarmTaxCardError
from myntos.domain.attestering.models import RequiredApproverRole
from myntos.domain.attestering.service import rules as attestering_rules
from myntos.domain.audit import csv_export as audit_csv
from myntos.domain.bank.payment_models import BankPaymentInstruction, BankPaymentKind
from myntos.domain.firmakort import parsers as card_parsers
from myntos.domain.firmakort.errors import InvalidCardStatementError
from myntos.domain.identity.models import OrganizationRole, User
from myntos.domain.koblinger.adapters._shopify_parsing import extract_shopify_next_url
from myntos.domain.koblinger.errors import ConnectorSyncError
from myntos.domain.konsern.avanser_skatt import _dec as konsern_dec
from myntos.domain.konsern.errors import InvalidKonsernDataError
from myntos.domain.ledger import report_csv
from myntos.domain.ledger.models import Company
from myntos.domain.mva import altinn_import
from myntos.domain.mva.errors import MeldingNotBuildableError
from myntos.domain.notifications.models import ApnsEnvironment, PushPlatform
from myntos.domain.notifications.service._common import _NATIVE_TOKEN_RE
from myntos.domain.notifications.transport import PushPayload, _send_apns
from myntos.domain.reise import autopass as autopass_parser
from myntos.domain.reise.errors import InvalidTravelClaimError
from myntos.domain.skatt_ekstra import mva_ekstra
from myntos.domain.webhooks import crypto as webhook_crypto
from myntos.domain.webhooks.errors import InvalidWebhookUrlError
from myntos.domain.webhooks.ssrf import is_blocked_ip, validate_webhook_url
from myntos.integrations import brreg, norgesbank, peppol_smp, ztl_sync_cli
from myntos.integrations._http_safety import (
    safe_orgnr_segment,
    safe_path_segment,
    scrub_fnr_text,
)
from myntos.integrations.ademico import auth as ademico_auth
from myntos.integrations.ademico import documents as ademico_documents
from myntos.integrations.ademico.types import AdemicoUnavailableError
from myntos.integrations.altinn import instances as altinn_instances
from myntos.integrations.altinn import systemregister as altinn_systemregister
from myntos.integrations.altinn import systemuser as altinn_systemuser
from myntos.integrations.nav import sykepenger as nav_sykepenger
from myntos.integrations.skatteetaten import aksjonaer as skatt_aksjonaer
from myntos.integrations.skatteetaten import client as skatt_client
from myntos.integrations.skatteetaten import mva as skatt_mva
from myntos.integrations.ztl import ZtlClient
from myntos.integrations.ztl_service import webhooks as ztl_webhooks
from myntos.saft import archive as saft_archive
from myntos.saft import repatriation as saft_repatriation
from myntos.saft.detect import archives as detect_archives
from myntos.saft.dump_export import common as dump_common
from myntos.saft.dump_export.builder import build_regnskap_dump
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.reader import archives as reader_archives
from myntos.saft.reader import parser as saft_parser
from myntos.saft.xlsx_export import sanitize_cell_text
from myntos.skattemelding.models import SkattemeldingAttachment, SkattemeldingFiling
from tests.conftest import register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_lonn import TENOR_FNR_1

# --- SSRF & Peppol SMP -----------------------------------------------------------


def test_ssrf_blocks_ipv6_site_local_6to4_and_teredo() -> None:
    assert is_blocked_ip(ipaddress.ip_address("fec0::1")) is True
    assert is_blocked_ip(ipaddress.ip_address("2002:7f00:0001::1")) is True
    assert is_blocked_ip(ipaddress.ip_address("2002:a9fe:a9fe::1")) is True
    assert is_blocked_ip(ipaddress.ip_address("100.64.0.1")) is True
    assert is_blocked_ip(ipaddress.ip_address("::ffff:100.64.0.1")) is True
    assert is_blocked_ip(ipaddress.ip_address("1.1.1.1")) is False

    with pytest.raises(InvalidWebhookUrlError):
        validate_webhook_url("https://[fec0::1]/hook")


def test_peppol_smp_blocks_site_local_cgnat_and_naptr_query_smuggling() -> None:
    assert peppol_smp._is_global_ip(ipaddress.ip_address("fec0::1")) is False
    assert peppol_smp._is_global_ip(ipaddress.ip_address("100.64.10.5")) is False
    assert peppol_smp._is_global_ip(ipaddress.ip_address("::ffff:169.254.169.254")) is False
    assert peppol_smp._is_global_ip(ipaddress.ip_address("1.1.1.1")) is True

    # Reject NAPTR URLs carrying query strings, fragments, or control characters.
    assert peppol_smp._extract_smp_url("Meta:SMP", "!.*!https://smp.example.no/?a=1!") is None
    assert peppol_smp._extract_smp_url("Meta:SMP", "!.*!https://smp.example.no/#frag!") is None
    assert peppol_smp._extract_smp_url("Meta:SMP", "!.*!https://smp.example.no/\r\n!") is None
    assert (
        peppol_smp._extract_smp_url("Meta:SMP", "!.*!https://smp.example.no/!")
        == "https://smp.example.no"
    )


# --- Notifications APNs path-injection guard -------------------------------------


@pytest.mark.parametrize(
    "bad_token",
    [
        "../../3/device/victim123456",
        "aaaa/bbbb/cccc/dddd",
        "aaaa..bbbb..cccc..dddd",
        "short",
    ],
)
def test_native_push_token_regex_rejects_traversal(bad_token: str) -> None:
    assert _NATIVE_TOKEN_RE.match(bad_token) is None


@pytest.mark.asyncio
async def test_send_apns_refuses_non_hex_or_traversal_token_before_http() -> None:
    device = SimpleNamespace(
        id=42,
        platform=PushPlatform.IOS.value,
        native_push_token="../../admin/secret/0123456789abcdef",
        apns_environment=ApnsEnvironment.PRODUCTION.value,
    )
    payload = PushPayload(title="T", body="B", category="deadlines", event_type="test")
    settings = Settings(environment="test")

    with patch("myntos.domain.notifications.transport.httpx.AsyncClient") as mock_client:
        outcome = await _send_apns(device, payload, settings)  # type: ignore[arg-type]

    assert outcome.sent is False
    assert outcome.invalid_token is True
    assert outcome.error == "invalid_apns_token"
    mock_client.assert_not_called()


# --- Shopify pagination Link header hardening ------------------------------------


def test_shopify_next_url_rejects_userinfo_and_control_chars() -> None:
    userinfo_link = (
        "<https://user:pass@myshop.myshopify.com/admin/api/2025-01/orders.json"
        '?page_info=1>; rel="next"'
    )
    with pytest.raises(ConnectorSyncError):
        extract_shopify_next_url(
            userinfo_link,
            expected_domain="myshop.myshopify.com",
            expected_path="/admin/api/2025-01/orders.json",
        )
    ctrl_link = (
        '<https://myshop.myshopify.com/admin/api/2025-01/orders.json?page_info=1\r\n>; rel="next"'
    )
    with pytest.raises(ConnectorSyncError):
        extract_shopify_next_url(
            ctrl_link,
            expected_domain="myshop.myshopify.com",
            expected_path="/admin/api/2025-01/orders.json",
        )


# --- Constant-time UTF-8 safe compare_digest -------------------------------------


def test_webhook_verify_signature_handles_non_ascii_without_type_error() -> None:
    assert webhook_crypto.verify_signature("whsec_test", 1700000000, "{}", "sha256=æøå") is False


# --- XML deep-nesting DoS protection & archive content-type sniffing -------------


def _deep_xml(depth: int, *, root_tag: str = "AuditFile", wrapper: str = "") -> bytes:
    open_tags = "".join(f"<n{i}>" for i in range(depth))
    close_tags = "".join(f"</n{i}>" for i in reversed(range(depth)))
    if wrapper:
        body = f"<{wrapper}>{open_tags}x{close_tags}</{wrapper}>"
    else:
        body = f"{open_tags}x{close_tags}"
    return f'<?xml version="1.0" encoding="UTF-8"?><{root_tag}>{body}</{root_tag}>'.encode()


def test_mva_altinn_import_refuses_deeply_nested_xml() -> None:
    deep = _deep_xml(200, root_tag="mvaMeldingDto")
    with pytest.raises(MeldingNotBuildableError, match="sikkerhetsgrunner"):
        altinn_import._parse_xml_safe(deep)


def test_saft_parsers_refuse_deeply_nested_xml() -> None:
    deep_head = _deep_xml(200, root_tag="AuditFile", wrapper="Header")
    with pytest.raises(InvalidSaftFileError, match="dypt nøstet"):
        saft_parser.read_balances_xml(io.BytesIO(deep_head))

    deep_tx = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b"<AuditFile><Header></Header><MasterFiles></MasterFiles>"
        b"<GeneralLedgerEntries><Journal><JournalID>J1</JournalID>"
        b"<Transaction>"
        + b"".join(f"<n{i}>".encode() for i in range(200))
        + b"x"
        + b"".join(f"</n{i}>".encode() for i in reversed(range(200)))
        + b"</Transaction></Journal></GeneralLedgerEntries></AuditFile>"
    )
    with pytest.raises(InvalidSaftFileError, match="dypt nøstet"):
        saft_parser.read_entries_xml(io.BytesIO(deep_tx))

    # Header sniffers return empty/None cleanly instead of RecursionError.
    meta = detect_archives._sniff_saft_header(io.BytesIO(deep_head))
    assert meta.orgnr is None
    assert reader_archives.saft_header_year_span(io.BytesIO(deep_head)) is None


def test_saft_archive_content_type_rejects_html_and_svg_disguised_as_xml() -> None:
    assert saft_archive.content_type_of(b"<html><script>alert(1)</script></html>") == (
        "application/octet-stream"
    )
    assert (
        saft_archive.content_type_of(b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>')
        == "application/octet-stream"
    )
    assert saft_archive.content_type_of(b"<AuditFile><Header/></AuditFile>") == "application/xml"


# --- CSV & XLSX formula injection + row cap hardening ----------------------------


def test_csv_and_xlsx_formula_injection_guards_cover_tabs_and_unicode_whitespace() -> None:
    assert audit_csv._safe_text("\tfoo").startswith("'")
    assert audit_csv._safe_text("\u00a0=1+1").startswith("'")
    assert report_csv._safe_text("\u00a0=CMD|' /C calc'!A0").startswith("'")
    assert dump_common._csv_cell("\u00a0+1+1").startswith("'")
    assert sanitize_cell_text("\n=1+1").startswith("'")
    assert sanitize_cell_text("\u00a0=1+1").startswith("'")

    row = mva_ekstra.OssVoecCountryRow(
        country_code="=CMD|' /C calc'!A0",
        scheme="EXPORT_OTHER",
        vat_rate_percent=Decimal("0.00"),
        net_nok=Decimal("100.00"),
        vat_nok=Decimal("0.00"),
        gross_nok=Decimal("100.00"),
        invoice_count=1,
        credit_note_count=0,
    )
    rendered = mva_ekstra.render_oss_voec_csv(year=2026, quarter=1, rows=(row,))
    assert ";'=CMD|" in rendered


def test_card_and_autopass_csv_parsers_enforce_row_caps() -> None:
    card_lines = ["Dato;Beskrivelse;Beløp"] + [
        "01.03.2026;Kaffe;-50,00" for _ in range(card_parsers.MAX_CARD_CSV_ROWS + 2)
    ]
    with pytest.raises(InvalidCardStatementError, match="rader"):
        card_parsers.parse_card_csv("\n".join(card_lines).encode("utf-8"))

    toll_lines = ["Dato;Bomstasjon;Beløp"] + [
        "01.03.2026;Oslo bomring;35,00" for _ in range(autopass_parser.MAX_AUTOPASS_CSV_ROWS + 2)
    ]
    with pytest.raises(InvalidTravelClaimError, match="rader"):
        autopass_parser.parse_autopass_csv("\n".join(toll_lines).encode("utf-8"))


# --- Outbound HTTP safety, path-segment traversal, fnr scrubbing & trust_env -----


@pytest.mark.parametrize("bad", ["", " ", ".", "..", "a/b", "a\\b", "a?x=1", "a#frag", "abc\r\n"])
def test_safe_path_segment_rejects_traversal_and_delimiters(bad: str) -> None:
    with pytest.raises(ValueError):
        safe_path_segment(bad, label="id")


def test_safe_orgnr_segment_and_fnr_scrubbing() -> None:
    assert safe_orgnr_segment("910000403") == "910000403"
    for bad in ("..", "12345678", "1234567890", "91000040a", "910000403/roller"):
        with pytest.raises(ValueError):
            safe_orgnr_segment(bad)
    scrubbed = scrub_fnr_text("Org 910000403 feilet for person 01015450301 i skjema")
    assert "910000403" in scrubbed
    assert "01015450301" not in scrubbed
    assert "[fnr]" in scrubbed


@pytest.mark.asyncio
async def test_integrations_block_dot_segments_and_scrub_fnr_errors() -> None:
    app = altinn_instances.AppInstanceClient("https://skd.apps.tt02.altinn.no/skd/test")
    ref = altinn_instances.InstanceRef(party_id=50001337, instance_guid="a" * 36)

    with pytest.raises(altinn_instances.AltinnInstanceError):
        await app.download_data(ref, token="tok", element_id="..")
    with pytest.raises(altinn_instances.AltinnInstanceError):
        await app.replace_data(
            ref,
            token="tok",
            element_id=".",
            content=b"x",
            content_type="text/xml",
            filename="a.xml",
        )
    with pytest.raises(altinn_systemuser.SystemUserError):
        await altinn_systemuser.get_request("tok", "..")
    with pytest.raises(AdemicoUnavailableError):
        await ademico_documents.get_invoice_ubl("..")
    with pytest.raises(skatt_client.SkatteetatenError):
        client = skatt_client.SkattemeldingClient(
            token_provider=None,  # type: ignore[arg-type]
            base_url="https://api-test.sits.no",
            app=app,
        )
        await client.validate_async_status(job_id=".")

    def _error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="Validation failed for taxpayer 01015450301 on line 1")

    stub_client = httpx.AsyncClient(transport=httpx.MockTransport(_error_handler))
    with (
        patch.object(altinn_instances, "_client", return_value=stub_client),
        pytest.raises(altinn_instances.AltinnInstanceError) as exc_info,
    ):
        await app.validate_instance(ref, token="tok")
    assert "01015450301" not in str(exc_info.value)
    assert "[fnr]" in str(exc_info.value)


@pytest.mark.asyncio
async def test_integration_http_clients_disable_redirects_and_env_proxies() -> None:
    factories = (
        altinn_instances._client,
        altinn_systemuser._client,
        altinn_systemregister._client,
        skatt_client._client,
        skatt_mva._client,
        skatt_aksjonaer._client,
        ademico_auth._client,
        nav_sykepenger._client,
    )
    for factory in factories:
        async with factory() as http:
            assert http.follow_redirects is False
            assert http._trust_env is False

    # brreg._client is monkeypatched by conftest's autouse no-network fixture;
    # check its factory wiring and the shared make_http_client builder directly.
    from myntos.integrations._http_safety import make_http_client

    brreg_src = Path(brreg.__file__).read_text(encoding="utf-8")
    assert "_client = make_http_client(_HTTP_TIMEOUT)" in brreg_src
    async with make_http_client(brreg._HTTP_TIMEOUT)() as http:
        assert http.follow_redirects is False
        assert http._trust_env is False

    ztl_client = ZtlClient()
    async with ztl_client._api_client("https://api.example.no") as http:
        assert http.follow_redirects is False
        assert http._trust_env is False


@pytest.mark.asyncio
async def test_norgesbank_rejects_non_ascii_currency_code_without_http() -> None:
    with (
        patch("myntos.integrations.norgesbank.httpx.AsyncClient") as mock_client,
        pytest.raises(norgesbank.RateUnavailableError),
    ):
        await norgesbank.rate_for("ÆØÅ", on=date(2026, 1, 15))
    mock_client.assert_not_called()


def test_ztl_sync_write_secret_file_handles_write_error_without_double_close(
    tmp_path: Path,
) -> None:
    target = tmp_path / "secret.env"
    ztl_sync_cli._write_secret_file(target, "my-secret")
    assert target.read_text(encoding="utf-8") == "ZTL_WEBHOOK_SIGNING_SECRET=my-secret\n"


# --- Domain invariants: attestering, booleans, Decimal bounds, landbruk ----------


def test_attestering_accountant_role_cannot_be_satisfied_by_member() -> None:
    assert (
        attestering_rules._role_satisfies(OrganizationRole.MEMBER, RequiredApproverRole.ACCOUNTANT)
        is False
    )
    assert (
        attestering_rules._role_satisfies(
            OrganizationRole.REGNSKAPSFORER, RequiredApproverRole.ACCOUNTANT
        )
        is True
    )
    assert (
        attestering_rules._role_satisfies(OrganizationRole.ADMIN, RequiredApproverRole.ACCOUNTANT)
        is True
    )
    assert (
        attestering_rules._role_satisfies(OrganizationRole.OWNER, RequiredApproverRole.ACCOUNTANT)
        is True
    )


def test_aarsregnskap_parse_bool_and_konsern_extreme_decimal_guard() -> None:
    assert _parse_bool("false") is False
    assert _parse_bool("0") is False
    assert _parse_bool("nei") is False
    assert _parse_bool("true") is True
    assert _parse_bool(True) is True
    assert _parse_bool(None, default=True) is True

    with pytest.raises(InvalidKonsernDataError, match="tillatt område"):
        konsern_dec("1e50", field="beløp")
    assert konsern_dec("123.45", field="beløp") == Decimal("123.45")


@pytest.mark.asyncio
async def test_landbruk_skattekort_validates_inactive_rates() -> None:
    dummy_company = SimpleNamespace(id=1, name="Gård", organisation_form="ENK", landbruk=True)
    with pytest.raises(InvalidFarmTaxCardError):
        await landbruk_skattekort.upsert(
            None,  # type: ignore[arg-type]
            company=dummy_company,  # type: ignore[arg-type]
            year=2026,
            data=landbruk_skattekort.FarmTaxCardInput(
                jordbrukskonto_aktiv=False,
                jordbruk_sats=Decimal("NaN"),
            ),
            updated_by_user_id=None,
        )
    with pytest.raises(InvalidFarmTaxCardError):
        await landbruk_skattekort.upsert(
            None,  # type: ignore[arg-type]
            company=dummy_company,  # type: ignore[arg-type]
            year=2026,
            data=landbruk_skattekort.FarmTaxCardInput(
                toemmerkonto_aktiv=False,
                toemmer_sats=Decimal("150"),
            ),
            updated_by_user_id=None,
        )


# --- End-to-end API & DB security regressions ------------------------------------


def test_register_rejects_control_characters_in_full_name(client: TestClient) -> None:
    res = write(
        client,
        "POST",
        "/api/v1/auth/register",
        json={
            "email": "ctrl-name@example.no",
            "password": "StrongPassword123!",
            "full_name": "Ola\r\nBcc: attacker@evil.example",
        },
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "invalid_full_name"


def test_aml_completed_check_cannot_be_downgraded_and_signed_hr_contract_cannot_be_deleted(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cryptography.fernet import Fernet

    from myntos.core.config import get_settings

    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    try:
        sess = register(client, "compliance@example.no", full_name="Compliance Sjef")
        org_id = int(sess["memberships"][0]["organization_id"])
        cid = int(create_company(client, org_id, orgnr="910000403", name="Compliance AS")["id"])

        # Completed AML check cannot be downgraded to incomplete to bypass 5-year retention.
        aml = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/byraa/aml",
            json={
                "risk_level": "lav",
                "identity_verified": True,
                "beneficial_owners_verified": True,
                "pep_screened": True,
                "pep_flagged": False,
                "sanctions_screened": True,
                "purpose_of_relationship": "Regnskap",
            },
        )
        assert aml.status_code == 201, aml.text
        aml_id = int(aml.json()["id"])
        downgrade = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/byraa/aml/{aml_id}",
            json={"identity_verified": False},
        )
        assert downgrade.status_code == 422, downgrade.text
        assert downgrade.json()["code"] == "invalid_byraa_data"

        # Signed HR contract cannot be mutated, reverted to utkast, or deleted after avsluttet.
        emp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte",
            json={"full_name": "Kari Ansatt", "fnr": TENOR_FNR_1},
        ).json()
        con = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/hr/kontrakter",
            json={
                "employee_id": int(emp["id"]),
                "contract_type": "fast",
                "title": "Utvikler",
                "start_date": f"{THIS_YEAR}-01-01",
                "workplace": "Oslo",
                "weekly_hours": "37.50",
                "monthly_salary": "60000.00",
                "status": "signert",
            },
        )
        assert con.status_code == 201, con.text
        con_id = int(con.json()["id"])

        edit_salary = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/hr/kontrakter/{con_id}",
            json={"monthly_salary": "10000.00"},
        )
        assert edit_salary.status_code == 409, edit_salary.text

        revert = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/hr/kontrakter/{con_id}",
            json={"status": "utkast"},
        )
        assert revert.status_code == 409, revert.text

        terminate = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/hr/kontrakter/{con_id}",
            json={"status": "avsluttet", "end_date": f"{THIS_YEAR}-12-31"},
        )
        assert terminate.status_code == 200, terminate.text

        del_terminated = write(client, "DELETE", f"/api/v1/companies/{cid}/hr/kontrakter/{con_id}")
        assert del_terminated.status_code == 409, del_terminated.text
    finally:
        get_settings.cache_clear()


def test_repatriation_and_dump_omit_a03_signatur_and_historical_enk_when_fnr_excluded(
    client: TestClient,
) -> None:
    sess = register(client, "fnr-redaction@example.no", full_name="Redaction Eier")
    org_id = int(sess["memberships"][0]["organization_id"])
    cid = int(create_company(client, org_id, orgnr="910000403", name="Redaction AS")["id"])

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def _seed_and_export() -> tuple[list[str], list[str]]:
        sig_key = await storage.save(
            content=b'{"personNumber":"01015450301"}',
            filename="signatur.json",
            content_type="application/json",
        )
        a03_key = await storage.save(
            content=b'{"norskIdentifikator":"01015450301"}',
            filename="amelding_a03.json",
            content_type="application/json",
        )
        enk_att_key = await storage.save(
            content=b"%PDF-1.4\n01015450301",
            filename="privat_vedlegg.pdf",
            content_type="application/pdf",
        )

        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None

            af = AarsregnskapFiling(
                company_id=cid,
                year=2025,
                status="sendt",
                auth_method="id_porten",
                content_hash="d" * 64,
                aarsresultat=Decimal("0.00"),
                sum_eiendeler=Decimal("0.00"),
                sum_egenkapital=Decimal("0.00"),
                hovedskjema_xml="<hovedskjema/>",
                underskjema_xml="<underskjema/>",
            )
            db.add(af)
            await db.flush()
            db.add(
                AarsregnskapFilingDocument(
                    filing_id=af.id,
                    document_type="signatur_json",
                    filename="signatur.json",
                    content_type="application/json",
                    byte_size=30,
                    sha256="a" * 64,
                    storage_key=sig_key,
                )
            )
            db.add(
                AmeldingSubmission(
                    company_id=cid,
                    year=2025,
                    month=1,
                    period="2025-01",
                    status="godkjent",
                    idempotency_key="idem-am-1",
                    opplysningspliktig_orgnr="910000403",
                    virksomhet_orgnr="910000403",
                    a03_storage_key=a03_key,
                )
            )
            # Historical ENK filing on a company that is now an AS:
            db.add(
                SkattemeldingFiling(
                    company_id=cid,
                    year=2024,
                    status="sendt",
                    melding_id="SKI:1:1",
                    partsnummer=3001570199,
                    content_hash="c" * 64,
                    has_auditor=False,
                    aarsresultat=Decimal("0.00"),
                    skattemessig_resultat=Decimal("0.00"),
                    findings=[],
                    validation_status="validertOK",
                    validation_xml="<ok/>",
                    answers={"naeringstype": "enkeltpersonforetak"},
                    request_xml="<skattemelding><person>01015450301</person></skattemelding>",
                )
            )
            db.add(
                SkattemeldingAttachment(
                    company_id=cid,
                    year=2024,
                    filename="privat_vedlegg.pdf",
                    content_type="application/pdf",
                    byte_size=20,
                    sha256="b" * 64,
                    storage_key=enk_att_key,
                )
            )
            await db.commit()

        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            user = await db.scalar(select(User).where(User.email == "fnr-redaction@example.no"))
            assert company is not None
            assert user is not None
            rep_archive = await saft_repatriation.build_complete_export(
                db, storage, company=company, exported_by=user, include_unmasked_fnr_filings=False
            )
            dump_archive = await build_regnskap_dump(
                db, storage, company=company, include_unmasked_fnr_filings=False
            )
            try:
                rep_archive.spool.seek(0)
                with zipfile.ZipFile(rep_archive.spool) as zf:
                    rep_names = zf.namelist()
                dump_archive.spool.seek(0)
                with zipfile.ZipFile(dump_archive.spool) as zf:
                    dump_names = zf.namelist()
            finally:
                rep_archive.spool.close()
                dump_archive.spool.close()
            return rep_names, dump_names

    rep_names, dump_names = asyncio.run(_seed_and_export())
    for names in (rep_names, dump_names):
        assert not any("a03.json" in n for n in names), names
        assert not any("signatur" in n for n in names), names
        assert not any("skattemelding.xml" in n for n in names), names
    assert not any("privat_vedlegg.pdf" in n for n in dump_names), dump_names


def test_ztl_payroll_webhook_respects_final_status_and_monotonic_timestamps(
    client: TestClient,
) -> None:
    sess = register(client, "ztl-sec@example.no", full_name="ZTL Eier")
    org_id = int(sess["memberships"][0]["organization_id"])
    cid = int(create_company(client, org_id, orgnr="910000403", name="ZTL Sec AS")["id"])
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _run() -> tuple[str, list[dict[str, object]]]:
        async with sessions() as db:
            instr = BankPaymentInstruction(
                company_id=cid,
                kind=BankPaymentKind.PAYROLL.value,
                external_payment_id="pr-sec-1",
                end_to_end_id="pr-sec-e2e-1",
                source_account="12345678903",
                creditor_name="Lønnsutbetaling",
                creditor_account="12345678903",
                due_date=date(2026, 6, 1),
                status="InProgress",
                amount=Decimal("5000.00"),
                currency="NOK",
                payroll_transactions_json=[
                    {
                        "endToEndId": "e2e-known",
                        "status": "InProgress",
                        "timestamp": "2026-06-01T12:00:00+00:00",
                    }
                ],
                last_status_at=datetime(2026, 6, 1, 12, 0, tzinfo=UTC),
            )
            db.add(instr)
            await db.flush()

            # 1. Missing occurredAt must NOT overwrite timestamped entry.
            res1 = await ztl_webhooks.process_ztl_webhook_event(
                db,
                payload={
                    "id": "wh-no-ts",
                    "type": "PAYROLL_STATUS",
                    "data": {
                        "payrollId": "pr-sec-1",
                        "endToEndId": "e2e-known",
                        "status": "Rejected",
                    },
                },
            )
            assert res1.updated is False

            # 2. Unknown endToEndId must NOT be appended onto an initiated payroll.
            res2 = await ztl_webhooks.process_ztl_webhook_event(
                db,
                payload={
                    "id": "wh-rogue-e2e",
                    "type": "PAYROLL_STATUS",
                    "occurredAt": "2026-06-01T13:00:00Z",
                    "data": {
                        "payrollId": "pr-sec-1",
                        "endToEndId": "e2e-unknown-injected",
                        "status": "Completed",
                    },
                },
            )
            assert res2.updated is False

            # 3. Valid completion finalizes payroll; delayed downgrade must be ignored.
            res3 = await ztl_webhooks.process_ztl_webhook_event(
                db,
                payload={
                    "id": "wh-complete",
                    "type": "PAYROLL_STATUS",
                    "occurredAt": "2026-06-01T14:00:00Z",
                    "data": {
                        "payrollId": "pr-sec-1",
                        "endToEndId": "e2e-known",
                        "status": "Completed",
                    },
                },
            )
            assert res3.updated is True

            res4 = await ztl_webhooks.process_ztl_webhook_event(
                db,
                payload={
                    "id": "wh-late-downgrade",
                    "type": "PAYROLL_STATUS",
                    "occurredAt": "2026-06-01T15:00:00Z",
                    "data": {
                        "payrollId": "pr-sec-1",
                        "endToEndId": "e2e-known",
                        "status": "InProgress",
                    },
                },
            )
            assert res4.updated is False
            return instr.status, list(instr.payroll_transactions_json or [])

    status, txs = asyncio.run(_run())
    assert status == "Completed"
    assert len(txs) == 1
    assert txs[0]["endToEndId"] == "e2e-known"
