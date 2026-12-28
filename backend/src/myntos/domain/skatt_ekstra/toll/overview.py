"""One declaration in Tolletaten's own monthly overview (deklarasjonsoversikt).

The field names are those of the published XML format, which is also what the
columns are called when the file is opened in Excel and saved as CSV
(https://www.toll.no/no/bedrift/import/deklarasjonsoversikten/formater_deklarasjonsoversikten).

The overview says nothing about VAT rates or the VAT basis. For a company in
Merverdiavgiftsregisteret ``Avgift`` is duty and other charges only, so the basis
is ``StatistiskVerdi`` + ``Avgift``. For everyone else ``Avgift`` also holds the
import VAT paid at the border, which is why a row from before the registration
date is not imported (``ParsedCustomsRow.charges_include_vat_if_unregistered``).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

from myntos.domain.skatt_ekstra._common import ZERO, parse_decimal_text
from myntos.domain.skatt_ekstra.toll.basis import ImportCosts
from myntos.domain.skatt_ekstra.toll.rows import finish_row
from myntos.domain.skatt_ekstra.toll.types import ParsedCustomsRow, _SkippedCustomsRow

OVERVIEW_FIELDS = frozenset(
    {
        "eksptypenr",
        "eksptypenavn",
        "ekspdato",
        "ekspnr",
        "lopenr",
        "avgift",
        "statistiskverdi",
        "avsendermottaker",
        "fakturavaluta",
        "opprekspnr",
        "opprlopenr",
        "ombarsak",
    }
)
_REQUIRED_FIELDS = frozenset({"eksptypenr", "ekspnr", "lopenr", "statistiskverdi"})

# EkspTypeNr. The overview lists 0-3, 8 and 9 under «Utførsel».
_ORDINARY_IMPORT = "4"
_TEMPORARY_IMPORT = "5"
_RE_IMPORT = "6"
_CUSTOMS_WAREHOUSE = "7"
_OUT_OF_NORWAY = frozenset({"0", "1", "2", "3", "8", "9"})

_ZERO_RATE_NOTES = {
    _TEMPORARY_IMPORT: (
        "midlertidig innførsel: satt til kode 85 (nullsats), som er det vanlige. "
        "Kontroller koden før du bokfører"
    ),
    _RE_IMPORT: (
        "gjeninnførsel: satt til kode 85 (nullsats), som er det vanlige. "
        "Kontroller koden og grunnlaget før du bokfører"
    ),
}


def is_overview(field_names: Collection[str]) -> bool:
    return _REQUIRED_FIELDS.issubset(field_names)


def read_overview_declaration(
    fields: Mapping[str, str], *, row_number: int, default_mva_code: str
) -> ParsedCustomsRow | _SkippedCustomsRow | str:
    if not fields["ekspnr"] or not fields["lopenr"]:
        return "mangler deklarasjonsnummer"
    number = f"{fields['ekspnr']}-{fields['lopenr']}"
    kind = fields["eksptypenr"]

    def skipped(status: str, message: str) -> _SkippedCustomsRow:
        return _SkippedCustomsRow(
            row_number=row_number,
            declaration_number=number[:64],
            status=status,
            message=message,
        )

    if kind in _OUT_OF_NORWAY:
        return skipped("skipped_export", "utførsel/eksport, ikke innførselsmva")
    if fields.get("opprlopenr") or fields.get("ombarsak"):
        # The amounts are differences from the first declaration, possibly negative, and the VAT
        # belongs in the period of that one.
        original = "-".join(p for p in (fields.get("opprekspnr"), fields.get("opprlopenr")) if p)
        return skipped(
            "skipped_correction",
            f"omberegning av {original or 'en tidligere deklarasjon'}. "
            "Rett mva i terminen for den opprinnelige deklarasjonen",
        )
    if kind == _CUSTOMS_WAREHOUSE:
        return skipped("skipped_other", "lagt inn på tollager. Mva beregnes først når varen tas ut")
    if kind not in (_ORDINARY_IMPORT, _TEMPORARY_IMPORT, _RE_IMPORT):
        return f"ukjent ekspedisjonstype for {number}"

    charges = parse_decimal_text(fields.get("avgift") or "0", max_decimals=2)
    if charges is None or charges < ZERO:
        return f"ugyldig beløp for toll og avgifter for {number}"
    note = _ZERO_RATE_NOTES.get(kind, "")
    return finish_row(
        row_number=row_number,
        declaration_number=number,
        raw_date=fields.get("ekspdato", ""),
        supplier_name=fields.get("avsendermottaker", ""),
        currency=fields.get("fakturavaluta", ""),
        customs_value=parse_decimal_text(fields["statistiskverdi"], max_decimals=2),
        costs=ImportCosts(total=charges, charges=charges),
        given_basis=None,
        mva_code="85" if note else default_mva_code,
        note=note,
        charges_include_vat_if_unregistered=True,
    )
