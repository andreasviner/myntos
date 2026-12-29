"""Wave 14 regression tests for thread-safe XML serialization, MCP idempotency & EN regexes.

Covers `#437` (`#431` items #1, #54, #90, #145):
- `#431` #54: ``core/xml_safe.py`` ``serialize_xml_bytes`` and ``serialize_xml_str``
  never mutate ``ET._namespace_map``, handle unqualified attributes + extra prefixed
  namespaces + ``xsi:``/``xml:``, leave input trees unmutated, and produce exact
  namespaces under concurrent multi-threaded execution.
- `#431` #1: ``auth/oauth_mcp/mcp_idempotency.py`` ``commit_claim_before_execute=True``
  (used by ``mcp_mottak.py:upload_to_mottak``) commits ``in_progress`` outside any
  savepoint so ``release_db_before_io(db)`` returns ``True`` during R2/PDF I/O,
  finalizes ``completed`` atomically via ``run_uninterruptible``, and deletes the
  ``in_progress`` claim on error or ``CancelledError`` without poisoning the key.
- `#431` #90 & #145: All 7 previously shadowed backend EN regex patterns now hit
  their specific rules while catch-alls stay at the end of ``_PATTERNS_EN``, and all
  9 unreachable duplicate patterns are removed with zero translation regressions.
"""

from __future__ import annotations

import asyncio
import base64
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.auth import agent_keys
from myntos.auth.oauth_mcp.mcp_idempotency import run_idempotent_mcp_tool
from myntos.auth.oauth_mcp.mcp_mottak import call_mottak_mcp_tool
from myntos.core import error_messages_en
from myntos.core.config import get_settings
from myntos.core.xml_safe import parse_xml_clark, serialize_xml_bytes, serialize_xml_str
from myntos.db.session import (
    dispose_engine,
    get_engine,
    has_active_tx_locks,
    has_uncommitted_writes,
    install_sqlite_savepoint_support,
    release_db_before_io,
)
from myntos.domain.identity.models import (
    AgentKeyScope,
    CompanyMembership,
    IdempotencyRecord,
    User,
)
from myntos.domain.ledger.models import Company
from tests.conftest import register, write


def _setup_company(
    client: TestClient, *, email: str, orgnr: str = "910000012"
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Wave14 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Wave14 {email}"},
    )
    assert resp.status_code == 201, resp.text
    return session, resp.json()


# ---------------------------------------------------------------------------
# Item 1 (#431 #54): Pure thread-safe XML serialization in core/xml_safe.py
# ---------------------------------------------------------------------------


def test_wave14_serialize_xml_thread_safe_and_pure() -> None:
    """#431 #54: serialize_xml_{bytes,str} never mutates globals and is thread-safe."""
    ns_map_before = dict(ET._namespace_map)  # type: ignore[attr-defined]

    ns_main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ns_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ns_xsi = "http://www.w3.org/2001/XMLSchema-instance"

    wb = ET.Element(f"{{{ns_main}}}workbook")
    sheets = ET.SubElement(wb, f"{{{ns_main}}}sheets")
    ET.SubElement(
        sheets,
        f"{{{ns_main}}}sheet",
        {"name": "Ark1", "sheetId": "1", f"{{{ns_rel}}}id": "rId1"},
    )
    orig_tag = wb.tag
    orig_attrib = dict(wb.attrib)

    raw_bytes = serialize_xml_bytes(wb, default_namespace=ns_main, namespaces={"r": ns_rel})
    assert b'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"' in raw_bytes
    assert (
        b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
        in raw_bytes
    )
    assert b'r:id="rId1"' in raw_bytes
    # Caller's tree is untouched.
    assert wb.tag == orig_tag
    assert wb.attrib == orig_attrib

    reparsed = parse_xml_clark(raw_bytes)
    assert reparsed.tag == f"{{{ns_main}}}workbook"
    assert reparsed[0][0].attrib[f"{{{ns_rel}}}id"] == "rId1"
    assert reparsed[0][0].attrib["name"] == "Ark1"

    # Unicode serialization with indentation, unqualified attrs, and xsi prefix.
    ns_aars = "urn:no:brreg:aarsregnskap"
    doc = ET.Element(
        f"{{{ns_aars}}}melding",
        {"orid": "18", f"{{{ns_xsi}}}schemaLocation": "urn:no:brreg:aarsregnskap x.xsd"},
    )
    ET.SubElement(doc, f"{{{ns_aars}}}beloep").text = "42000"
    xml_str = serialize_xml_str(doc, default_namespace=ns_aars, indent_space="  ")
    assert 'xmlns="urn:no:brreg:aarsregnskap"' in xml_str
    assert 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"' in xml_str
    assert 'orid="18"' in xml_str
    assert "\n  <beloep>42000</beloep>\n" in xml_str

    # xml_declaration=False omits header (SAF-T custom declaration workflow).
    no_decl = serialize_xml_bytes(doc, default_namespace=ns_aars, xml_declaration=False)
    assert not no_decl.startswith(b"<?xml")
    assert no_decl.startswith(b"<melding ")

    # Concurrent multi-threaded serialization across 4 distinct namespaces never cross-contaminates.
    namespaces_to_test = [
        ("urn:StandardAuditFile-Taxation-Financial:NO", "AuditFile"),
        ("urn:no:skatteetaten:fastsetting:formueinntekt:skattemelding:upersonlig:v2", "melding"),
        ("urn:no:brreg:aarsregnskap:hovedskjema", "melding"),
        ("http://schemas.openxmlformats.org/package/2006/relationships", "Relationships"),
    ]

    def _worker(idx: int) -> None:
        ns_uri, root_local = namespaces_to_test[idx % len(namespaces_to_test)]
        for _ in range(25):
            el = ET.Element(f"{{{ns_uri}}}{root_local}", {"id": str(idx)})
            ET.SubElement(el, f"{{{ns_uri}}}child").text = f"v{idx}"
            out = serialize_xml_bytes(el, default_namespace=ns_uri)
            parsed = parse_xml_clark(out)
            assert parsed.tag == f"{{{ns_uri}}}{root_local}"
            assert parsed[0].tag == f"{{{ns_uri}}}child"
            assert parsed.attrib["id"] == str(idx)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_worker, range(16)))

    assert dict(ET._namespace_map) == ns_map_before  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Item 2 (#431 #1): MCP idempotency claim committed before external I/O
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wave14_mcp_idempotency_commit_claim_releases_db_and_cleans_up(
    client: TestClient, database_url: str
) -> None:
    """#431 #1: commit_claim_before_execute commits in_progress outside savepoint and cleans up."""
    session_data, company_data = _setup_company(client, email="w14-mcp-idem@example.com")
    cid = int(company_data["id"])
    uid = int(session_data["user"]["id"])

    engine = create_async_engine(database_url)
    sm = async_sessionmaker(engine, expire_on_commit=False)

    def _ok(payload: dict[str, Any], *, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"isError": False, "payload": payload, "meta": meta}

    def _err(detail: str, code: str) -> dict[str, Any]:
        return {"isError": True, "detail": detail, "code": code}

    try:
        # 1. Happy path: execute() sees NO savepoint, NO dirty writes, release_db_before_io -> True,
        #    and concurrent observer sees committed in_progress before completion.
        entered = asyncio.Event()
        proceed = asyncio.Event()
        seen_state: dict[str, bool] = {}

        async def _run_first() -> dict[str, Any]:
            async with sm() as db:

                async def _exec() -> dict[str, Any]:
                    seen_state["nested"] = db.in_nested_transaction()
                    seen_state["dirty"] = has_uncommitted_writes(db)
                    seen_state["locked"] = has_active_tx_locks(db)
                    seen_state["released"] = await release_db_before_io(db)
                    entered.set()
                    await proceed.wait()
                    return {"uploaded": 1}

                return await run_idempotent_mcp_tool(
                    db,
                    company_id=cid,
                    user_id=uid,
                    tool_name="upload_to_mottak",
                    raw_idempotency_key="w14-key-ok",
                    canonical_request={"n": 1},
                    execute=_exec,
                    ok_fn=_ok,
                    err_fn=_err,
                    commit_claim_before_execute=True,
                )

        first_task = asyncio.create_task(_run_first())
        await entered.wait()
        assert seen_state == {"nested": False, "dirty": False, "locked": False, "released": True}

        # Concurrent call with same key while first is in I/O gets idempotency_in_progress.
        async with sm() as db2:
            in_prog = await run_idempotent_mcp_tool(
                db2,
                company_id=cid,
                user_id=uid,
                tool_name="upload_to_mottak",
                raw_idempotency_key="w14-key-ok",
                canonical_request={"n": 1},
                execute=AsyncMock(side_effect=AssertionError("must not execute")),
                ok_fn=_ok,
                err_fn=_err,
                commit_claim_before_execute=True,
            )
            assert in_prog["isError"] is True
            assert in_prog["code"] == "idempotency_in_progress"

        proceed.set()
        res1 = await first_task
        assert res1["isError"] is False
        assert res1["payload"] == {"uploaded": 1}

        # Replay returns cached payload with idempotency_replayed=True without calling execute().
        async with sm() as db3:
            res_replay = await run_idempotent_mcp_tool(
                db3,
                company_id=cid,
                user_id=uid,
                tool_name="upload_to_mottak",
                raw_idempotency_key="w14-key-ok",
                canonical_request={"n": 1},
                execute=AsyncMock(side_effect=AssertionError("must not re-execute")),
                ok_fn=_ok,
                err_fn=_err,
                commit_claim_before_execute=True,
            )
            assert res_replay["isError"] is False
            assert res_replay["payload"] == {"uploaded": 1, "idempotency_replayed": True}

        # 2. Failure & CancelledError clean up the committed in_progress claim (never poisons key).
        for exc_cls in (RuntimeError, asyncio.CancelledError):
            idem_key = f"w14-key-{exc_cls.__name__}"
            async with sm() as db:

                async def _boom(err_cls: type[BaseException] = exc_cls) -> dict[str, Any]:
                    raise err_cls("simulated abort")

                with pytest.raises(exc_cls):
                    await run_idempotent_mcp_tool(
                        db,
                        company_id=cid,
                        user_id=uid,
                        tool_name="upload_to_mottak",
                        raw_idempotency_key=idem_key,
                        canonical_request={"k": idem_key},
                        execute=_boom,
                        ok_fn=_ok,
                        err_fn=_err,
                        commit_claim_before_execute=True,
                    )

            async with sm() as db_check:
                leftover = await db_check.scalar(
                    select(IdempotencyRecord).where(
                        IdempotencyRecord.company_scope == cid,
                        IdempotencyRecord.idempotency_key == idem_key,
                    )
                )
                assert leftover is None

                # Retry with same key succeeds cleanly after cleanup.
                retried = await run_idempotent_mcp_tool(
                    db_check,
                    company_id=cid,
                    user_id=uid,
                    tool_name="upload_to_mottak",
                    raw_idempotency_key=idem_key,
                    canonical_request={"k": idem_key},
                    execute=AsyncMock(return_value={"recovered": True}),
                    ok_fn=_ok,
                    err_fn=_err,
                    commit_claim_before_execute=True,
                )
                assert retried["isError"] is False
                assert retried["payload"] == {"recovered": True}

        # 3. End-to-end call_mottak_mcp_tool releases DB before R2 storage.save.
        async with sm() as db:
            company = await db.get(Company, cid)
            user = await db.get(User, uid)
            assert company is not None and user is not None
            company.agent_access_enabled = True
            membership = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == uid,
                )
            )
            assert membership is not None
            issued = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="Wave14 MCP Key",
                scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
            )
            pair = await agent_keys.exchange_connection_key(
                db, issued.connection_key, client="pytest-mcp"
            )
            await db.commit()
            access = await agent_keys.resolve_access_token(db, pair.access_token, record_use=False)

            storage_observations: list[tuple[bool, bool]] = []

            class _ObservingStorage:
                async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
                    storage_observations.append((db.in_nested_transaction(), db.in_transaction()))
                    return f"c/{cid}/mottak/test.pdf"

                async def delete(self, key: str) -> None:
                    return None

            minimal_pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
            res = await call_mottak_mcp_tool(
                db,
                access=access,
                company=company,
                membership=membership,
                tool_name="upload_to_mottak",
                arguments={
                    "idempotency_key": "w14-mottak-e2e-001",
                    "files": [
                        {
                            "filename": "kvittering.pdf",
                            "content_base64": base64.b64encode(minimal_pdf).decode("ascii"),
                        }
                    ],
                },
                ok_fn=_ok,
                err_fn=_err,
                storage=_ObservingStorage(),  # type: ignore[arg-type]
            )
            assert res is not None and res["isError"] is False, res
            assert storage_observations == [(False, False)]
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Item 3 (#431 #90 & #145): Unshadowed backend EN patterns + dead dup removal
# ---------------------------------------------------------------------------


def test_wave14_backend_en_patterns_unshadowed_and_deduped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#431 #90 & #145: All 7 previously shadowed rules fire; 9 dead duplicates removed safely."""
    untranslated: list[str] = []

    def _spy(text: str, *, source: str, code: str | None = None) -> None:
        untranslated.append(f"{source}:{code}:{text}")

    monkeypatch.setattr(error_messages_en, "report_untranslated_text", _spy)

    # All 7 previously shadowed specific rules now hit their specific translation.
    specific_cases = [
        (
            "perioden 2026-03 er låst. Lås den opp under Periodelås før du bokfører "
            "i denne måneden",
            "Period 2026-03 is locked. Unlock it under Period lock before posting in this month.",
        ),
        (
            "Perioden 2026-03 er låst. Velg en åpen bokføringsdato i 2026.",
            "Period 2026-03 is locked. Choose an open posting date in 2026.",
        ),
        (
            "perioden 2026-03 er låst. Lås opp perioden under Periodelås før du kan bokføre en "
            "faktura med denne datoen",
            "Period 2026-03 is locked. Unlock the period under Period lock before posting an "
            "invoice with this date.",
        ),
        (
            "regnskapsåret 2025 er avsluttet",
            "Financial year 2025 is closed. Reopen the year under Year-end closing "
            "to make changes.",
        ),
        (
            "Regnskapsåret 2025 er avsluttet og kan ikke bokføres i.",
            "Financial year 2025 is closed and cannot be posted to.",
        ),
        (
            "Regnskapsåret 2025 er avsluttet og tar ikke imot nye bilag før det eventuelt "
            "gjenåpnes under Årsavslutning.",
            "Financial year 2025 is closed and will not accept new vouchers unless reopened under "
            "Year-end closing.",
        ),
        (
            "ugyldig opptjeningsår for feriepenger for Ola Nordmann («2024»). Velg «prior» "
            "(2025, trekkfritt) eller «current» (2026, skattepliktig).",
            "Invalid holiday-pay earning year for Ola Nordmann ('2024'). Choose 'prior' "
            "(2025, tax-free) or 'current' (2026, taxable).",
        ),
    ]
    for nb, expected_en in specific_cases:
        assert error_messages_en.localize_text(nb, language="en") == expected_en

    # Catch-alls still work at the end of _PATTERNS_EN for arbitrary suffixes.
    assert (
        error_messages_en.localize_text(
            "Perioden 2026-03 er låst for nye endringer.", language="en"
        )
        == "Period 2026-03 is locked. Unlock the period under Period lock to make changes."
    )
    assert (
        error_messages_en.localize_text(
            "Regnskapsåret 2025 er avsluttet for nye endringer.", language="en"
        )
        == "Financial year 2025 is closed. Reopen the year under Year-end closing to make changes."
    )

    # All 9 deleted duplicate entries still translate cleanly via surviving patterns.
    surviving_cases = [
        "konto 1500 brukes av Myntos til noe annet og kan ikke være en bankkonto",
        "fakturadatoen (01.05.2026) er tidligere enn leveringsdatoen (10.05.2026). "
        "Salgsdokument med merverdiavgift kan som hovedregel ikke utstedes før levering",
        "mva-meldingen for termin 2 2026 er allerede sendt inn. "
        "Kontroller om du må sende en endringsmelding under Mva etterpå",
        "det finnes allerede utstedte dokumenter i 2026 med en senere dato (15.05.2026). "
        "Kontroller at fakturadato og nummerrekkefølge er i samsvar med bokføringsreglene",
        "kreditnotaen får dagens dato (20.05.2026) etter bokføringsforskriften § 5-2-7 og "
        "GBS 1 (kreditnotaer tilbakedateres ikke). Fordi opprinnelig faktura var datert "
        "01.04.2026, føres kreditnotaen i inneværende periode og ikke i den opprinnelige måneden",
        "ny fakturadato (01.05.2026) er den samme som dagens fakturadato. "
        "Velg en annen dato for å flytte fakturaen",
        "faktura 2026-0001 er allerede sendt til kunden via EHF. Når du endrer dato, "
        "opprettes både en kreditnota og en ny faktura med nytt fakturanummer og ny KID. "
        "Husk å sende begge dokumentene til kunden",
        "arbeidsforhold-ID «EMP-1» er allerede i bruk i dette selskapet",
        "Ola Nordmann har allerede fått utbetalt feriepenger for 2025 i 2026 som overstiger "
        "ny avsetning.",
    ]
    for nb in surviving_cases:
        out = error_messages_en.localize_text(nb, language="en")
        assert out != nb

    # Wave 14 #11 (#441) NAV inntektsmelding in-flight/uncertain error translation.
    nav_nb = (
        "inntektsmeldingen er allerede under innsending eller har usikker status hos NAV; "
        "oppdater status fra NAV før du prøver på nytt"
    )
    assert error_messages_en.translate_error_detail(
        "nav_inntektsmelding_state", nav_nb, language="en"
    ) == (
        "This income report (inntektsmelding) is already being submitted or has an uncertain "
        "status at NAV; refresh status from NAV before trying again."
    )

    # Wave 14 #444 domain-ops exact & parameterized EN translations.
    ops_cases = [
        "bare eier kan sette høyere eller lik prioritet som en aktiv eier-regel",
        "reiseregningen eller kjøreboken finnes ikke lenger",
        "en reversert reiseregning eller kjørebok kan ikke godkjennes",
        "en reversert leverandørfaktura kan ikke godkjennes",
        "kan ikke bokføre terminer etter at den opprinnelige avsetningen "
        "(omklassifiseringen) er tilbakeført",
        "kan ikke tilbakeføre den opprinnelige avsetningen ved delvis reversering av "
        "enkeltterminer; reverser hele periodiseringsplanen uten å angi terminer",
        "kan ikke reversere verdiendringen når beholdningen er 0 andeler. Reverser salget først",
        "kan ikke reversere verdiendringen før etterfølgende salg som har brukt "
        "verdiendringen er reversert",
        "kan ikke reversere verdiendringen fordi finansielle anleggsmidler (13xx) ikke kan "
        "oppskrives over historisk kostpris (regnskapsloven § 5-3)",
        "Standard mva-kode på tilkoblingen er 0, men selskapet er mva-registrert på "
        "oppgjørsdatoen. Velg mva-kode 3, 31, 33, 5, 6 eller 52 før bokføring.",
        "Delvis refusjon på ordre med flere mva-satser mangler linjefordeling. "
        "Bekreft riktig mva-kode før bokføring.",
        "Perioden 2026-03 er låst. Bilag i denne måneden kan ikke bokføres før perioden "
        "eventuelt låses opp under Periodelås.",
        "Vipps-oppgjøret inneholder ukjente linjetyper (ADJUSTMENT, OTHER); "
        "kontroller oppgjøret før bokføring.",
        "det finnes allerede en telling for 2026, som bygger på regnskapstallene fra 2025. "
        "Trekk tilbake tellingen for 2026 først",
    ]
    for nb in ops_cases:
        out = error_messages_en.localize_text(nb, language="en")
        assert out != nb
        assert "\u2014" not in out

    # Wave 14 #450 domain-core exact & parameterized EN translations.
    core_cases = [
        "alle betalinger i samme remitteringsbunt må ha samme valuta",
        "beløpet må være et gyldig tall",
        "selskapet er ikke mva-registrert på denne datoen, så «Import» kan ikke brukes. "
        "Før hele beløpet inkludert mva som varekjøp eller vanlig kostnad med mva-kode 0.",
        "konto 6800 kan ikke slettes fordi den er i bruk. Deaktiver den i stedet, "
        "så forsvinner den fra nye føringer",
        "selskapet har ikke noe regnskapsår 2024 i Myntos",
        "«Avdeling» er i bruk på bokførte linjer og kan ikke slettes. "
        "Deaktiver den i stedet: da tilbys den ikke i nye føringer",
        "01 Oslo er i bruk på bokførte linjer og kan ikke slettes. "
        "Deaktiver den i stedet: da tilbys den ikke i nye føringer, og linjene beholder den",
        "Selskapet er oppløst, og regnskapet sluttet 31.12.2025; det går ikke an å føre etter det.",
    ]
    for nb in core_cases:
        out = error_messages_en.localize_text(nb, language="en")
        assert out != nb
        assert "\u2014" not in out

    # Wave 14 #453 domain-filings EN translations (aarsregnskap, skattemelding, aksjonaer).
    filings_cases = [
        "Sum overføringer og disponeringer (100000.00 kr) stemmer ikke med årsresultatet "
        "(90000.00 kr). Differanse: 10000.00 kr.",
        "Noteteksten for Note 1 (regnskapsprinsipper) er 10500 tegn, men "
        "Brønnøysundregistrene tillater maks 9999 tegn. Forkort teksten før innsending.",
        "Noteteksten for Note 7 (hovedvilkår lån til daglig leder) er 10100 tegn, men "
        "Brønnøysundregistrene tillater maks 9999 tegn. Forkort teksten før innsending.",
        "Formuesfrie balanseposter er holdt utenfor formuen (1070 Utsatt skattefordel). "
        "Utsatt skattefordel og goodwill inngår ikke i skattemessig formue.",
        "Ikke-fradragsberettigede gjeldsposter er holdt utenfor gjelden i "
        "formuesberegningen (2120 Utsatt skatt). Utsatt skatt, avsatt utbytte og ikke "
        "fastsatt betalbar skatt gir ikke gjeldsfradrag per 31.12.",
        "Registrerte skattemessige formuesverdier under Verdipapirer og formue sendes ikke "
        "i næringsspesifikasjonen for enkeltpersonforetak uten full regnskapsplikt med "
        "100 % eierandel. Kontroller at formuesverdiene står riktig i din personlige "
        "skattemelding på skatteetaten.no.",
        "Inngående saldogrupper for 2025 ble ikke overskrevet fordi anleggsregisteret "
        "allerede har inngående saldoer for 2024, 2025.",
        "XML-filen manglet beregnet utgående fremførbart underskudd "
        "(fremfoerbartUnderskuddIInntekt), så fjorårets inngående underskudd ble brukt som "
        "utgangspunkt. Kontroller beløpet.",
        "hendelsestypen «utbytte» støtter ikke undertype (nyemisjon)",
        "ugyldig undertype «feil» for hendelsestypen «kapitalforhoyelse» "
        "(tillatte verdier: nyemisjon, fondsemisjon)",
        "pålydende etter hendelsen må være et ikke-negativt tall",
        "kildeskatt på hendelseslinjen må være et ikke-negativt tall",
        "inngående innbetalt aksjekapital må være et gyldig tall",
        "antall aksjer på hendelsen kan ikke være negativt",
        "antall aksjer på en hendelseslinje må være minst 1",
        "Hendelsen 2025-05-01 har en ugyldig undertype («feil») for typen «kapitalforhoyelse».",
        "Hendelsen 2025-05-01 inneholder negative eller ugyldige beløp eller aksjeantall.",
        "Hendelsen 2025-05-01 har en aksjonærlinje uten positivt antall aksjer "
        "(minst 1 aksje kreves).",
        "Kapitalforhøyelsen 2025-05-01 må ha et beløp større enn 0.",
        "Kapitalforhøyelsen 2025-05-01 har samlet beløp 50000 kr, men summen på "
        "aksjonærlinjene er 40000 kr.",
        "Kapitalforhøyelsen 2025-05-01 har samlet overkurs 10000 kr, men summen på "
        "aksjonærlinjene er 5000 kr.",
        "Kapitalnedsettelsen 2025-05-01 må ha et beløp større enn 0.",
        "Kapitalnedsettelsen 2025-05-01 har samlet beløp 20000 kr, men summen på "
        "aksjonærlinjene er 15000 kr.",
    ]
    for nb in filings_cases:
        out = error_messages_en.localize_text(nb, language="en")
        assert out != nb
        assert "\u2014" not in out

    # Wave 14 #461 domain-saft exact & parameterized EN translations.
    saft_cases = [
        "regnskapsdumpen inneholder ugyldig regnskapsår",
        "regnskapsdumpen spenner over for mange år (maks 100 år)",
        "regnskapsdumpen har ugyldig dato på et bilag",
        "regnskapsdumpen har ugyldig beløp i et bilag",
        "Excel-filen har flere ark som peker til samme arkfil og kan ikke leses",
        "Excel-filen inneholder for mange celler og kan ikke leses",
        "Selskapet har ikke noe regnskapsår.",
        "filen har mer enn 150\u00a0000 bilag, som er flere enn Myntos henter på en gang. "
        "Ta ut SAF-T-filen for en kortere periode",
        "konto 1920 kan ikke kobles til reskontrokonto 1500",
        "konto 1920 kan ikke kobles til mva-konto 2700",
        "«Til og med» må være 1. januar 2025 eller senere",
        "1 bilag i filen har en linje med 0,00 kr i beløp og mva-beløp samtidig, "
        "som ikke kan føres: V-101. Rett bilaget i det gamle programmet eller ta ut "
        "filen på nytt.",
        "12 bilag i filen har en linje med 0,00 kr i beløp og mva-beløp samtidig, "
        "som ikke kan føres: V-101, V-102 …. Rett bilaget i det gamle programmet eller "
        "ta ut filen på nytt.",
    ]
    from myntos.core.i18n_audit import looks_like_untranslated_norwegian

    for nb in saft_cases:
        out = error_messages_en.localize_text(nb, language="en")
        assert out != nb
        assert not looks_like_untranslated_norwegian(out)
        assert "\u2014" not in out

    # Wave 14 #462 domain-mva-skatt exact & parameterized EN translations.
    mva_skatt_cases = [
        "beløpet er for lite til å inneholde mva",
        "Mva-meldingen mangler organisasjonsnummer og kan ikke importeres.",
        "et upostert bilag kan ikke inngå i oppgjøret",
        "oppløsningsmelding til Brønnøysund (aksjeloven § 16-4) må registreres før slettemelding",
        "fangstmengde (kg) overstiger maksgrensen",
        "kan bare registrere mengde på et bokført bilag",
        "mengde overstiger maksgrensen",
        "produktnavn kan være maks 255 tegn",
        "produktnummer kan være maks 64 tegn",
        "enhet kan være maks 16 tegn",
        "oppgitt mva-beløp stemmer ikke med en gyldig norsk mva-sats "
        "(25 %, 15 %, 12 % eller 11,11 %); oppgi mva-kode eksplisitt "
        "(eller 0 hvis uten fradrag)",
        "deklarasjonsnummeret finnes allerede",
        "MVA-meldingen fra Skatteetaten tilhører et annet organisasjonsnummer.",
        "MVA-meldingen fra Skatteetaten var for stor.",
        "Svaret fra Skatteetaten ved innsending av a-melding var for stort.",
        "Tilbakemeldingen (A03) fra Skatteetaten var for stor.",
        "Avstemmingsrapporten (A07) fra Skatteetaten var for stor.",
        "kontoplanen har ingen konto 3000",
        "konto 3000 er deaktivert. Aktiver den i kontoplanen, eller velg en annen",
        "bilag 42 fra journal J-1 kan ikke inngå i oppgjøret",
        "mva-oppgjørsbilag 42 kan ikke inngå i oppgjøret",
        "bilag 42 er allerede bokført med mva og kan ikke inngå i tilbakegående avgiftsoppgjør",
        "Filen har flere enn 10000 rader, som overstiger maksgrensen per import",
        "Kreditorfristen løper ut i dag (15.05.2026).",
        "slettemelding til Brønnøysund kan ikke sendes før etter kreditorfristen "
        "(15.05.2026, 6 uker etter kunngjort oppløsningsmelding)",
        "konto 1500 krever at motpart oppgis",
        "selskapet er ikke mva-registrert og kan ikke bruke mva-kode '3'",
        "mva-beløpet (125.00) må være lavere enn totalbeløpet (100.00)",
        "oppgitt mva-beløp (300.00) overstiger mva-satsen for mva-kode 1",
        "oppgitt mva-beløp (250.00) stemmer ikke med mva-kode 1 for ubetalt leverandørfaktura",
        "konto 2700 er en mva-konto og kan ikke være motkonto for toll og frakt",
        "konto 1920 kan ikke brukes som kostnadskonto for tolldeklarasjon",
    ]
    for nb in mva_skatt_cases:
        out = error_messages_en.localize_text(nb, language="en")
        assert out != nb
        assert not looks_like_untranslated_norwegian(out)
        assert "\u2014" not in out
    assert untranslated == []


@pytest.mark.asyncio
async def test_wave14_sqlite_savepoint_respects_outer_rollback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SQLite ``begin_nested()`` writes after ``SELECT`` must roll back with outer rollback."""
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'savepoint-probe.db'}"

    # 1. Verify ``db/session.py:get_engine()`` automatically installs SQLite savepoint support
    #    and that calling ``install_sqlite_savepoint_support`` twice is idempotent.
    await dispose_engine()
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    try:
        engine = get_engine()
        install_sqlite_savepoint_support(engine)  # idempotent second call must not double-BEGIN
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE sp_probe (id INTEGER PRIMARY KEY)"))

        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        # SELECT -> begin_nested() INSERT -> outer rollback() MUST leave 0 rows.
        async with session_factory() as db:
            await db.execute(text("SELECT 1"))
            async with db.begin_nested():
                await db.execute(text("INSERT INTO sp_probe (id) VALUES (42)"))
            await db.rollback()

        async with session_factory() as verify_db:
            rows = list((await verify_db.execute(text("SELECT id FROM sp_probe"))).scalars().all())
        assert rows == []

        # SELECT -> begin_nested() INSERT -> outer commit() MUST persist the row.
        async with session_factory() as db:
            await db.execute(text("SELECT 1"))
            async with db.begin_nested():
                await db.execute(text("INSERT INTO sp_probe (id) VALUES (99)"))
            await db.commit()

        async with session_factory() as verify_db:
            rows = list((await verify_db.execute(text("SELECT id FROM sp_probe"))).scalars().all())
        assert rows == [99]
    finally:
        await dispose_engine()
        get_settings.cache_clear()

    # 2. Verify NullPool SQLite engine (as used by ``tests/conftest.py:open_test_client``)
    #    with ``install_sqlite_savepoint_support`` + PRAGMA connect listeners rolls back cleanly.
    nullpool_url = f"sqlite+aiosqlite:///{tmp_path / 'savepoint-nullpool.db'}"
    np_engine = create_async_engine(nullpool_url, poolclass=NullPool)
    install_sqlite_savepoint_support(np_engine)
    try:
        async with np_engine.begin() as conn:
            await conn.execute(text("CREATE TABLE np_probe (id INTEGER PRIMARY KEY)"))
        np_factory = async_sessionmaker(np_engine, expire_on_commit=False)
        async with np_factory() as db:
            await db.execute(text("SELECT 1"))
            async with db.begin_nested():
                await db.execute(text("INSERT INTO np_probe (id) VALUES (7)"))
            await db.rollback()
        async with np_factory() as verify_db:
            rows = list((await verify_db.execute(text("SELECT id FROM np_probe"))).scalars().all())
        assert rows == []

        # Concurrent writer session must succeed while another session already ran SELECT,
        # and the first session must see the committed write (PostgreSQL READ COMMITTED)
        # before opening a subsequent savepoint without ``database is locked``.
        async with np_factory() as reader_db:
            before = list(
                (await reader_db.execute(text("SELECT id FROM np_probe"))).scalars().all()
            )
            assert before == []
            async with np_factory() as writer_db:
                await writer_db.execute(text("INSERT INTO np_probe (id) VALUES (11)"))
                await writer_db.commit()
            seen = list((await reader_db.execute(text("SELECT id FROM np_probe"))).scalars().all())
            assert seen == [11]
            async with reader_db.begin_nested():
                await reader_db.execute(text("INSERT INTO np_probe (id) VALUES (12)"))
            await reader_db.rollback()
        async with np_factory() as verify_db:
            rows = list((await verify_db.execute(text("SELECT id FROM np_probe"))).scalars().all())
        assert rows == [11]
    finally:
        await np_engine.dispose()
