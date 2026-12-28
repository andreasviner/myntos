"""Per-route request payloads for ``test_sibling_company_boundary.py``."""

from __future__ import annotations

from typing import Any

from myntos.core.clock import utc_now

THIS_YEAR = utc_now().year
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"

_CARD_CSV = (
    "Kjøpsdato;Brukersted;Spesifikasjon;Utenlandsk beløp;Valuta;Beløp NOK\n"
    f"14.03.{THIS_YEAR};Elkjøp;Kontorutstyr;;NOK;499,00\n"
).encode()

_AUTOPASS_CSV = (
    "Passeringstidspunkt;Bomstasjon;Operatør;Beløp NOK\n"
    f"14.03.{THIS_YEAR} 08:15;Oslo Bomring;Fremtind;45,50\n"
).encode()

_PAIN002_XML = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.002.001.03">'
    b"<CstmrPmtStsRpt>"
    b"<GrpHdr><MsgId>PSR-BOUNDARY-1</MsgId><CreDtTm>2026-03-25T10:00:00Z</CreDtTm></GrpHdr>"
    b"<OrgnlGrpInfAndSts>"
    b"<OrgnlMsgId>BATCH-BOUNDARY</OrgnlMsgId>"
    b"<OrgnlMsgNmId>pain.001.001.03</OrgnlMsgNmId>"
    b"<GrpSts>ACCP</GrpSts>"
    b"</OrgnlGrpInfAndSts>"
    b"</CstmrPmtStsRpt></Document>"
)

# --- What each route needs before it will look the id up ------------------------------
#
# The cross-account file sends an empty body to every route and still gets its
# 404, because ``get_company_context`` refuses a company the caller is not in
# before FastAPI ever reads the payload. Here that dependency *succeeds*, because
# both companies are the caller's, so an empty body reaches validation and comes back
# 422, and a 422 proves nothing at all: the lookup this file is about never ran.
#
# So the writes carry a payload valid enough to get past validation and reach
# the service call. Keyed by the route itself and checked for completeness
# below, so a new sub-resource route fails here with an instruction rather than
# being quietly exercised with a body it rejects.

_CASHFLOW_BODY: dict[str, Any] = {
    "type_code": "varekjop",
    "occurred_on": f"{THIS_YEAR}-03-14",
    "gross_amount": "990.00",
    "description": "Rettet beløp",
}

# A composite correction any business may post: a sale less a bank fee. Valid
# for the voucher's owner, so the only thing that can refuse it for the sibling
# is the company filter on the voucher it reverses.
_COMPOSITE_BODY: dict[str, Any] = {
    "occurred_on": f"{THIS_YEAR}-03-14",
    "description": "Rettet oppgjør",
    "lines": [
        {"type_code": "salg_hoy_sats", "gross_amount": "1250.00"},
        {"type_code": "bankgebyr", "gross_amount": "25.00"},
    ],
}

_FAKTURA_BODY: dict[str, Any] = {
    "buyer_name": "Kunde AS",
    "lines": [
        {
            "description": "Rådgivning",
            "quantity": "1",
            "unit_price": "1000.00",
            "tax_code": "3",
        }
    ],
}

_PARTY_BODY: dict[str, Any] = {"name": "Rettet Navn AS"}

# A rename and nothing else. Not the account number: a valid one would have to
# be a number neither company already holds, and the duplicate check would then
# be what answered rather than the company filter this file is about.
_BANK_ACCOUNT_BODY: dict[str, Any] = {"label": "Rettet navn"}

# A balanced manual voucher, so the correction gets past its own review and as
# far as looking the original up.
_MANUAL_BODY: dict[str, Any] = {
    "occurred_on": "2026-03-31",
    "description": "Periodisering",
    "explanation": "Husleie for april betalt i mars.",
    "lines": [
        {"account_number": "1700", "debit": "1000.00"},
        {"account_number": "6300", "credit": "1000.00"},
    ],
}

_COMPANIES = "/api/v1/companies/{company_id}"

REQUESTS: dict[tuple[str, str], dict[str, Any]] = {
    ("POST", f"{_COMPANIES}/ansatt/vakter/{{shift_id}}/ta"): {},
    ("POST", f"{_COMPANIES}/ansatt/vakter/{{shift_id}}/bytte"): {
        "json": {"reason": "Ønsker å bytte vakt"}
    },
    ("DELETE", f"{_COMPANIES}/ansatt/fravaer/{{absence_id}}"): {},
    ("DELETE", f"{_COMPANIES}/ansatt/utlegg/{{claim_id}}"): {},
    ("POST", f"{_COMPANIES}/ansatt/utlegg/{{claim_id}}/vedlegg"): {
        "files": {"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")}
    },
    ("PUT", f"{_COMPANIES}/cashflow/{{voucher_id}}"): {"json": _CASHFLOW_BODY},
    ("GET", f"{_COMPANIES}/bilag/{{voucher_id}}"): {},
    ("PUT", f"{_COMPANIES}/cashflow/sammensatt/{{voucher_id}}"): {"json": _COMPOSITE_BODY},
    ("POST", f"{_COMPANIES}/cashflow/{{voucher_id}}/dokument"): {
        "files": {"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")}
    },
    ("POST", f"{_COMPANIES}/cashflow/{{voucher_id}}/reversal"): {},
    # The factory's voucher is a payment, which the manual-voucher routes do not
    # know either; test_manuelt_bilag.py smuggles a sibling's real manual voucher.
    ("GET", f"{_COMPANIES}/manuelt-bilag/{{voucher_id}}"): {},
    ("PUT", f"{_COMPANIES}/manuelt-bilag/{{voucher_id}}"): {"json": _MANUAL_BODY},
    ("POST", f"{_COMPANIES}/manuelt-bilag/{{voucher_id}}/reversering"): {
        "json": {"explanation": "Ført to ganger ved en feil."}
    },
    ("GET", f"{_COMPANIES}/periodisering/{{schedule_id}}"): {},
    ("POST", f"{_COMPANIES}/periodisering/{{schedule_id}}/bokfor"): {"json": {}},
    ("POST", f"{_COMPANIES}/periodisering/{{schedule_id}}/avbryt"): {
        "json": {"reason": "Avtale avsluttet."}
    },
    ("POST", f"{_COMPANIES}/periodisering/{{schedule_id}}/reverser"): {
        "json": {"explanation": "Periodiseringen ble opprettet på feil konto."}
    },
    ("GET", f"{_COMPANIES}/dokument/{{attachment_id}}"): {},
    ("POST", f"{_COMPANIES}/dokument/{{attachment_id}}/fjern"): {
        "json": {"reason": "Feil vedlegg"}
    },
    # The fixture attachment is a PDF, which has no thumbnail, so the owner gets
    # a 404 here too. The wall on this route is tested with a photograph in
    # test_bilag_images.py; this entry keeps the sibling check walking it.
    ("GET", f"{_COMPANIES}/dokument/{{attachment_id}}/miniatyr"): {},
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}"): {},
    ("PATCH", f"{_COMPANIES}/faktura/{{document_id}}"): {"json": _FAKTURA_BODY},
    ("DELETE", f"{_COMPANIES}/faktura/{{document_id}}"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/kopier"): {},
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/ehf"): {},
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/kontroll"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/kreditnota"): {
        "json": {"note": "Feil fakturert"}
    },
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/endre-dato/forhandsvis"): {
        "json": {"issue_date": f"{THIS_YEAR}-01-15"}
    },
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/endre-dato"): {
        "json": {"issue_date": f"{THIS_YEAR}-01-15"}
    },
    ("PATCH", f"{_COMPANIES}/faktura/{{document_id}}/forfallsdato"): {
        "json": {"due_date": f"{THIS_YEAR}-12-31"}
    },
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/pdf"): {},
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/pdf-med-vedlegg"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/utsted"): {},
    # A draft is no more sendable than a sibling's, but the lookup comes first;
    # the `access_point` fixture is what lets the send get as far as it.
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/send"): {},
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/forsendelse"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/forsendelse/oppdater"): {},
    # A payment the sibling's draft could never take either; the lookup comes
    # before the refusal of a draft, and the lookup is what is being tested.
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/innbetalinger"): {
        "json": {"paid_on": f"{THIS_YEAR}-01-02", "amount": "100.00"}
    },
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/innbetalinger/reverser"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/innbetalinger/{{voucher_id}}/reverser"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/refusjon"): {
        "json": {"refunded_on": f"{THIS_YEAR}-01-02", "amount": "100.00"}
    },
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/purringer"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/purringer/forhandsvis"): {
        "json": {"kind": "betalingspaminnelse"}
    },
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/purringer"): {
        "json": {"kind": "betalingspaminnelse"}
    },
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/purringer/{{reminder_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/tapsfor"): {
        "json": {"reclaim_vat": True, "reason": "Konkurs"}
    },
    ("GET", f"{_COMPANIES}/produkter/{{product_id}}"): {},
    ("PATCH", f"{_COMPANIES}/produkter/{{product_id}}"): {"json": {"name": "Rettet produkt"}},
    ("DELETE", f"{_COMPANIES}/produkter/{{product_id}}"): {},
    ("GET", f"{_COMPANIES}/tilbud/{{quote_id}}"): {},
    ("PATCH", f"{_COMPANIES}/tilbud/{{quote_id}}"): {"json": {"intro_text": "Endret tekst"}},
    ("DELETE", f"{_COMPANIES}/tilbud/{{quote_id}}"): {},
    ("POST", f"{_COMPANIES}/tilbud/{{quote_id}}/status"): {"json": {"status": "sendt"}},
    ("POST", f"{_COMPANIES}/tilbud/{{quote_id}}/til-faktura"): {},
    ("GET", f"{_COMPANIES}/tilbud/{{quote_id}}/pdf"): {},
    ("GET", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/oversikt"): {},
    ("GET", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/medlemmer"): {},
    ("PUT", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/medlemmer"): {
        "json": {"restrict_members": False, "user_ids": []}
    },
    ("DELETE", f"{_COMPANIES}/timer/aktiviteter/{{preset_id}}"): {},
    ("PATCH", f"{_COMPANIES}/timelister/meg/registreringer/{{entry_id}}"): {
        "json": {"hours": "2.00"}
    },
    ("DELETE", f"{_COMPANIES}/timelister/meg/registreringer/{{entry_id}}"): {},
    ("PATCH", f"{_COMPANIES}/timer/prosjekter/{{project_id}}"): {
        "json": {"name": "Rettet prosjekt"}
    },
    ("DELETE", f"{_COMPANIES}/timer/prosjekter/{{project_id}}"): {},
    ("POST", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/fakturer"): {"json": {}},
    ("PATCH", f"{_COMPANIES}/timer/registreringer/{{entry_id}}"): {"json": {"hours": "2.00"}},
    ("DELETE", f"{_COMPANIES}/timer/registreringer/{{entry_id}}"): {},
    ("DELETE", f"{_COMPANIES}/timer/viderefakturering/{{expense_id}}"): {},
    ("PATCH", f"{_COMPANIES}/webhooks/{{webhook_id}}"): {"json": {"name": "Rettet webhook"}},
    ("DELETE", f"{_COMPANIES}/webhooks/{{webhook_id}}"): {},
    ("POST", f"{_COMPANIES}/webhooks/{{webhook_id}}/roter"): {},
    ("POST", f"{_COMPANIES}/webhooks/{{webhook_id}}/test"): {},
    ("GET", f"{_COMPANIES}/webhooks/{{webhook_id}}/leveringer"): {},
    ("POST", f"{_COMPANIES}/webhooks/{{webhook_id}}/leveringer/{{delivery_id}}/send-pa-nytt"): {},
    ("GET", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}/forhandsvis"): {},
    ("GET", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}/forhandsvis-pdf"): {},
    ("GET", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}/historikk"): {},
    ("PATCH", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}"): {
        "json": {"title": "Rettet abonnement"}
    },
    ("PUT", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}/automatisering"): {
        "json": {"automation_mode": "auto_utkast", "delivery_channel": "auto"}
    },
    ("DELETE", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}"): {},
    ("POST", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}/generer"): {},
    ("POST", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}/kjor"): {},
    ("GET", f"{_COMPANIES}/parties/{{party_pk}}"): {},
    ("PATCH", f"{_COMPANIES}/parties/{{party_pk}}"): {"json": _PARTY_BODY},
    ("PATCH", f"{_COMPANIES}/bankkontoer/{{bank_account_id}}"): {"json": _BANK_ACCOUNT_BODY},
    ("DELETE", f"{_COMPANIES}/bankkontoer/{{bank_account_id}}"): {},
    ("DELETE", f"{_COMPANIES}/invitations/{{invitation_id}}"): {},
    ("DELETE", f"{_COMPANIES}/agent-keys/{{key_id}}"): {},
    ("PUT", f"{_COMPANIES}/agent-keys/{{key_id}}/psd2"): {"json": {"allowed": False}},
    ("PUT", f"{_COMPANIES}/agent-keys/{{key_id}}/mottak-epost"): {"json": {"allowed": False}},
    ("DELETE", f"{_COMPANIES}/integrasjonsnokler/{{key_id}}"): {},
    ("GET", f"{_COMPANIES}/godkjenninger/{{approval_id}}"): {},
    ("DELETE", f"{_COMPANIES}/godkjenninger/{{approval_id}}"): {},
    ("GET", f"{_COMPANIES}/godkjenninger/{{approval_id}}/fil"): {"params": {"id": 1}},
    ("POST", f"{_COMPANIES}/godkjenninger/{{approval_id}}/godkjenn"): {"json": {"files": []}},
    ("POST", f"{_COMPANIES}/godkjenninger/{{approval_id}}/avvis"): {"json": {}},
    ("POST", f"{_COMPANIES}/godkjenninger/{{approval_id}}/vedlegg"): {
        "files": {"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")}
    },
    ("POST", f"{_COMPANIES}/invitations/{{invitation_id}}/send-again"): {},
    ("PATCH", f"{_COMPANIES}/members/{{user_id}}"): {"json": {"role": "viewer"}},
    ("DELETE", f"{_COMPANIES}/members/{{user_id}}"): {},
    ("GET", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}"): {},
    ("GET", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}/melding.xml"): {},
    ("GET", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}/dokument"): {
        "params": {"type": "kvittering"}
    },
    # The figure the sibling's filing carries, confirmed: a body the route would
    # accept from the filing's owner, so the only thing left to refuse it is
    # the company filter on the lookup.
    ("POST", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}/send"): {
        "json": {"fastsatt_merverdiavgift": "1250.00", "bekreftet": True}
    },
    ("POST", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}/tilbakemelding"): {},
    ("POST", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}/angre"): {},
    ("GET", f"{_COMPANIES}/skattemelding/innsendinger/{{filing_id}}"): {},
    ("GET", f"{_COMPANIES}/skattemelding/innsendinger/{{filing_id}}/dokument"): {
        "params": {"type": "naeringsspesifikasjon"}
    },
    # The sibling filing's own figure, confirmed, as on the MVA side.
    ("POST", f"{_COMPANIES}/skattemelding/innsendinger/{{filing_id}}/send"): {
        "json": {"skattemessig_resultat": "381000.00", "bekreftet": True}
    },
    ("POST", f"{_COMPANIES}/skattemelding/innsendinger/{{filing_id}}/tilbakemelding"): {},
    ("GET", f"{_COMPANIES}/bank/kontoutskrifter/{{statement_id}}/fil"): {},
    # Any voucher id in the body: the line is looked up first, through the
    # company, and that lookup is the thing being refused.
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/avstemming"): {"json": {"voucher_id": 1}},
    ("DELETE", f"{_COMPANIES}/bank/linjer/{{line_id}}/avstemming"): {},
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/bilag"): {
        "json": {"type_code": "bankgebyr", "description": "Kontohold"}
    },
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/bilag-med-vedlegg"): {
        "data": {"type_code": "bankgebyr", "description": "Kontohold"},
        "files": [("files", ("kvittering.pdf", PDF_BYTES, "application/pdf"))],
    },
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/ehf/{{incoming_id}}"): {
        "json": {"type_code": "varekjop", "description": "Kontorrekvisita"}
    },
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/mottak/{{mail_id}}"): {
        "json": {"type_code": "varekjop", "description": "Kontorrekvisita"}
    },
    # Two ids and no body. Your own line is the 49-krone fee, which could
    # never pay an invoice: both ids are looked up before either is judged,
    # so the sibling's invoice is still the 404.
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/faktura/{{document_id}}"): {},
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/leverandorfaktura/{{supplier_invoice_id}}"): {},
    ("PATCH", f"{_COMPANIES}/bank/regler/{{rule_id}}"): {"json": {"name": "Rettet regel"}},
    ("DELETE", f"{_COMPANIES}/bank/regler/{{rule_id}}"): {},
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/bokfor-regel"): {"json": {}},
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/flere-fakturaer"): {
        "json": {"allocations": [{"document_id": 1, "amount": "49.00"}]}
    },
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/flere-bilag"): {
        "json": {"voucher_ids": [1, 2]}
    },
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/sammensatt"): {
        "json": {
            "description": "Oppgjør",
            "lines": [
                {"type_code": "bankgebyr", "gross_amount": "25.00"},
                {"type_code": "bankgebyr", "gross_amount": "24.00"},
            ],
        }
    },
    ("GET", f"{_COMPANIES}/leverandorfakturaer/{{supplier_invoice_id}}"): {},
    ("POST", f"{_COMPANIES}/leverandorfakturaer/{{supplier_invoice_id}}/dokument"): {
        "files": {"file": ("faktura.pdf", PDF_BYTES, "application/pdf")}
    },
    ("POST", f"{_COMPANIES}/leverandorfakturaer/{{supplier_invoice_id}}/betalinger"): {
        "json": {"paid_on": f"{THIS_YEAR}-01-02", "amount": "100.00"}
    },
    ("POST", f"{_COMPANIES}/leverandorfakturaer/{{supplier_invoice_id}}/reversering"): {},
    ("GET", f"{_COMPANIES}/leverandorfakturaer/{{credit_note_id}}/avregninger"): {},
    ("POST", f"{_COMPANIES}/leverandorfakturaer/{{credit_note_id}}/avregn"): {
        "json": {"supplier_invoice_id": 1}
    },
    ("POST", f"{_COMPANIES}/leverandorfakturaer/avregninger/{{application_id}}/reversering"): {
        "json": {"reason": "Feilført kreditnotaavregning"}
    },
    ("PATCH", f"{_COMPANIES}/kontoplan/{{account_id}}"): {"json": {"description": "Rettet"}},
    ("DELETE", f"{_COMPANIES}/kontoplan/{{account_id}}"): {},
    # A pair that is in the published list, for a year both companies have, so
    # the grouping check passes and only the company filter can refuse it.
    ("PUT", f"{_COMPANIES}/kontoplan/{{account_id}}/gruppering"): {
        "json": {
            "year": THIS_YEAR,
            "grouping_category": "annenDriftskostnad",
            "grouping_code": "6350",
        }
    },
    ("POST", f"{_COMPANIES}/mva/spesifikasjoner/{{adjustment_id}}/reversering"): {},
    ("POST", f"{_COMPANIES}/mva/omsetning-kode6/{{reclassification_id}}/reversering"): {},
    ("POST", f"{_COMPANIES}/mva/terminflytting/{{transfer_id}}/reversering"): {},
    (
        "POST",
        f"{_COMPANIES}/mva/registrering/tilbakegaaende/{{retroactive_id}}/reversering",
    ): {},
    ("PATCH", f"{_COMPANIES}/dimensjoner/{{dimension_id}}"): {"json": {"description": "Rettet"}},
    ("DELETE", f"{_COMPANIES}/dimensjoner/{{dimension_id}}"): {},
    # A code neither company has, so the duplicate check cannot be what answers.
    ("POST", f"{_COMPANIES}/dimensjoner/{{dimension_id}}/verdier"): {
        "json": {"value": "99", "description": "Ny verdi"}
    },
    ("GET", f"{_COMPANIES}/dimensjoner/{{dimension_id}}/resultat"): {},
    ("PATCH", f"{_COMPANIES}/dimensjonsverdier/{{dimension_value_id}}"): {
        "json": {"description": "Rettet"}
    },
    ("DELETE", f"{_COMPANIES}/dimensjonsverdier/{{dimension_value_id}}"): {},
    ("GET", f"{_COMPANIES}/saft/innlesing/{{import_id}}"): {},
    ("DELETE", f"{_COMPANIES}/saft/innlesing/{{import_id}}"): {},
    ("PUT", f"{_COMPANIES}/saft/innlesing/{{import_id}}/kontokobling"): {"json": {"mappings": []}},
    ("POST", f"{_COMPANIES}/saft/innlesing/{{import_id}}/foring"): {},
    ("GET", f"{_COMPANIES}/saft/vedlegg/{{import_id}}"): {},
    ("DELETE", f"{_COMPANIES}/saft/vedlegg/{{import_id}}"): {},
    ("POST", f"{_COMPANIES}/saft/vedlegg/{{import_id}}/arkivering"): {},
    ("GET", f"{_COMPANIES}/saft/dokumenter/{{document_id}}"): {},
    ("PATCH", f"{_COMPANIES}/anlegg/{{asset_id}}"): {"json": {"description": "Rettet"}},
    ("DELETE", f"{_COMPANIES}/anlegg/{{asset_id}}"): {},
    ("POST", f"{_COMPANIES}/anlegg/{{asset_id}}/avgang"): {
        "json": {"disposed_on": f"{THIS_YEAR}-06-01", "proceeds": "10000.00"}
    },
    ("DELETE", f"{_COMPANIES}/anlegg/{{asset_id}}/avgang"): {},
    ("POST", f"{_COMPANIES}/anlegg/regnskapsmessig/{{event_id}}/reverser"): {
        "json": {"reason": "Feilføring"}
    },
    ("POST", f"{_COMPANIES}/anlegg/{{asset_id}}/nedskrivning"): {
        "json": {
            "event_date": f"{THIS_YEAR}-04-01",
            "amount": "1000.00",
            "reason": "Varig verdifall",
        }
    },
    ("POST", f"{_COMPANIES}/anlegg/{{asset_id}}/nedskrivning/{{event_id}}/reverser"): {
        "json": {"reason": "Reverseres"}
    },
    ("GET", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}"): {},
    ("GET", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/ehf"): {},
    ("GET", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/pdf"): {},
    ("GET", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/vedlegg/{{index}}"): {},
    ("POST", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/bokfor"): {
        "json": {"type_code": "varekjop"}
    },
    ("POST", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/avvis"): {},
    ("POST", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/gjenapne"): {},
    ("POST", f"{_COMPANIES}/peppol/sendinger/{{transmission_id}}/avklar"): {
        "json": {"outcome": "failed"}
    },
    ("GET", f"{_COMPANIES}/mottak/epost/{{mail_id}}"): {},
    ("GET", f"{_COMPANIES}/mottak/epost/{{mail_id}}/fil"): {},
    ("GET", f"{_COMPANIES}/mottak/epost/{{mail_id}}/eml"): {},
    ("POST", f"{_COMPANIES}/mottak/epost/{{mail_id}}/bokfor"): {
        "json": {
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-14",
            "gross_amount": "1250.00",
        }
    },
    ("POST", f"{_COMPANIES}/mottak/epost/{{mail_id}}/avvis"): {},
    ("POST", f"{_COMPANIES}/mottak/epost/{{mail_id}}/gjenapne"): {},
    ("PATCH", f"{_COMPANIES}/aksjonaer/aksjeklasser/{{share_class_id}}"): {
        "json": {"name": "Endret klasse"}
    },
    ("DELETE", f"{_COMPANIES}/aksjonaer/aksjeklasser/{{share_class_id}}"): {},
    ("PATCH", f"{_COMPANIES}/aksjonaer/aksjonaerer/{{shareholder_id}}"): {
        "json": {"name": "Endret navn"}
    },
    ("DELETE", f"{_COMPANIES}/aksjonaer/aksjonaerer/{{shareholder_id}}"): {},
    ("DELETE", f"{_COMPANIES}/aksjonaer/hendelser/{{event_id}}"): {},
    ("GET", f"{_COMPANIES}/aksjonaer/innsendinger/{{aksjonaer_filing_id}}"): {},
    ("GET", f"{_COMPANIES}/aksjonaer/innsendinger/{{aksjonaer_filing_id}}/dokument"): {
        "params": {"type": "hovedskjema"}
    },
    ("POST", f"{_COMPANIES}/aarsregnskap/innsendinger/{{aarsregnskap_filing_id}}/signer"): {
        "json": {"bekreftet": True}
    },
    ("POST", f"{_COMPANIES}/aarsregnskap/innsendinger/{{aarsregnskap_filing_id}}/status"): {},
    ("GET", f"{_COMPANIES}/aarsregnskap/innsendinger/{{aarsregnskap_filing_id}}/dokument"): {
        "params": {"type": "hovedskjema"}
    },
    ("GET", f"{_COMPANIES}/altinn/dialoger/{{dialog_id}}"): {},
    ("GET", f"{_COMPANIES}/reise/{{claim_id}}"): {},
    ("PATCH", f"{_COMPANIES}/reise/{{claim_id}}"): {"json": {"title": "Endret tittel"}},
    ("DELETE", f"{_COMPANIES}/reise/{{claim_id}}"): {},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/godkjenn"): {},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/bokfor"): {"json": {}},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/utbetal"): {"json": {}},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/reverser"): {
        "json": {"explanation": "Reverseres fordi beløpet ble ført feil."}
    },
    ("GET", f"{_COMPANIES}/reise/{{claim_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/vedlegg"): {
        "files": {"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")}
    },
    ("GET", f"{_COMPANIES}/lonn/ansatte/{{employee_id}}"): {},
    ("PATCH", f"{_COMPANIES}/lonn/ansatte/{{employee_id}}"): {"json": {"full_name": "Rettet Navn"}},
    ("PUT", f"{_COMPANIES}/lonn/ansatte/{{employee_id}}/skattekort"): {
        "json": {"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"}
    },
    ("POST", f"{_COMPANIES}/lonn/ansatte/{{employee_id}}/arbeidsforhold"): {
        "json": {"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "50000.00"}
    },
    ("PATCH", f"{_COMPANIES}/lonn/arbeidsforhold/{{employment_id}}"): {
        "json": {"monthly_salary": "55000.00"}
    },
    ("GET", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}"): {},
    ("PATCH", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}"): {"json": {"overrides": []}},
    ("DELETE", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}"): {},
    ("POST", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}/bokfor"): {},
    ("POST", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}/reverser"): {
        "json": {"reason": "Feil beregning i lønnskjøring"}
    },
    ("POST", f"{_COMPANIES}/lonn/feriepenger-justering/{{transaction_pk}}/reverser"): {
        "json": {"reason": "Feil feriepengesats"}
    },
    ("GET", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}/lonnsslipp/{{payroll_line_id}}/pdf"): (
        {}
    ),
    ("GET", f"{_COMPANIES}/amelding/innsendinger/{{amelding_id}}"): {},
    ("POST", f"{_COMPANIES}/amelding/innsendinger/{{amelding_id}}/oppdater"): {},
    ("POST", f"{_COMPANIES}/amelding/innsendinger/{{amelding_id}}/angre"): {},
    ("GET", f"{_COMPANIES}/amelding/innsendinger/{{amelding_id}}/xml"): {},
    ("GET", f"{_COMPANIES}/amelding/sammenstilling/{{employee_id}}/pdf"): {
        "params": {"year": THIS_YEAR}
    },
    ("PATCH", f"{_COMPANIES}/attestering/regler/{{attestering_rule_id}}"): {
        "json": {"name": "Rettet attesteringsregel"}
    },
    ("DELETE", f"{_COMPANIES}/attestering/regler/{{attestering_rule_id}}"): {},
    ("GET", f"{_COMPANIES}/attestering/foresporsler/{{attestering_request_id}}"): {},
    ("POST", f"{_COMPANIES}/attestering/foresporsler/{{attestering_request_id}}/godkjenn"): {
        "json": {"comment": "Ser fint ut"}
    },
    ("POST", f"{_COMPANIES}/attestering/foresporsler/{{attestering_request_id}}/avvis"): {
        "json": {"comment": "Mangler vedlegg"}
    },
    ("POST", f"{_COMPANIES}/attestering/foresporsler/{{attestering_request_id}}/trekk"): {},
    ("GET", f"{_COMPANIES}/laan/{{loan_id}}"): {},
    ("PATCH", f"{_COMPANIES}/laan/{{loan_id}}"): {"json": {"name": "Endret navn"}},
    ("DELETE", f"{_COMPANIES}/laan/{{loan_id}}"): {},
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/reverser-og-slett"): {
        "json": {"explanation": "Lånet ble registrert med feil datoer og skal slettes."}
    },
    ("GET", f"{_COMPANIES}/laan/{{loan_id}}/plan"): {},
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/utbetaling"): {
        "json": {"event_date": f"{THIS_YEAR}-01-15"}
    },
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/utvidelse"): {
        "json": {
            "event_date": f"{THIS_YEAR}-02-01",
            "amount": "25000.00",
        }
    },
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/termin"): {
        "json": {
            "event_date": f"{THIS_YEAR}-02-15",
            "principal_amount": "4500.00",
            "interest_amount": "550.00",
            "fee_amount": "50.00",
        }
    },
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/renter"): {
        "json": {
            "event_date": f"{THIS_YEAR}-02-20",
            "interest_amount": "550.00",
            "fee_amount": "0.00",
            "settlement_mode": "bank",
        }
    },
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/hendelser/{{loan_event_id}}/reverser"): {
        "json": {"explanation": "Reverseres fordi terminen ble ført feil."}
    },
    ("GET", f"{_COMPANIES}/utbytte/{{dividend_id}}"): {},
    ("DELETE", f"{_COMPANIES}/utbytte/{{dividend_id}}"): {},
    ("POST", f"{_COMPANIES}/utbytte/{{dividend_id}}/avsett"): {
        "json": {"posting_date": f"{THIS_YEAR}-05-15"}
    },
    ("POST", f"{_COMPANIES}/utbytte/{{dividend_id}}/utbetal"): {
        "json": {"paid_on": f"{THIS_YEAR}-06-01", "amount": "10000.00"}
    },
    ("POST", f"{_COMPANIES}/utbytte/{{dividend_id}}/reverser"): {
        "json": {"explanation": "Utbyttevedtaket ble omgjort av generalforsamlingen."}
    },
    (
        "POST",
        f"{_COMPANIES}/utbytte/{{dividend_id}}/utbetalinger/{{dividend_payout_id}}/reverser",
    ): {"json": {"explanation": "Utbetalingen ble ført med feil beløp."}},
    ("POST", f"{_COMPANIES}/leverandorfaktura/forskudd/{{prepayment_id}}/avregn"): {
        "json": {
            "supplier_invoice_id": 1,
            "amount": "100.00",
            "applied_date": f"{THIS_YEAR}-03-15",
        }
    },
    (
        "POST",
        f"{_COMPANIES}/leverandorfaktura/forskudd/{{prepayment_id}}/avregninger/{{application_id}}/reverser",
    ): {"json": {"reason": "Feilført avregning mot faktura"}},
    ("POST", f"{_COMPANIES}/leverandorfaktura/forskudd/{{prepayment_id}}/reverser"): {
        "json": {"reason": "Feilført forskuddsbetaling til leverandør"}
    },
    ("POST", f"{_COMPANIES}/leverandorfaktura/valutavurdering/{{transaction_pk}}/reverser"): {
        "json": {"mode": "rett"}
    },
    ("POST", f"{_COMPANIES}/lonn/nav-refusjon/{{claim_id}}/utbetalt"): {
        "json": {"paid_date": f"{THIS_YEAR}-03-20"}
    },
    ("POST", f"{_COMPANIES}/lonn/nav-refusjon/{{claim_id}}/reverser"): {
        "json": {"reason": "Feilført NAV-refusjonskrav"}
    },
    ("PATCH", f"{_COMPANIES}/verdipapirer/{{security_id}}"): {"json": {"name": "Rettet aksje"}},
    ("DELETE", f"{_COMPANIES}/verdipapirer/{{security_id}}"): {},
    ("POST", f"{_COMPANIES}/verdipapirer/{{security_id}}/kjop"): {
        "json": {
            "event_date": f"{THIS_YEAR}-03-01",
            "quantity": "10",
            "gross_amount": "5000.00",
            "fee_amount": "49.00",
        }
    },
    ("POST", f"{_COMPANIES}/verdipapirer/{{security_id}}/salg"): {
        "json": {
            "event_date": f"{THIS_YEAR}-03-10",
            "quantity": "10",
            "gross_amount": "6000.00",
            "fee_amount": "39.00",
        }
    },
    ("POST", f"{_COMPANIES}/verdipapirer/{{security_id}}/utbytte"): {
        "json": {"event_date": f"{THIS_YEAR}-05-15", "gross_amount": "1200.00"}
    },
    ("POST", f"{_COMPANIES}/verdipapirer/{{security_id}}/verdiendring"): {
        "json": {"event_date": f"{THIS_YEAR}-12-31", "new_book_value": "45000.00"}
    },
    ("POST", f"{_COMPANIES}/verdipapirer/hendelser/{{event_id}}/reverser"): {
        "json": {"explanation": "Feilført verdipapirhendelse reverseres"}
    },
    ("POST", f"{_COMPANIES}/verdipapirer/overforinger/{{voucher_id}}/reverser"): {
        "json": {"explanation": "Feilført kontooverføring reverseres"}
    },
    ("PATCH", f"{_COMPANIES}/verdipapirer/formue/{{valuation_id}}"): {
        "json": {"formue_value": "1600000.00"}
    },
    ("DELETE", f"{_COMPANIES}/verdipapirer/formue/{{valuation_id}}"): {},
    ("DELETE", f"{_COMPANIES}/skattemelding/{{year}}/vedlegg/{{attachment_id}}"): {},
    ("GET", f"{_COMPANIES}/skattemelding/{{year}}/validering-jobb/{{job_id}}"): {},
    ("POST", f"{_COMPANIES}/skattemelding/{{year}}/validering-jobb/{{job_id}}/oppdater"): {},
    # Waves 5-9 routes:
    ("PATCH", f"{_COMPANIES}/autopost/regler/{{rule_id}}"): {"json": {"priority": 50}},
    ("DELETE", f"{_COMPANIES}/autopost/regler/{{rule_id}}"): {},
    ("PATCH", f"{_COMPANIES}/avtaler/kontrakter/{{contract_id}}"): {
        "json": {"title": "Rettet avtale"}
    },
    ("DELETE", f"{_COMPANIES}/avtaler/kontrakter/{{contract_id}}"): {},
    ("GET", f"{_COMPANIES}/dokumentarkiv/{{document_id}}"): {},
    ("GET", f"{_COMPANIES}/dokumentarkiv/{{document_id}}/fil"): {},
    ("PATCH", f"{_COMPANIES}/dokumentarkiv/{{document_id}}"): {"json": {"title": "Ny tittel"}},
    ("DELETE", f"{_COMPANIES}/dokumentarkiv/{{document_id}}"): {},
    ("DELETE", f"{_COMPANIES}/avtaler/sjekklister/{{checklist_id}}"): {},
    ("PATCH", f"{_COMPANIES}/avtaler/sjekklister/{{checklist_id}}/punkter/{{item_id}}"): {
        "json": {"result": "ok", "comment": "Kontrollert"}
    },
    ("POST", f"{_COMPANIES}/avtaler/sjekklister/{{checklist_id}}/signere"): {
        "json": {"signed_by_name": "Ola Nordmann"}
    },
    ("PATCH", f"{_COMPANIES}/avtaler/utleie/{{lease_id}}"): {
        "json": {"monthly_rent_nok": "16000.00"}
    },
    ("DELETE", f"{_COMPANIES}/avtaler/utleie/{{lease_id}}"): {},
    ("POST", f"{_COMPANIES}/avtaler/utleie/{{lease_id}}/kpi-justering"): {
        "json": {"new_cpi_index": "105.00"}
    },
    ("PATCH", f"{_COMPANIES}/betalinger/bankkonto/{{bank_account_id}}/hovedbokskonto"): {
        "json": {"ledger_account_number": "1920", "currency": "NOK"}
    },
    ("POST", f"{_COMPANIES}/betalinger/ocr/{{ocr_file_id}}/bokfor"): {"json": {}},
    ("GET", f"{_COMPANIES}/betalinger/remittering/{{batch_id}}"): {},
    ("GET", f"{_COMPANIES}/betalinger/remittering/{{batch_id}}/pain001.xml"): {},
    ("POST", f"{_COMPANIES}/betalinger/remittering/{{batch_id}}/eksporter-pain001"): {},
    ("POST", f"{_COMPANIES}/betalinger/remittering/{{batch_id}}/godkjenn"): {},
    ("POST", f"{_COMPANIES}/betalinger/remittering/{{batch_id}}/pain002"): {
        "files": {"file": ("pain002.xml", _PAIN002_XML, "application/xml")}
    },
    ("GET", f"{_COMPANIES}/betalinger/bankkobling/samtykke/{{consent_id}}"): {},
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/samtykke/{{consent_id}}/oppdater"): {},
    ("PATCH", f"{_COMPANIES}/betalinger/bankkobling/samtykke/{{consent_id}}/autosynk"): {
        "json": {"auto_sync_enabled": False}
    },
    ("DELETE", f"{_COMPANIES}/betalinger/bankkobling/samtykke/{{consent_id}}"): {},
    ("GET", f"{_COMPANIES}/betalinger/bankkobling/kontoer/{{connected_account_id}}/saldo"): {},
    (
        "POST",
        f"{_COMPANIES}/betalinger/bankkobling/kontoer/{{connected_account_id}}/saldo/oppdater",
    ): {},
    (
        "POST",
        f"{_COMPANIES}/betalinger/bankkobling/kontoer/{{connected_account_id}}/registrer-bankkonto",
    ): {"json": {}},
    (
        "GET",
        f"{_COMPANIES}/betalinger/bankkobling/kontoer/{{connected_account_id}}/transaksjoner/{{transaction_id}}/detaljer",
    ): {},
    (
        "POST",
        f"{_COMPANIES}/betalinger/bankkobling/kontoer/{{connected_account_id}}/transaksjoner/{{transaction_id}}/detaljer/oppdater",
    ): {},
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/kontoer/{{connected_account_id}}/synkroniser"): {
        "json": {}
    },
    ("GET", f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}"): {},
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/oppdater"): {},
    (
        "GET",
        f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/kvittering.pdf",
    ): {},
    (
        "POST",
        f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/arkiver-kvittering",
    ): {},
    (
        "POST",
        f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/oppdater-kurs",
    ): {},
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/avbryt"): {
        "json": {"callback_url": "https://myntos.no/betalinger/"}
    },
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/bokfor"): {
        "json": {}
    },
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/lonnskjoringer/{{payroll_run_id}}"): {
        "json": {}
    },
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/mva/{{filing_id}}"): {"json": {}},
    ("PATCH", f"{_COMPANIES}/byraa/aml/{{check_id}}"): {"json": {"risk_level": "middels"}},
    ("DELETE", f"{_COMPANIES}/byraa/aml/{{check_id}}"): {},
    ("PATCH", f"{_COMPANIES}/byraa/bilagskommentarer/{{comment_id}}"): {"json": {"resolved": True}},
    ("DELETE", f"{_COMPANIES}/byraa/bilagskommentarer/{{comment_id}}"): {},
    ("GET", f"{_COMPANIES}/byraa/oppdragsavtaler/{{letter_id}}/pdf"): {},
    ("PATCH", f"{_COMPANIES}/byraa/oppdragsavtaler/{{letter_id}}"): {
        "json": {"notes": "Oppdatert oppdragsavtale"}
    },
    ("DELETE", f"{_COMPANIES}/byraa/oppdragsavtaler/{{letter_id}}"): {},
    ("PATCH", f"{_COMPANIES}/byraa/sjekklister/{{checklist_id}}"): {
        "json": {"title": "Rettet sjekkliste"}
    },
    ("DELETE", f"{_COMPANIES}/byraa/sjekklister/{{checklist_id}}"): {},
    ("POST", f"{_COMPANIES}/byraa/sjekklister/{{checklist_id}}/punkter"): {
        "json": {"title": "Nytt kontrollpunkt"}
    },
    ("PATCH", f"{_COMPANIES}/byraa/sjekklister/{{checklist_id}}/punkter/{{item_id}}"): {
        "json": {"completed": True}
    },
    ("DELETE", f"{_COMPANIES}/byraa/sjekklister/{{checklist_id}}/punkter/{{item_id}}"): {},
    ("PATCH", f"{_COMPANIES}/crm/aktiviteter/{{activity_id}}"): {"json": {"completed": True}},
    ("DELETE", f"{_COMPANIES}/crm/aktiviteter/{{activity_id}}"): {},
    ("PATCH", f"{_COMPANIES}/crm/kontakter/{{contact_id}}"): {
        "json": {"role_title": "Daglig leder"}
    },
    ("DELETE", f"{_COMPANIES}/crm/kontakter/{{contact_id}}"): {},
    ("GET", f"{_COMPANIES}/crm/muligheter/{{deal_id}}"): {},
    ("PATCH", f"{_COMPANIES}/crm/muligheter/{{deal_id}}"): {"json": {"stage": "forhandling"}},
    ("DELETE", f"{_COMPANIES}/crm/muligheter/{{deal_id}}"): {},
    ("PATCH", f"{_COMPANIES}/firmakort/kort/{{card_id}}"): {"json": {"card_name": "Rettet kort"}},
    ("DELETE", f"{_COMPANIES}/firmakort/kort/{{card_id}}"): {},
    ("POST", f"{_COMPANIES}/firmakort/kort/{{card_id}}/importer"): {
        "files": {"file": ("kort.csv", _CARD_CSV, "text/csv")}
    },
    ("POST", f"{_COMPANIES}/firmakort/kort/{{card_id}}/oppgjor"): {
        "json": {"amount": "500.00", "settlement_date": f"{THIS_YEAR}-03-25"}
    },
    ("PATCH", f"{_COMPANIES}/firmakort/transaksjoner/{{tx_id}}"): {
        "json": {"receipt_missing": False}
    },
    ("POST", f"{_COMPANIES}/firmakort/transaksjoner/{{tx_id}}/avkoble"): {},
    ("POST", f"{_COMPANIES}/firmakort/transaksjoner/{{tx_id}}/bokfor"): {
        "json": {"expense_account": "6800", "tax_code": "1"}
    },
    ("POST", f"{_COMPANIES}/firmakort/transaksjoner/{{tx_id}}/match"): {"json": {"voucher_id": 1}},
    ("POST", f"{_COMPANIES}/firmakort/transaksjoner/{{tx_id}}/reverser"): {
        "json": {"explanation": "Reverseres fordi bilaget ble bokført feil."}
    },
    ("DELETE", f"{_COMPANIES}/forening/gaver/{{gift_id}}"): {},
    ("PATCH", f"{_COMPANIES}/forening/medlemmer/{{member_id}}"): {
        "json": {"tier_name": "Støttemedlem"}
    },
    ("DELETE", f"{_COMPANIES}/forening/medlemmer/{{member_id}}"): {},
    ("GET", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}"): {},
    ("PATCH", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}"): {"json": {"status": "klar"}},
    ("POST", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}/nav-inntekt"): {},
    ("POST", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}/oppdater-status"): {},
    ("GET", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}/send"): {"json": {}},
    ("GET", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}/xml"): {},
    ("POST", f"{_COMPANIES}/fravaer/nav/forespoersler/{{forespoersel_id}}/utkast"): {"json": {}},
    ("POST", f"{_COMPANIES}/fravaer/nav/sykmeldinger/{{sykmelding_id}}/importer"): {"json": {}},
    ("GET", f"{_COMPANIES}/fravaer/nav/sykmeldinger/{{sykmelding_id}}/pdf"): {},
    ("GET", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}"): {},
    ("PATCH", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}"): {
        "json": {"notes": "Oppdatert merknad"}
    },
    ("DELETE", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}"): {},
    ("POST", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}/avvis"): {
        "json": {"reason": "Ikke kapasitet i perioden"}
    },
    ("POST", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}/godkjenn"): {},
    ("POST", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}/nav-refusjon"): {"json": {}},
    ("GET", f"{_COMPANIES}/hr/kontrakter/{{contract_id}}/pdf"): {},
    ("PATCH", f"{_COMPANIES}/hr/kontrakter/{{contract_id}}"): {"json": {"title": "Seniorutvikler"}},
    ("DELETE", f"{_COMPANIES}/hr/kontrakter/{{contract_id}}"): {},
    ("GET", f"{_COMPANIES}/hr/profiler/{{employee_id}}"): {},
    ("PUT", f"{_COMPANIES}/hr/profiler/{{employee_id}}"): {"json": {"job_title": "Daglig leder"}},
    ("PATCH", f"{_COMPANIES}/hr/sertifikater/{{certificate_id}}"): {
        "json": {"name": "Fornyet HMS-kurs"}
    },
    ("DELETE", f"{_COMPANIES}/hr/sertifikater/{{certificate_id}}"): {},
    ("PATCH", f"{_COMPANIES}/hr/sjekkliste/{{item_id}}"): {"json": {"completed": True}},
    ("DELETE", f"{_COMPANIES}/hr/sjekkliste/{{item_id}}"): {},
    ("PATCH", f"{_COMPANIES}/hr/utstyr/{{equipment_id}}"): {"json": {"notes": "Innlevert"}},
    ("DELETE", f"{_COMPANIES}/hr/utstyr/{{equipment_id}}"): {},
    ("DELETE", f"{_COMPANIES}/klima/aktiviteter/{{override_id}}"): {},
    ("DELETE", f"{_COMPANIES}/konsern/grupper/{{group_id}}"): {},
    ("GET", f"{_COMPANIES}/konsern/grupper/{{group_id}}/elimineringer"): {},
    ("POST", f"{_COMPANIES}/konsern/grupper/{{group_id}}/elimineringer"): {
        "json": {
            "financial_year": THIS_YEAR,
            "account_number": "3000",
            "description": "Eliminering",
            "debit": "1000.00",
            "credit": "0.00",
        }
    },
    ("DELETE", f"{_COMPANIES}/konsern/grupper/{{group_id}}/elimineringer/{{elimination_id}}"): {},
    ("GET", f"{_COMPANIES}/konsern/grupper/{{group_id}}/konsolidering"): {},
    ("GET", f"{_COMPANIES}/konsern/grupper/{{group_id}}/konsolidering/csv"): {},
    ("GET", f"{_COMPANIES}/konsern/grupper/{{group_id}}/konsolidering/pdf"): {},
    ("POST", f"{_COMPANIES}/konsern/grupper/{{group_id}}/medlemmer"): {
        "json": {"member_company_id": 1, "ownership_percent": "100.00", "role": "datter"}
    },
    ("DELETE", f"{_COMPANIES}/konsern/grupper/{{group_id}}/medlemmer/{{member_id}}"): {},
    ("GET", f"{_COMPANIES}/lager/innkjopsordrer/{{po_id}}"): {},
    ("PATCH", f"{_COMPANIES}/lager/innkjopsordrer/{{po_id}}"): {
        "json": {"notes": "Oppdatert bestilling"}
    },
    ("GET", f"{_COMPANIES}/lager/innkjopsordrer/{{po_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/lager/innkjopsordrer/{{po_id}}/mottak"): {
        "json": {
            "received_on": f"{THIS_YEAR}-03-15",
            "lines": [{"line_id": 1, "receive_qty": "1"}],
        }
    },
    ("POST", f"{_COMPANIES}/lager/innkjopsordrer/{{po_id}}/status"): {"json": {"status": "sendt"}},
    ("PUT", f"{_COMPANIES}/lager/innstillinger/{{product_id}}"): {
        "json": {
            "track_stock": True,
            "valuation_method": "vektet_snitt",
            "reorder_point": "5.000",
        }
    },
    ("PATCH", f"{_COMPANIES}/lager/lagre/{{warehouse_id}}"): {"json": {"name": "Rettet lager"}},
    ("DELETE", f"{_COMPANIES}/lager/lagre/{{warehouse_id}}"): {},
    ("GET", f"{_COMPANIES}/lager/lagre/{{warehouse_id}}/plukkliste/pdf"): {},
    ("POST", f"{_COMPANIES}/lager/varetelling/{{voucher_id}}/reverser"): {
        "json": {"reason": "Feil varetelling som skal reverseres"}
    },
    ("PUT", f"{_COMPANIES}/lonn/ansatte/{{employee_id}}/bruker"): {"json": {"user_id": None}},
    ("PATCH", f"{_COMPANIES}/lonn/lonnsarter/{{pay_code_id}}"): {
        "json": {"name": "Rettet lønnsart"}
    },
    ("DELETE", f"{_COMPANIES}/lonn/lonnsarter/{{pay_code_id}}"): {},
    ("PATCH", f"{_COMPANIES}/lonn/naturalytelser/{{benefit_id}}"): {
        "json": {"description": "Rettet mobil"}
    },
    ("DELETE", f"{_COMPANIES}/lonn/naturalytelser/{{benefit_id}}"): {},
    ("PATCH", f"{_COMPANIES}/lonn/trekk/{{deduction_id}}"): {
        "json": {"creditor_name": "Rettet forbund"}
    },
    ("DELETE", f"{_COMPANIES}/lonn/trekk/{{deduction_id}}"): {},
    ("GET", f"{_COMPANIES}/min-lonn/lonnsslipper/{{run_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/autopass-csv"): {
        "files": {"file": ("autopass.csv", _AUTOPASS_CSV, "text/csv")}
    },
    ("GET", f"{_COMPANIES}/timer/ansatt-innstillinger/{{employee_id}}"): {},
    ("PUT", f"{_COMPANIES}/timer/ansatt-innstillinger/{{employee_id}}"): {
        "json": {"normal_hours_per_week": "37.50", "internal_cost_rate": "500.00"}
    },
    ("POST", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/akonto-faktura"): {
        "json": {"amount_nok": "10000.00", "description": "A-konto 1"}
    },
    ("GET", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/lonnsomhet"): {},
    ("POST", f"{_COMPANIES}/timer/timelister/perioder/{{period_id}}/avvis"): {
        "json": {"reason": "Feil timeantall"}
    },
    ("POST", f"{_COMPANIES}/timer/timelister/perioder/{{period_id}}/godkjenn"): {},
    ("POST", f"{_COMPANIES}/timer/timelister/perioder/{{period_id}}/overfor-lonn"): {"json": {}},
    ("DELETE", f"{_COMPANIES}/utsendelse/delingslenker/{{link_id}}"): {},
    ("GET", f"{_COMPANIES}/utsendelse/faktura/{{document_id}}/pakkseddel.pdf"): {},
    ("GET", f"{_COMPANIES}/utsendelse/faktura/{{document_id}}/vedlegg"): {},
    ("POST", f"{_COMPANIES}/utsendelse/faktura/{{document_id}}/vedlegg"): {
        "files": {"file": ("vedlegg.pdf", PDF_BYTES, "application/pdf")}
    },
    ("GET", f"{_COMPANIES}/utsendelse/faktura/{{document_id}}/vedlegg/{{attachment_id}}"): {},
    ("DELETE", f"{_COMPANIES}/utsendelse/faktura/{{document_id}}/vedlegg/{{attachment_id}}"): {},
    ("GET", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}"): {},
    ("PATCH", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}"): {
        "json": {"name": "Rettet kundegruppe"}
    },
    ("DELETE", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}"): {},
    ("POST", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}/massefakturer"): {
        "json": {
            "lines": [
                {
                    "description": "Kontingent",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ]
        }
    },
    ("POST", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}/medlemmer"): {
        "json": {"party_ids": [1]}
    },
    ("DELETE", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}/medlemmer/{{party_id}}"): {},
    ("GET", f"{_COMPANIES}/utsendelse/tilbud/{{quote_id}}/pakkseddel.pdf"): {},
    ("GET", f"{_COMPANIES}/utvidet/anlegg-gruppering/{{asset_id}}"): {},
    ("PUT", f"{_COMPANIES}/utvidet/anlegg-gruppering/{{asset_id}}"): {
        "json": {"naering_code": "01.110", "kommune_number": "0301"}
    },
    ("POST", f"{_COMPANIES}/utvidet/toll/{{declaration_id}}/bokfor"): {"json": {}},
    ("PUT", f"{_COMPANIES}/utvidet/toll/{{declaration_id}}/grunnlag"): {
        "json": {"import_charges_nok": "0"}
    },
    ("POST", f"{_COMPANIES}/utvidet/toll/{{declaration_id}}/reverser"): {
        "json": {"explanation": "Reverseres av feil selskap"}
    },
    ("DELETE", f"{_COMPANIES}/vaktplan/allokeringer/{{allocation_id}}"): {},
    ("POST", f"{_COMPANIES}/vaktplan/bytter/{{swap_id}}/behandle"): {"json": {"approve": False}},
    ("PATCH", f"{_COMPANIES}/vaktplan/vakter/{{shift_id}}"): {
        "json": {"role_label": "Rettet vakt"}
    },
    ("DELETE", f"{_COMPANIES}/vaktplan/vakter/{{shift_id}}"): {},
    ("PATCH", f"{_COMPANIES}/koblinger/{{connection_id}}"): {
        "json": {"display_name": "Rettet kobling"}
    },
    ("DELETE", f"{_COMPANIES}/koblinger/{{connection_id}}"): {},
    ("POST", f"{_COMPANIES}/koblinger/{{connection_id}}/test"): {},
    ("POST", f"{_COMPANIES}/koblinger/{{connection_id}}/roter-webhook"): {},
    ("POST", f"{_COMPANIES}/koblinger/{{connection_id}}/synkroniser"): {"json": {}},
    ("GET", f"{_COMPANIES}/koblinger/hendelser/{{event_id}}"): {},
    ("POST", f"{_COMPANIES}/koblinger/hendelser/{{event_id}}/forhandsvis"): {"json": {}},
    ("POST", f"{_COMPANIES}/koblinger/hendelser/{{event_id}}/bokfor"): {"json": {}},
    ("POST", f"{_COMPANIES}/koblinger/hendelser/{{event_id}}/ignorer"): {},
    ("POST", f"{_COMPANIES}/koblinger/hendelser/{{event_id}}/gjenopprett"): {},
}

# Path parameters that name an entry in a fixed list in the code, the same for
# every company, rather than a record: there is no sibling's copy to smuggle,
# so nothing here could cross the wall. Each says where its list is, and the
# route's own tests check that an unknown name is a 404.
NAMES_NOT_RECORDS: dict[str, str] = {
    "navn": "a fixed dataset name in an optional KI analyse plugin registry (tested by the plugin)",
    "aar": (
        "a calendar year (2000-2100), not a company-owned database id; sibling isolation "
        "for budgets is asserted explicitly in "
        "test_a_sibling_companys_budget_and_farm_tax_card_stay_isolated"
    ),
    "year": (
        "a calendar income year (e.g. 2025/2026) on skattemelding attachment and async "
        "validation job routes; record isolation is enforced on {attachment_id} and {job_id}"
    ),
    "index": (
        "a zero-based embedded attachment position inside a received EHF XML document; "
        "record isolation is enforced on {incoming_id}"
    ),
    "transaction_id": (
        "an external ASPSP bank transaction id inside a connected PSD2 account; "
        "record isolation is enforced on {connected_account_id}"
    ),
    "schedule_kind": (
        "a fixed advanced-tax schedule enum (skattefunn, konsernbidrag, rentebegrensning, "
        "deltakerfastsetting) in myntos.domain.konsern.avanser_skatt; sibling isolation is "
        "asserted explicitly in "
        "test_a_sibling_companys_advanced_tax_schedule_and_min_lonn_stay_isolated"
    ),
    "provider": (
        "a fixed third-party commerce connector slug in myntos.domain.koblinger.adapters "
        "(stripe, shopify, woocommerce, vipps, klarna, zettle, sumup, generic_webhook), "
        "not a company-owned database id; record isolation is enforced on {connection_id} "
        "and {event_id}"
    ),
}
