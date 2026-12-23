"""Tests for RF-1086 pre-flight findings clarity and English localization."""

from __future__ import annotations

from fastapi.testclient import TestClient

from myntos.core.error_messages_en import localize_text, translate_error_detail
from tests.conftest import register, write

ORGNR = "910000004"
TENOR_FNR_1 = "26829398612"

_NORWEGIAN_LEAK_MARKERS = (
    "aksjeklasse",
    "aksjonær",
    "hendelsen",
    "utbyttet",
    "overdragelsen",
    "utfisjoneringen",
    "tilbakebetalingen",
    "skatteetaten krever",
    "pålydende",
    "ugyldig",
    "mangler",
    "fordelt på",
    "vederlagsaksje",
    "\u2014",
)


def _create_as_company(client: TestClient) -> int:
    session = register(client, "aksjonaer-en@example.no", full_name="Ada Lovelace")
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "name": "Nordlys Tech AS",
            "orgnr": ORGNR,
            "organisation_form": "AS",
            "currency": "NOK",
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


def test_deleting_incorporation_event_explains_unallocated_shares_in_nb_and_en(
    client: TestClient,
) -> None:
    """Deleting a stiftelse event while a shareholder exists produces a clear, localized finding."""
    cid = _create_as_company(client)

    # 1. Create share class 01 with 0 opening shares (newly founded AS in 2026).
    sc_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser",
        json={"code": "01", "name": "Ordinære aksjer"},
    )
    assert sc_res.status_code == 201, sc_res.text
    sc_id = sc_res.json()["id"]

    # 2. Empty register: finding directs user to add a shareholder under Aksjeeierbok.
    nb_empty = client.get(f"/api/v1/companies/{cid}/aksjonaer", params={"aar": 2026})
    assert nb_empty.status_code == 200
    nb_empty_findings = nb_empty.json()["classes"][0]["findings"]
    assert any(
        f["code"] == "ingen_aksjonaerer"
        and "Legg til minst en aksjonær under «Aksjeeierbok»" in f["message"]
        for f in nb_empty_findings
    )

    en_empty = client.get(
        f"/api/v1/companies/{cid}/aksjonaer",
        params={"aar": 2026},
        headers={"Accept-Language": "en"},
    )
    assert en_empty.status_code == 200
    en_empty_findings = en_empty.json()["classes"][0]["findings"]
    en_empty_msg = next(f["message"] for f in en_empty_findings if f["code"] == "ingen_aksjonaerer")
    assert en_empty_msg == (
        "Share class 01 (Ordinary shares) has no shareholders in 2026. "
        'Add at least one shareholder under "Shareholder register" before submitting.'
    )

    # 3. Add shareholder, record incorporation (clears blocker), then delete incorporation.
    holder_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer",
        json={"kind": "person", "name": "Ada Lovelace", "national_id": TENOR_FNR_1},
    )
    assert holder_res.status_code == 201, holder_res.text
    holder_id = holder_res.json()["id"]

    ev_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/hendelser",
        json={
            "share_class_id": sc_id,
            "event_type": "stiftelse",
            "subtype": "1",
            "event_date": "2026-02-01",
            "total_shares": 100,
            "par_value_after": "300",
            "total_amount": "30000.00",
            "lines": [
                {
                    "shareholder_id": holder_id,
                    "role": "mottaker",
                    "shares": 100,
                    "amount": "30000.00",
                }
            ],
        },
    )
    assert ev_res.status_code == 201, ev_res.text
    ev_id = ev_res.json()["id"]

    clean = client.get(
        f"/api/v1/companies/{cid}/aksjonaer",
        params={"aar": 2026},
        headers={"Accept-Language": "en"},
    )
    assert clean.status_code == 200
    assert clean.json()["blocked"] is False

    # Delete the incorporation event while the shareholder remains in the register.
    del_ev = write(client, "DELETE", f"/api/v1/companies/{cid}/aksjonaer/hendelser/{ev_id}")
    assert del_ev.status_code == 204

    nb_after = client.get(f"/api/v1/companies/{cid}/aksjonaer", params={"aar": 2026})
    assert nb_after.status_code == 200
    nb_msg = next(
        f["message"]
        for f in nb_after.json()["classes"][0]["findings"]
        if f["code"] == "ingen_aksjonaerer"
    )
    assert "Ingen aksjonærer har aksjer i aksjeklasse 01 (Ordinære aksjer) i 2026." in nb_msg
    assert "«Hendelser i året»" in nb_msg

    en_after = client.get(
        f"/api/v1/companies/{cid}/aksjonaer",
        params={"aar": 2026},
        headers={"Accept-Language": "en"},
    )
    assert en_after.status_code == 200
    en_msg = next(
        f["message"]
        for f in en_after.json()["classes"][0]["findings"]
        if f["code"] == "ingen_aksjonaerer"
    )
    assert en_msg == (
        "No shareholders hold shares in share class 01 (Ordinary shares) in 2026. "
        'Record the incorporation under "Corporate events during the year" or enter opening '
        "shares on the shareholders before submitting."
    )

    # Top-level findings also localize in English (e.g. missing share class).
    del_holder = write(
        client, "DELETE", f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer/{holder_id}"
    )
    assert del_holder.status_code == 204
    del_class = write(client, "DELETE", f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser/{sc_id}")
    assert del_class.status_code == 204

    en_no_class = client.get(
        f"/api/v1/companies/{cid}/aksjonaer",
        params={"aar": 2026},
        headers={"Accept-Language": "en"},
    )
    assert en_no_class.status_code == 200
    top_findings = en_no_class.json()["findings"]
    assert any(
        f["code"] == "ingen_aksjeklasse" and "No share class is registered yet." in f["message"]
        for f in top_findings
    )


def test_all_rf1086_finding_messages_localize_cleanly_to_english() -> None:
    """Every RF-1086 finding template translates cleanly without Norwegian leaks."""
    samples = [
        "Aksjonærregisteroppgaven (RF-1086) gjelder aksjeselskap (AS/ASA), ikke «ENK».",
        "Aksjonærregisteroppgaven (RF-1086) gjelder aksjeselskap (AS/ASA), ikke «ukjent».",
        (
            "Selskapet har ingen aksjeklasse registrert ennå. Legg til aksjeklassen "
            "(vanligvis 01 Ordinære aksjer) eller hent fra fjorårets oppgave."
        ),
        (
            "Ingen kontakt-e-post er satt. Oppgi en e-postadresse før innsending slik "
            "at Skatteetaten kan sende kvittering og eventuelle tilbakemeldinger."
        ),
        (
            "Aksjekapitalen i aksjeeierboken (30000.00 kr) avviker fra konto 2000 i "
            "regnskapet (0.00 kr) ved utgangen av 2026. Kontroller at eventuelle "
            "kapitalendringer er registrert begge steder."
        ),
        (
            "Aksjonæren «Ada Lovelace» har negativ aksjebeholdning "
            "(0 ved årets start, -10 ved årets slutt)."
        ),
        (
            "Ingen aksjonærer har aksjer i aksjeklasse 01 (Ordinære aksjer) i 2026. "
            "Registrer stiftelse under «Hendelser i året» eller fyll inn inngående "
            "aksjer på aksjonærene før innsending."
        ),
        (
            "Ingen aksjonærer har aksjer i aksjeklasse 02 (A-aksjer) i 2026. "
            "Registrer stiftelse under «Hendelser i året» eller fyll inn inngående "
            "aksjer på aksjonærene før innsending."
        ),
        (
            "Aksjeklasse 01 (Ordinære aksjer) har ingen aksjonærer i 2026. "
            "Legg til minst en aksjonær under «Aksjeeierbok» før innsending."
        ),
        (
            "Aksjeklasse 01 (Ordinære aksjer) har ingen aksjonærer i 2026. "
            "Skatteetaten krever minst ett underskjema ved innsending."
        ),
        "Aksjeklasse 01 har 100 aksjer 01.01.2026, men summen på aksjonærene er 50.",
        "Aksjeklasse 01 har 100 aksjer 31.12.2026, men summen på aksjonærene er 90.",
        (
            "Aksjeklasse 01: antall aksjer (100) ganger pålydende (300) gir 30000.00 kr, "
            "men aksjekapitalen er 25000.00 kr."
        ),
        "Ved likvidasjon av selskapet må utgående aksjekapital og aksjer være 0.",
        (
            "Aksjonæren «Ada Lovelace» mangler fødselsnummer eller D-nummer. "
            "Skatteetaten krever 11 siffer for norske personlige aksjonærer."
        ),
        "Aksjonæren «Ada Lovelace» har et ugyldig fødselsnummer eller D-nummer.",
        (
            "Aksjonæren «HoldCo AS» mangler organisasjonsnummer. "
            "Skatteetaten krever 9 siffer for norske selskaper."
        ),
        "Aksjonæren «HoldCo AS» har et ugyldig organisasjonsnummer.",
        (
            "Aksjonæren «Foreign Co» har en ugyldig utenlandsk ID "
            "(må være UTL etterfulgt av 9 siffer)."
        ),
        "En utenlandsk aksjonær uten UTL-ID må ha navn og landkode.",
        (
            "Utenlandsk aksjonær «Foreign Co» mangler gyldig landkode "
            "(to bokstaver, for eksempel SE eller US)."
        ),
        (
            "Overdragelsen 2026-04-01 har 50 aksjer inn og 40 aksjer ut. "
            "Kjøpt og solgt antall må være likt."
        ),
        (
            "Overdragelsen 2026-04-01 har både fødselsnummer og org.nr. på motparten. "
            "Fyll bare ut ett av feltene."
        ),
        "Overdragelsen 2026-04-01 (ES) krever fødselsnummer på avgiver/mottaker.",
        (
            "Overdragelsen 2026-04-01 (GK) krever enten fødselsnummer eller org.nr. "
            "på avgiver/mottaker."
        ),
        "Utbyttet 2026-05-01 må ha et beløp større enn 0.",
        (
            "Utbyttet 2026-05-01 har samlet beløp 50000.00 kr, "
            "men summen fordelt på aksjonærene er 40000.00 kr."
        ),
        (
            "Utbyttet 2026-05-01 har utbetalt beløp uten antall aksjer på aksjonærlinjen. "
            "Skatteetaten krever antall aksjer som utbyttet gjelder."
        ),
        (
            "Utbyttet 2026-05-01 mangler kildeskatt i kroner, prosent eller landkode. "
            "Enten fylles alle tre ut, eller ingen."
        ),
        "Hendelsen 2026-02-01 har 100 nye aksjer, men 50 fordelt på aksjonærene.",
        "Hendelsen 2026-03-01 har 100 nyutstedte aksjer, men 50 fordelt på aksjonærene.",
        "Hendelsen 2026-03-01 har 100 slettede aksjer, men 50 fordelt på aksjonærene.",
        (
            "Hendelsen 2026-03-01 mangler overdragende selskaps pålydende per aksje "
            "(påkrevd i post 24 når org.nr. er oppgitt)."
        ),
        (
            "Ved trekantfusjon/-fisjon (2026-03-01) skal aksjeklasse, ISIN, antall og pålydende "
            "på vederlagsaksjer bare fylles ut for overtakende morselskap, ikke begge selskaper."
        ),
        "Hendelsen 2026-03-01 mangler pålydende per vederlagsaksje i overtakende morselskap.",
        "Hendelsen 2026-03-01 mangler pålydende per vederlagsaksje i overtakende selskap.",
        "Utfisjoneringen 2026-03-01 må ha en nedsettelse av aksjekapital større enn 0.",
        (
            "Ved trekantfisjon (2026-03-01) kan ISIN, aksjeklasse, vederlagsaksjer og pålydende "
            "bare fylles ut for overtakende morselskap."
        ),
        (
            "Hendelsen 2026-03-01 har vederlagsaksjer i morselskapet uten pålydende "
            "per vederlagsaksje."
        ),
        "Hendelsen 2026-03-01 har vederlagsaksjer uten pålydende per vederlagsaksje.",
        (
            "Utfisjoneringen 2026-03-01 har nedsettelse 10000.00 kr, "
            "men summen på aksjonærlinjene er 5000.00 kr."
        ),
        (
            "Post 30 på aksjonærnivå (2026-03-01) krever overtakende selskaps "
            "(eller morselskaps) org.nr."
        ),
        "Aksjeklasseendringen 2026-03-01 har 100 aksjer, men 50 fordelt på aksjonærene.",
        "Tilbakebetalingen av innbetalt kapital 2026-03-01 må ha et beløp større enn 0.",
        (
            "Tilbakebetalingen 2026-03-01 har samlet beløp 10000.00 kr, "
            "men summen på aksjonærene er 8000.00 kr."
        ),
        "Hendelsen 2026-03-01 mangler overdragende selskaps org.nr.",
        "Hendelsen 2026-03-01 mangler overtakende selskaps org.nr.",
        "Hendelsen 2026-03-01 mangler overtakende morselskaps org.nr.",
        "Hendelsen 2026-03-01 har ugyldig overdragende selskaps org.nr. (123).",
        (
            "Hendelsen 2026-03-01 har ugyldig overtakende selskaps org.nr. "
            "(konsernfusjon/-fisjon) (123)."
        ),
        "Hendelsen 2026-03-01 har ugyldig overtakende selskaps org.nr. (123).",
        "Hendelsen 2026-03-01 har ugyldig overtakende morselskaps org.nr. (123).",
        "Hendelsen 2026-03-01 har ugyldig aksjeklassekode (99) for overdragende selskap.",
        "Hendelsen 2026-03-01 har ugyldig aksjeklassekode (99) for overtakende morselskap.",
        "Hendelsen 2026-03-01 har ugyldig aksjeklassekode (99) for overtakende selskap.",
        (
            "Hendelsen 2026-03-01 har ugyldig aksjeklassekode (99) for "
            "sammenslåing/deling eller korrigering av aksjeklasse."
        ),
        (
            "Hendelsen 2026-03-01 har ugyldig ISIN (BAD) for overdragende selskap. "
            "Skatteetaten krever formatet NO etterfulgt av 10 siffer."
        ),
        (
            "Hendelsen 2026-03-01 har ugyldig ISIN (BAD) for overtakende morselskap. "
            "Skatteetaten krever formatet NO etterfulgt av 10 siffer."
        ),
        (
            "Hendelsen 2026-03-01 har ugyldig ISIN (BAD) for overtakende selskap. "
            "Skatteetaten krever formatet NO etterfulgt av 10 siffer."
        ),
        (
            "Hendelsen 2026-03-01 har ugyldig ISIN (BAD) for "
            "sammenslåing/deling eller korrigering av aksjeklasse. "
            "Skatteetaten krever formatet NO etterfulgt av 10 siffer."
        ),
        "Hendelsen 2026-03-01 mangler aksjeklasse (01 til 13) eller ISIN for overdragende selskap.",
        (
            "Hendelsen 2026-03-01 mangler aksjeklasse (01 til 13) eller ISIN "
            "for overtakende morselskap."
        ),
        "Hendelsen 2026-03-01 mangler aksjeklasse (01 til 13) eller ISIN for overtakende selskap.",
        (
            "Hendelsen 2026-03-01 mangler aksjeklasse (01 til 13) eller ISIN for "
            "sammenslåing/deling eller korrigering av aksjeklasse."
        ),
    ]

    for nb_msg in samples:
        en_msg = localize_text(nb_msg, language="en")
        assert en_msg != nb_msg, f"Missing English translation for: {nb_msg!r}"
        lowered = en_msg.lower()
        for marker in _NORWEGIAN_LEAK_MARKERS:
            assert marker not in lowered, (
                f"Norwegian leak {marker!r} in translation of {nb_msg!r}: {en_msg!r}"
            )
        # Norwegian mode stays byte-identical.
        assert localize_text(nb_msg, language="nb") == nb_msg

    # Verify domain error messages translate too.
    assert (
        translate_error_detail(
            "duplicate_share_class", "aksjeklasse 01 finnes allerede i selskapet", language="en"
        )
        == "Share class 01 already exists in this company."
    )
    assert (
        translate_error_detail(
            "invalid_aksjonaer_data", "fødselsnummeret har feil kontrollsiffer", language="en"
        )
        == "The national ID (fødselsnummer) has an invalid check digit."
    )
