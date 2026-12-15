"""Standard Norwegian SAF-T VAT codes and starter rates."""

from __future__ import annotations

from decimal import Decimal

from .constants import SeedTaxCode

# Internal code == standard code. Keeping them equal costs nothing and removes
# a translation step that would otherwise be wrong in exactly one place.
# Rates as of 2026 (docs/integrations/mva.md); they are seeded date-effective
# from the company's first financial year, never as constants.
#
# Every code and description here is checked against Skatteetaten's own code
# list, ``kodelister/mvaKodeSAFT.xml`` in github.com/Skatteetaten/mva-meldingen,
# and not against memory. That check is why 33 is the 12 % sales code: the
# table used to call 32 "lav sats (12 %)", and 32 is fish at 11,11 %. Every
# 12 % sale booked under it would have reached the MVA-melding as a fish sale
# whose VAT did not match its rate, and failed validation with a message about
# grunnlag and sats rather than about the code.
STANDARD_TAX_CODES: tuple[SeedTaxCode, ...] = (
    SeedTaxCode("0", "Ingen merverdiavgiftsbehandling", "0", Decimal("0.000000")),
    SeedTaxCode("1", "Inngående mva, høy sats (25 %)", "1", Decimal("0.250000")),
    SeedTaxCode("11", "Inngående mva, middels sats (15 %)", "11", Decimal("0.150000")),
    SeedTaxCode(
        "12", "Inngående mva, kjøp av fisk og marine ressurser (11,11 %)", "12", Decimal("0.111100")
    ),
    SeedTaxCode("13", "Inngående mva, lav sats (12 %)", "13", Decimal("0.120000")),
    # --- Mva betalt ved innførsel (tollpass) ---
    SeedTaxCode(
        "14",
        "Mva betalt ved innførsel, høy sats (25 %)",
        "14",
        Decimal("0.250000"),
        vat_only=True,
    ),
    SeedTaxCode(
        "15",
        "Mva betalt ved innførsel, middels sats (15 %)",
        "15",
        Decimal("0.150000"),
        vat_only=True,
    ),
    SeedTaxCode("3", "Utgående mva, høy sats (25 %)", "3", Decimal("0.250000")),
    SeedTaxCode("31", "Utgående mva, middels sats (15 %)", "31", Decimal("0.150000")),
    SeedTaxCode(
        "32", "Utgående mva, salg av fisk og marine ressurser (11,11 %)", "32", Decimal("0.111100")
    ),
    SeedTaxCode("33", "Utgående mva, lav sats (12 %)", "33", Decimal("0.120000")),
    SeedTaxCode("5", "Avgiftsfri omsetning (0 %)", "5", Decimal("0.000000")),
    SeedTaxCode("6", "Omsetning utenfor merverdiavgiftsloven", "6", Decimal("0.000000")),
    # Domestic reverse charge, seller's side: klimakvoter and investment gold
    # sold to a business, which then accounts for the VAT itself under 91/92.
    SeedTaxCode(
        "51", "Salg av klimakvoter og gull til næringsdrivende (0 %)", "51", Decimal("0.000000")
    ),
    SeedTaxCode("52", "Utførsel av varer og tjenester (0 %)", "52", Decimal("0.000000")),
    # --- Innførsel og kjøp fra utlandet ---
    #
    # A Norwegian business importing goods accounts for the VAT itself rather
    # than paying it at the border (merverdiavgiftsloven § 11-1 second
    # paragraph), and the same reverse charge applies to services bought from
    # abroad. Both sides go in the MVA-melding, so a deductible import nets to
    # zero and is still reported twice.
    #
    # Without these the only honest code for an imported bilag was 0, which
    # keeps the books truthful about the invoice and silently drops the import
    # from the VAT return entirely.
    SeedTaxCode(
        "81",
        "Innførsel av varer, høy sats (25 %), med fradragsrett",
        "81",
        Decimal("0.250000"),
        reverse_charge=True,
    ),
    SeedTaxCode(
        "82",
        "Innførsel av varer, høy sats (25 %), uten fradragsrett",
        "82",
        Decimal("0.250000"),
        reverse_charge=True,
        deductible=False,
    ),
    SeedTaxCode(
        "83",
        "Innførsel av varer, middels sats (15 %), med fradragsrett",
        "83",
        Decimal("0.150000"),
        reverse_charge=True,
    ),
    SeedTaxCode(
        "84",
        "Innførsel av varer, middels sats (15 %), uten fradragsrett",
        "84",
        Decimal("0.150000"),
        reverse_charge=True,
        deductible=False,
    ),
    # Imported goods on which no VAT is calculated at all (books, for one). Still
    # reported, with its basis, which is why it is a code and not a 0.
    SeedTaxCode(
        "85",
        "Innførsel av varer som det ikke skal beregnes mva av (0 %)",
        "85",
        Decimal("0.000000"),
        reverse_charge=True,
    ),
    SeedTaxCode(
        "86",
        "Tjenester kjøpt fra utlandet, høy sats (25 %), med fradragsrett",
        "86",
        Decimal("0.250000"),
        reverse_charge=True,
    ),
    SeedTaxCode(
        "87",
        "Tjenester kjøpt fra utlandet, høy sats (25 %), uten fradragsrett",
        "87",
        Decimal("0.250000"),
        reverse_charge=True,
        deductible=False,
    ),
    SeedTaxCode(
        "88",
        "Tjenester kjøpt fra utlandet, lav sats (12 %), med fradragsrett",
        "88",
        Decimal("0.120000"),
        reverse_charge=True,
    ),
    SeedTaxCode(
        "89",
        "Tjenester kjøpt fra utlandet, lav sats (12 %), uten fradragsrett",
        "89",
        Decimal("0.120000"),
        reverse_charge=True,
        deductible=False,
    ),
    # The buyer's side of 51: the business that buys klimakvoter or gold
    # calculates the VAT itself, exactly like an import.
    SeedTaxCode(
        "91",
        "Kjøp av klimakvoter og gull, høy sats (25 %), med fradragsrett",
        "91",
        Decimal("0.250000"),
        reverse_charge=True,
    ),
    SeedTaxCode(
        "92",
        "Kjøp av klimakvoter og gull, høy sats (25 %), uten fradragsrett",
        "92",
        Decimal("0.250000"),
        reverse_charge=True,
        deductible=False,
    ),
)

TAX_CODES_BY_CODE: dict[str, SeedTaxCode] = {t.code: t for t in STANDARD_TAX_CODES}
