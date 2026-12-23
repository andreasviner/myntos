"""The EHF output against the rule sets that will actually judge it.

``test_faktura_ehf`` checks the shape of the XML by reading it back, which
catches what we already knew to look for. This file runs the generated documents
through the three validators a receiving Peppol access point runs, from the
artefacts their owners publish, vendored under ``tests/fixtures/ehf`` (see the
README there for versions, sources and licences):

1. the **OASIS UBL 2.1 XSD**: element names, order and data types;
2. the **CEN EN 16931 Schematron**: the semantic model (totals, VAT breakdown,
   which category needs which reason);
3. the **Peppol BIS Billing 3.0 Schematron**: Peppol's restrictions on top,
   including the Norwegian national rules (NO-R-*).

Golden fixtures in the sense the SAF-T plan uses the word: the official
artefacts, unmodified, plus the official example documents as a control. If the
examples ever stop validating, the validator is broken, not the generator.
And a validator that passes everything is worse than none, so a deliberately broken
document has to fail as well.

The documents under test come from the **real code path** (company, draft,
issue, kreditnota over HTTP, and the frozen ``ehf_xml`` read back from the
download endpoint), so a fix that only made a hand-built fixture pass would not
show up as a pass here.

Saxon-HE (``saxonche``) runs the Schematron because both rule sets are XSLT 2.0
and lxml only speaks XSLT 1.0. It is a dev dependency only: nothing in the
running application validates its own output against these, because a document
that fails here is a generator bug to fix, not a runtime condition to handle.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from lxml import etree
from saxonche import PySaxonProcessor

from myntos.domain.faktura import compliance
from myntos.domain.faktura.compliance import E_INVOICE_MANDATORY_FROM
from tests.conftest import register, write
from tests.test_faktura_api import create_draft, issue, make_company, signed_in_company
from tests.test_faktura_domain import make_document

FIXTURES = Path(__file__).parent / "fixtures" / "ehf"
UBL_XSD = FIXTURES / "ubl-2.1" / "xsd" / "maindoc"
CEN_XSLT = FIXTURES / "cen-en16931-1.3.16" / "EN16931-UBL-validation.xslt"
PEPPOL_SCH = FIXTURES / "peppol-bis-billing-3.0.21" / "PEPPOL-EN16931-UBL.sch"
PEPPOL_EXAMPLES = FIXTURES / "peppol-bis-billing-3.0.21" / "examples"
SCHXSLT = FIXTURES / "schxslt-1.10.1" / "xslt" / "2.0" / "pipeline-for-svrl.xsl"

SVRL = "http://purl.oclc.org/dsdl/svrl"

# Our own output and vendored upstream files only, but a parser that fetches
# DTDs or expands entities has no business near either.
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True)


@dataclass(frozen=True)
class Finding:
    """One rule a document broke, and who said so."""

    # "xsd", "cen" or "peppol".
    source: str
    # The rule id as the rule set names it (BR-CO-15, PEPPOL-EN16931-R001), or
    # "XSD" for a schema error.
    rule: str
    # "fatal" or "warning". The Schematrons use exactly these two flags; an XSD
    # error is always fatal, because the access point rejects the document.
    flag: str
    text: str

    @property
    def fatal(self) -> bool:
        # Anything not explicitly a warning counts as fatal. A rule set that one
        # day starts using a third flag ("error") should fail loudly here rather
        # than be waved through as advice.
        return self.flag != "warning"


class Validator:
    """The three validators, compiled once for the whole session."""

    def __init__(self) -> None:
        self._saxon = PySaxonProcessor(license=False)
        xslt = self._saxon.new_xslt30_processor()

        # CEN publishes its rules pre-compiled to XSLT; that file is used as is.
        self._cen = xslt.compile_stylesheet(stylesheet_file=str(CEN_XSLT))

        # Peppol publishes only the .sch (its own tooling compiles it at run
        # time), so it is compiled here, with SchXslt, from the unmodified
        # upstream file. Vendoring a generated XSLT instead would put a file in
        # the tree that no upstream checksum can vouch for.
        compiler = xslt.compile_stylesheet(stylesheet_file=str(SCHXSLT))
        peppol_xslt = compiler.transform_to_string(source_file=str(PEPPOL_SCH))
        self._peppol = xslt.compile_stylesheet(stylesheet_text=peppol_xslt)

        self._xsd = {
            "Invoice": etree.XMLSchema(etree.parse(str(UBL_XSD / "UBL-Invoice-2.1.xsd"), _PARSER)),
            "CreditNote": etree.XMLSchema(
                etree.parse(str(UBL_XSD / "UBL-CreditNote-2.1.xsd"), _PARSER)
            ),
        }

    def validate(self, xml: str) -> list[Finding]:
        """Every finding from all three validators, XSD first."""
        root = etree.fromstring(xml.encode(), _PARSER)
        local = etree.QName(root).localname
        schema = self._xsd[local]
        findings = []
        if not schema.validate(root):
            findings += [
                Finding("xsd", "XSD", "fatal", f"line {error.line}: {error.message}")
                for error in schema.error_log
            ]
        node = self._saxon.parse_xml(xml_text=xml)
        for source, executable in (("cen", self._cen), ("peppol", self._peppol)):
            report = executable.transform_to_string(xdm_node=node)
            findings += _findings(source, report)
        return findings


def _findings(source: str, report: str) -> list[Finding]:
    """The failed assertions and successful reports in an SVRL document.

    Both count. ISO Schematron lets a rule be written either way round (assert
    something must hold, or report when something does), and an SVRL reader
    that only looked at ``failed-assert`` would silently skip every rule written
    as a report.
    """
    tree = etree.fromstring(report.encode(), _PARSER)
    found = []
    for element in tree.iter(f"{{{SVRL}}}failed-assert", f"{{{SVRL}}}successful-report"):
        text = " ".join("".join(element.itertext()).split())
        found.append(Finding(source, element.get("id") or "?", element.get("flag") or "", text))
    return found


@functools.cache
def validator() -> Validator:
    return Validator()


def fatal(findings: list[Finding]) -> list[Finding]:
    return [finding for finding in findings if finding.fatal]


def rules(findings: list[Finding]) -> set[str]:
    return {finding.rule for finding in findings}


def ehf_of(client: TestClient, company_id: int, document_id: int) -> str:
    response = client.get(f"/api/v1/companies/{company_id}/faktura/{document_id}/ehf")
    assert response.status_code == 200, response.text
    text: str = response.text
    return text


def issued_ehf(client: TestClient, company: dict[str, Any], **draft: Any) -> tuple[int, str]:
    """Draft, issue and download one invoice; the id and the frozen XML."""
    created = create_draft(client, company["id"], **draft)
    response = issue(client, company["id"], created["id"])
    assert response.status_code == 201, response.text
    document_id: int = response.json()["id"]
    return document_id, ehf_of(client, company["id"], document_id)


def line(description: str, tax_code: str, unit_price: str, **extra: Any) -> dict[str, Any]:
    return {
        "description": description,
        "quantity": extra.pop("quantity", "1"),
        "unit_price": unit_price,
        "tax_code": tax_code,
        **extra,
    }


# --- The control: the official examples must pass -------------------------------------


EXAMPLES = sorted(PEPPOL_EXAMPLES.glob("*.xml"))


def test_the_official_examples_are_all_there() -> None:
    """A glob that matched nothing would make the control below vacuous."""
    assert len(EXAMPLES) >= 10


@pytest.mark.parametrize("example", EXAMPLES, ids=[path.name for path in EXAMPLES])
def test_the_official_peppol_examples_validate(example: Path) -> None:
    """If these fail, the validator is wrong, not the generator."""
    findings = validator().validate(example.read_text(encoding="utf-8"))
    assert fatal(findings) == []


def test_a_broken_document_is_caught_by_every_layer() -> None:
    """The other half of the control: the validators can say no.

    One defect per layer, each the kind this generator could plausibly make.
    """
    base = (PEPPOL_EXAMPLES / "base-example.xml").read_text(encoding="utf-8")

    # A payable amount that does not follow from the totals: EN 16931.
    wrong_total = base.replace(
        '<cbc:PayableAmount currencyID="EUR">', '<cbc:PayableAmount currencyID="EUR">1', 1
    )
    assert "BR-CO-16" in rules(fatal(validator().validate(wrong_total)))

    # No buyer endpoint: Peppol, which routes on it.
    start = base.index("<cbc:EndpointID", base.index("<cac:AccountingCustomerParty>"))
    end = base.index("</cbc:EndpointID>", start) + len("</cbc:EndpointID>")
    unroutable = base[:start] + base[end:]
    assert "PEPPOL-EN16931-R010" in rules(fatal(validator().validate(unroutable)))

    # An element out of sequence: the XSD.
    swapped = base.replace("<cbc:IssueDate>", "<cbc:Foo/><cbc:IssueDate>", 1)
    assert "XSD" in rules(fatal(validator().validate(swapped)))


# --- What Myntos actually produces --------------------------------------------------------


# Warnings the generator is allowed to produce, each for a reason that is written
# down in docs/integrations/efaktura.md. Anything else is either a fix or a new
# line here and there, never a silent pass.
#
# NO-R-002 asks every Norwegian seller for "Foretaksregisteret", but § 5-1-2
# requires it only of the forms that are registered there (AS, ASA, NUF). An
# enkeltpersonforetak outside the register that wrote it would be stating
# something untrue on its own invoice.
ACCEPTED_WARNINGS = frozenset({"NO-R-002"})


def describe(findings: list[Finding]) -> str:
    return "\n".join(f"{f.source} {f.flag} {f.rule}: {f.text}" for f in findings)


def assert_valid(xml: str) -> list[Finding]:
    """No fatal finding from any layer, and no warning nobody has accounted for."""
    findings = validator().validate(xml)
    assert fatal(findings) == [], describe(fatal(findings))
    unexplained = [f for f in findings if f.rule not in ACCEPTED_WARNINGS]
    assert unexplained == [], describe(unexplained)
    return findings


def test_an_ordinary_invoice_validates(client: TestClient) -> None:
    company = signed_in_company(client)
    _, xml = issued_ehf(client, company)
    assert_valid(xml)


def test_every_rate_and_zero_category_on_one_invoice_validates(client: TestClient) -> None:
    """§ 5-1-5's separate groups are EN 16931's TaxSubtotals; all of them at once."""
    company = signed_in_company(client)
    _, xml = issued_ehf(
        client,
        company,
        lines=[
            line("Rådgivning", "3", "1000.00"),
            line("Matvarer", "31", "333.33", quantity="3"),
            line("Persontransport", "33", "100.00", discount_percent="15"),
            line("Aviser", "5", "50.00"),
            line("Eksport", "52", "200.00"),
            line("Utleie av fast eiendom", "6", "1500.00"),
        ],
    )
    assert_valid(xml)


def test_awkward_arithmetic_still_adds_up_for_the_validator(client: TestClient) -> None:
    """Fractional hours, a four-decimal rate and a discount on the same line.

    The validators recompute every line (PEPPOL-EN16931-R120) and every group
    (BR-CO-17) from what the document says, with a rounding tolerance of their
    own, so this is where a disagreement between our rounding and theirs would
    surface.
    """
    company = signed_in_company(client)
    _, xml = issued_ehf(
        client,
        company,
        lines=[
            line(
                "Konsulenttimer",
                "3",
                "1234.5625",
                quantity="7.5",
                unit_code="HUR",
                discount_percent="12.5",
            ),
            line("Småvarer", "3", "0.10"),
            line("Småvarer", "3", "0.10"),
            line("Småvarer", "3", "0.10"),
            line("Kaffe", "31", "19.99", quantity="0.333"),
        ],
    )
    assert_valid(xml)


def test_a_zero_rated_invoice_validates(client: TestClient) -> None:
    company = signed_in_company(client)
    _, xml = issued_ehf(client, company, lines=[line("Aviser", "5", "450.00")])
    assert_valid(xml)


def test_a_reverse_charge_invoice_validates(client: TestClient) -> None:
    company = signed_in_company(client)
    _, xml = issued_ehf(client, company, reverse_charge=True)
    assert_valid(xml)


def test_a_kreditnota_referencing_its_invoice_validates(client: TestClient) -> None:
    company = signed_in_company(client)
    invoice_id, _ = issued_ehf(
        client,
        company,
        lines=[line("Rådgivning", "3", "1000.00"), line("Matvarer", "31", "200.00")],
    )
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{invoice_id}/kreditnota",
        json={},
    )
    assert response.status_code == 201, response.text

    xml = ehf_of(client, company["id"], response.json()["id"])
    assert "<cac:BillingReference>" in xml
    assert_valid(xml)


def test_payment_means_with_a_norwegian_account_and_kid_validates(client: TestClient) -> None:
    company = signed_in_company(client)
    _, xml = issued_ehf(client, company, payment_reference_auto=True)

    assert "<cbc:PaymentID>" in xml
    assert "<cac:PayeeFinancialAccount>" in xml
    assert_valid(xml)


def test_domestic_nok_with_iban_and_kid_emits_bban_and_validates(client: TestClient) -> None:
    """When a Norwegian account also holds IBAN/BIC, domestic NOK EHF emits BBAN + KID."""
    company = signed_in_company(client)
    bank_id = company["bank_accounts"][0]["id"]
    bank_account = company["bank_accounts"][0]["account"]
    upd = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{bank_id}",
        json={"iban": "NO9386011117947", "bic": "DNBANOKK", "ocr_enabled": True},
    )
    assert upd.status_code == 200, upd.text

    _, xml = issued_ehf(client, company, payment_reference_auto=True)
    assert f"<cbc:ID>{bank_account}</cbc:ID>" in xml
    assert "NO9386011117947" not in xml
    assert "<cac:FinancialInstitutionBranch>" not in xml
    assert "<cbc:PaymentID>" in xml
    assert_valid(xml)


def test_payment_means_without_a_kid_validates(client: TestClient) -> None:
    company = signed_in_company(client)
    _, xml = issued_ehf(client, company, payment_reference_auto=False)

    assert "<cbc:PaymentID>" not in xml
    assert_valid(xml)


def test_a_seller_outside_the_vat_register_validates(client: TestClient) -> None:
    session = register(client)
    company = make_company(
        client, session["memberships"][0]["organization_id"], vat_registered=False
    )
    _, xml = issued_ehf(client, company, lines=[line("Rådgivning", "0", "5000.00")])

    assert "MVA</cbc:CompanyID>" not in xml
    assert_valid(xml)


def test_the_foretaksregisteret_marking_validates(client: TestClient) -> None:
    session = register(client)
    company = make_company(
        client,
        session["memberships"][0]["organization_id"],
        organisation_form="AS",
        in_foretaksregisteret=True,
    )
    _, xml = issued_ehf(client, company)

    assert "Foretaksregisteret" in xml
    # Not even the accepted warning: NO-R-002 is exactly what this seller satisfies.
    assert validator().validate(xml) == []


def test_a_buyer_without_an_orgnr_is_unroutable_and_stays_refused(client: TestClient) -> None:
    """A business buyer with no Norwegian orgnr (a foreign one, typically).

    There is no Peppol address to put in ``EndpointID``, so the document fails
    PEPPOL-EN16931-R010 and nothing in the generator can honestly fix that:
    inventing an identifier would route the invoice to somebody else. What keeps
    it from being sent is the compliance check, which warns until the
    e-invoice requirement starts and refuses from then. This pins both halves,
    so the refusal cannot be loosened by making the XML look valid.
    """
    session = register(client)
    company = make_company(
        client,
        session["memberships"][0]["organization_id"],
        first_financial_year=2026,
    )
    _, xml = issued_ehf(
        client,
        company,
        buyer_orgnr=None,
        issue_date="2026-08-16",
        delivery_date="2026-08-16",
        due_date="2026-08-30",
    )

    assert rules(fatal(validator().validate(xml))) == {"PEPPOL-EN16931-R010"}

    document = make_document(buyer_orgnr=None, buyer_is_business=True)
    refused = compliance.blocking(compliance.check(document, today=E_INVOICE_MANDATORY_FROM))
    assert [v.field for v in refused] == ["buyer_orgnr"]
    before = compliance.blocking(compliance.check(document, today=date(2026, 8, 16)))
    assert before == []


def test_a_hundred_percent_discounted_line_alongside_a_paid_line_validates(
    client: TestClient,
) -> None:
    """100 % line discount produces a zero-net line allowance that EN 16931 accepts."""
    company = signed_in_company(client)
    _, xml = issued_ehf(
        client,
        company,
        lines=[
            line("Rådgivning", "3", "2000.00", quantity="2"),
            line("Oppstartsrabatt (inkludert)", "3", "1500.00", discount_percent="100"),
        ],
    )
    assert "<cbc:MultiplierFactorNumeric>100</cbc:MultiplierFactorNumeric>" in xml
    assert_valid(xml)


def test_document_percentage_discount_across_mixed_vat_buckets_validates(
    client: TestClient,
) -> None:
    """Document-level percentage discount across S(25%), S(15%), S(12%), Z(0%) and G(export)."""
    company = signed_in_company(client)
    _, xml = issued_ehf(
        client,
        company,
        document_discount_percent="12.5",
        lines=[
            line("Rådgivning", "3", "1000.00", quantity="3"),
            line("Matvarer", "31", "333.33", quantity="3"),
            line("Persontransport", "33", "250.00", discount_percent="10"),
            line("Aviser", "5", "100.00"),
            line("Eksport", "52", "400.00"),
        ],
    )
    assert "<cbc:AllowanceTotalAmount" in xml
    assert_valid(xml)


def test_document_fixed_amount_discount_across_mixed_vat_buckets_validates(
    client: TestClient,
) -> None:
    """Fixed NOK document discount splits proportionally across VAT buckets without drift."""
    company = signed_in_company(client)
    _, xml = issued_ehf(
        client,
        company,
        document_discount_amount="333.33",
        lines=[
            line("Konsulenttimer", "3", "1250.00", quantity="4", discount_percent="5"),
            line("Matlevering", "31", "450.00", quantity="2"),
            line("Fagbøker", "5", "299.00", quantity="3"),
        ],
    )
    assert '<cbc:AllowanceTotalAmount currencyID="NOK">333.33</cbc:AllowanceTotalAmount>' in xml
    assert_valid(xml)


def test_partial_kreditnota_with_custom_lines_and_billing_reference_validates(
    client: TestClient,
) -> None:
    """Partial credit note carries BillingReference and passes UBL + CEN + Peppol."""
    company = signed_in_company(client)
    invoice_id, _ = issued_ehf(
        client,
        company,
        lines=[
            line("Rådgivning", "3", "1000.00", quantity="5"),
            line("Matvarer", "31", "200.00", quantity="2"),
        ],
    )
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{invoice_id}/kreditnota",
        json={
            "note": "Delkreditering for 2 timer",
            "lines": [
                line("Rådgivning (delkreditert)", "3", "1000.00", quantity="2"),
            ],
        },
    )
    assert response.status_code == 201, response.text

    xml = ehf_of(client, company["id"], response.json()["id"])
    assert "<cac:BillingReference>" in xml
    assert_valid(xml)


def test_partial_kreditnota_with_document_discount_validates(client: TestClient) -> None:
    """A partial credit note with its own document allowance validates end to end."""
    company = signed_in_company(client)
    invoice_id, _ = issued_ehf(
        client,
        company,
        document_discount_percent="10",
        lines=[
            line("Lisens", "3", "5000.00", quantity="2"),
            line("Kurs", "5", "1000.00", quantity="1"),
        ],
    )
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{invoice_id}/kreditnota",
        json={
            "note": "Delkreditering med rabatt",
            "document_discount_percent": "10",
            "lines": [
                line("Lisens", "3", "5000.00", quantity="1"),
            ],
        },
    )
    assert response.status_code == 201, response.text

    xml = ehf_of(client, company["id"], response.json()["id"])
    assert "<cac:BillingReference>" in xml
    assert "<cbc:AllowanceTotalAmount" in xml
    assert_valid(xml)


def test_eur_25_percent_vat_invoice_with_iban_and_bic_validates(client: TestClient) -> None:
    """EUR 25% VAT invoice carries TaxCurrencyCode=NOK, dual TaxTotal, and IBAN/BIC."""
    company = signed_in_company(client)
    bank_id = company["bank_accounts"][0]["id"]
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{bank_id}",
        json={"iban": "NO93 8601 1117 947", "bic": "DNBANOKK"},
    )
    assert patched.status_code == 200, patched.text

    _, xml = issued_ehf(
        client,
        company,
        currency_code="EUR",
        exchange_rate="11.5000",
        exchange_rate_date="2026-03-10",
        lines=[line("Consulting services", "3", "1000.00", quantity="1")],
    )
    assert "<cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>" in xml
    assert "<cbc:TaxCurrencyCode>NOK</cbc:TaxCurrencyCode>" in xml
    assert '<cbc:TaxAmount currencyID="EUR">250.00</cbc:TaxAmount>' in xml
    assert '<cbc:TaxAmount currencyID="NOK">2875.00</cbc:TaxAmount>' in xml
    assert "<cbc:ID>NO9386011117947</cbc:ID>" in xml
    assert "<cbc:ID>DNBANOKK</cbc:ID>" in xml
    assert xml.count("<cac:TaxTotal>") == 2
    assert_valid(xml)


def test_usd_export_code_52_zero_vat_invoice_validates(client: TestClient) -> None:
    """USD 0% export invoice (code 52 / category G) passes XSD, CEN, and Peppol."""
    company = signed_in_company(client)
    _, xml = issued_ehf(
        client,
        company,
        currency_code="USD",
        exchange_rate="10.8500",
        exchange_rate_date="2026-03-10",
        language="en",
        lines=[line("Software license export", "52", "2500.00", quantity="1")],
    )
    assert "<cbc:DocumentCurrencyCode>USD</cbc:DocumentCurrencyCode>" in xml
    assert "<cbc:TaxCurrencyCode>NOK</cbc:TaxCurrencyCode>" in xml
    assert '<cbc:TaxAmount currencyID="USD">0.00</cbc:TaxAmount>' in xml
    assert '<cbc:TaxAmount currencyID="NOK">0.00</cbc:TaxAmount>' in xml
    assert xml.count("<cac:TaxTotal>") == 2
    assert_valid(xml)


def test_eur_credit_note_with_dual_tax_total_validates(client: TestClient) -> None:
    """EUR credit note carries CreditNote UBL 2.1 dual TaxTotal and TaxCurrencyCode=NOK."""
    company = signed_in_company(client)
    invoice_id, _ = issued_ehf(
        client,
        company,
        currency_code="EUR",
        exchange_rate="11.5000",
        exchange_rate_date="2026-03-10",
        lines=[line("Advisory retainer", "3", "800.00", quantity="1")],
    )
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{invoice_id}/kreditnota",
        json={"note": "Credit note for EUR invoice"},
    )
    assert response.status_code == 201, response.text

    xml = ehf_of(client, company["id"], response.json()["id"])
    assert "<cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>" in xml
    assert "<cbc:TaxCurrencyCode>NOK</cbc:TaxCurrencyCode>" in xml
    assert '<cbc:TaxAmount currencyID="EUR">200.00</cbc:TaxAmount>' in xml
    assert '<cbc:TaxAmount currencyID="NOK">2300.00</cbc:TaxAmount>' in xml
    assert "<cac:BillingReference>" in xml
    assert xml.count("<cac:TaxTotal>") == 2
    assert_valid(xml)


def _make_minimal_xlsx() -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
    return buf.getvalue()


def _make_minimal_ods() -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
        zf.writestr("content.xml", "<office/>")
    return buf.getvalue()


def test_invoice_with_all_peppol_attachment_types_validates_and_locks_embedded_files(
    client: TestClient,
) -> None:
    """Draft attachments in all six PEPPOL-EN16931-CL001 MIME types validate end to end.

    Verifies OASIS UBL 2.1 XSD, CEN EN 16931 Schematron, and Peppol BIS Billing 3.0
    Schematron acceptance, exact Base64 byte round-trip, filename deduplication,
    immutability lock on embedded attachments after issue (409 locked_ehf_attachment),
    and post-issue portal-only attachment freedom without altering frozen EHF XML.
    """
    import base64

    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(client, cid)
    did = draft["id"]

    pdf_bytes = b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF\n"
    pdf_dup_bytes = b"%PDF-1.4\n%second copy\n%%EOF\n"
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x01" * 16
    jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x02" * 16
    csv_bytes = "dato;beskrivelse;timer\n2026-03-10;Rådgivning;7.5\n".encode()
    xlsx_bytes = _make_minimal_xlsx()
    ods_bytes = _make_minimal_ods()

    uploads = [
        ("timeliste.pdf", pdf_bytes, "application/pdf", "Timeliste mars 2026"),
        ("timeliste.pdf", pdf_dup_bytes, "application/pdf", None),
        ("kvittering.png", png_bytes, "image/png", "Utlegg flybillett"),
        ("bilde.jpg", jpeg_bytes, "image/jpeg", None),
        ("spesifikasjon.csv", csv_bytes, "text/csv", None),
        ("timer.xlsx", xlsx_bytes, "application/octet-stream", None),
        ("budsjett.ods", ods_bytes, "application/octet-stream", None),
    ]
    uploaded_ids: list[int] = []
    for fname, raw, mime, desc in uploads:
        data = {"description": desc} if desc is not None else {}
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/utsendelse/faktura/{did}/vedlegg",
            files={"file": (fname, raw, mime)},
            data=data,
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["ehf_compatible"] is True
        assert body["included_in_ehf"] is False
        assert body["description"] == desc
        uploaded_ids.append(body["id"])

    # Draft listing includes the uploaded attachments before issue.
    draft_view = client.get(f"/api/v1/companies/{cid}/faktura/{did}")
    assert draft_view.status_code == 200
    assert len(draft_view.json()["attachments"]) == len(uploads)

    # Issue freezes every EHF-compatible attachment inside ehf_xml and locks them.
    issued_res = issue(client, cid, did)
    assert issued_res.status_code == 201, issued_res.text
    issued_body = issued_res.json()
    assert issued_body["has_ehf"] is True
    assert len(issued_body["attachments"]) == len(uploads)
    assert all(att["included_in_ehf"] is True for att in issued_body["attachments"])

    xml = ehf_of(client, cid, did)
    assert_valid(xml)

    ns = {
        "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
        "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    }
    root = etree.fromstring(xml.encode("utf-8"), _PARSER)
    refs = root.findall("cac:AdditionalDocumentReference", ns)
    assert len(refs) == len(uploads)

    extracted = [
        (
            ref.findtext("cbc:DocumentDescription", namespaces=ns),
            ref.find("cac:Attachment/cbc:EmbeddedDocumentBinaryObject", ns),
        )
        for ref in refs
    ]
    filenames = [el.attrib["filename"] for _, el in extracted if el is not None]
    assert filenames == [
        "timeliste.pdf",
        "timeliste-2.pdf",
        "kvittering.png",
        "bilde.jpg",
        "spesifikasjon.csv",
        "timer.xlsx",
        "budsjett.ods",
    ]
    assert extracted[0][0] == "Timeliste mars 2026"
    assert extracted[2][0] == "Utlegg flybillett"
    assert base64.b64decode(extracted[0][1].text or "") == pdf_bytes
    assert base64.b64decode(extracted[5][1].text or "") == xlsx_bytes
    assert base64.b64decode(extracted[6][1].text or "") == ods_bytes

    # Deleting an embedded EHF attachment is refused (409 locked_ehf_attachment), in nb and en.
    locked = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{did}/vedlegg/{uploaded_ids[0]}",
    )
    assert locked.status_code == 409, locked.text
    assert locked.json()["code"] == "locked_ehf_attachment"

    locked_en = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{did}/vedlegg/{uploaded_ids[0]}",
        headers={"Accept-Language": "en"},
    )
    assert locked_en.status_code == 409
    assert "embedded in the issued EHF invoice" in locked_en.json()["detail"]

    # Post-issue uploads stay portal/email-only, remain deletable, and never mutate frozen EHF XML.
    post_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{did}/vedlegg",
        files={"file": ("ekstra-etter-utstedelse.pdf", pdf_bytes, "application/pdf")},
    )
    assert post_res.status_code == 201
    assert post_res.json()["included_in_ehf"] is False
    assert ehf_of(client, cid, did) == xml

    del_post = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{did}/vedlegg/{post_res.json()['id']}",
    )
    assert del_post.status_code == 204


def test_webp_attachment_warns_on_business_draft_and_is_omitted_from_ehf(
    client: TestClient,
) -> None:
    """WebP is not in PEPPOL-EN16931-CL001: compliance warns and EHF omits it so XML stays valid."""
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(client, cid)
    did = draft["id"]

    pdf_bytes = b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF\n"
    webp_bytes = b"RIFF\x14\x00\x00\x00WEBPVP8 \x08\x00\x00\x00\x00\x00\x00\x00"

    pdf_up = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{did}/vedlegg",
        files={"file": ("rapport.pdf", pdf_bytes, "application/pdf")},
    )
    assert pdf_up.status_code == 201
    webp_up = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{did}/vedlegg",
        files={"file": ("bilde.webp", webp_bytes, "image/webp")},
    )
    assert webp_up.status_code == 201
    assert webp_up.json()["ehf_compatible"] is False

    check = client.get(f"/api/v1/companies/{cid}/faktura/{did}/kontroll")
    assert check.status_code == 200
    att_warnings = [v for v in check.json() if v["field"] == "attachments"]
    assert len(att_warnings) == 1
    assert att_warnings[0]["severity"] == "advarsel"
    assert "image/webp" in att_warnings[0]["message"]

    issued_res = issue(client, cid, did)
    assert issued_res.status_code == 201, issued_res.text
    by_id = {att["id"]: att for att in issued_res.json()["attachments"]}
    assert by_id[pdf_up.json()["id"]]["included_in_ehf"] is True
    assert by_id[webp_up.json()["id"]]["included_in_ehf"] is False

    xml = ehf_of(client, cid, did)
    assert "rapport.pdf" in xml
    assert "bilde.webp" not in xml
    assert_valid(xml)

    # Non-embedded WebP attachment can still be deleted after issue.
    del_webp = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{did}/vedlegg/{webp_up.json()['id']}",
    )
    assert del_webp.status_code == 204


def test_draft_ehf_attachments_enforce_15_mb_total_cap(client: TestClient) -> None:
    """Total EHF attachment size on a draft is capped at 15 MB for Peppol delivery."""
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(client, cid)
    did = draft["id"]

    eight_mb_pdf = b"%PDF-1.4\n" + (b"0" * (8 * 1024 * 1024))
    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{did}/vedlegg",
        files={"file": ("del1.pdf", eight_mb_pdf, "application/pdf")},
    )
    assert first.status_code == 201, first.text

    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{did}/vedlegg",
        files={"file": ("del2.pdf", eight_mb_pdf, "application/pdf")},
    )
    assert second.status_code == 422, second.text
    assert second.json()["code"] == "invalid_invoice_attachment"
    assert "15 MB" in second.json()["detail"]

    # Deleting the draft succeeds and cleans up its stored attachment without error.
    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/faktura/{did}")
    assert deleted.status_code == 204


def test_credit_note_with_embedded_attachment_validates_against_credit_note_xsd() -> None:
    """CreditNote UBL 2.1 puts AdditionalDocumentReference after BillingReference."""
    from myntos.domain.faktura import ehf
    from myntos.domain.faktura.models import DocumentType, InvoiceStatus

    original = make_document(
        document_number="42",
        issue_date=date(2026, 3, 1),
        status=InvoiceStatus.UTSTEDT,
    )
    credit = make_document(
        document_type=DocumentType.KREDITNOTA,
        document_number="43",
        issue_date=date(2026, 3, 5),
        status=InvoiceStatus.UTSTEDT,
        payment_reference=None,
    )
    xml = ehf.render(
        credit,
        original,
        attachments=[
            ehf.EhfAttachment(
                id="VEDLEGG-1",
                filename="begrunnelse.pdf",
                mime_type="application/pdf",
                content=b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF\n",
                description="Kreditnotavedlegg",
            )
        ],
    )
    assert "<cac:BillingReference>" in xml
    assert "<cac:AdditionalDocumentReference>" in xml
    assert_valid(xml)
