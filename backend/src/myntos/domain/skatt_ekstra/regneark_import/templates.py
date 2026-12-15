"""Downloadable UTF-8 BOM semicolon CSV templates for sales invoices and expenses."""

from __future__ import annotations


def sales_invoices_template_csv(*, vat_registered: bool = True, year: int = 2026) -> bytes:
    """Return a clean UTF-8 BOM semicolon CSV template with Norwegian headers and 2 example rows."""
    mva = "25%" if vat_registered else "0%"
    lines = [
        "Fakturanr;Kunde;Orgnr;Adresse;Postnr;Poststed;Fakturadato;Forfallsdato;"
        "Beskrivelse;Antall;Enhetspris;MVA;Betalt_dato",
        f"1001;Eksempel Kunde AS;;Storgata 1;0150;Oslo;{year}-01-15;{year}-01-29;"
        f"Rådgivning og oppsett;5;1200,00;{mva};{year}-01-25",
        f"1002;Nordlys Design AS;;Bryggen 10;5003;Bergen;{year}-02-01;{year}-02-15;"
        f"Månedlig oppfølging;1;4500,00;{mva};",
    ]
    return ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8")


def expenses_template_csv(*, vat_registered: bool = True, year: int = 2026) -> bytes:
    """Return a clean UTF-8 BOM semicolon CSV template for expenses & unpaid supplier bills."""
    mva = "25%" if vat_registered else "0%"
    lines = [
        "Dato;Forfallsdato;Fakturanr;Leverandør;Kategori;Beskrivelse;Beløp;MVA;Status",
        f"{year}-01-15;;KV-101;Skyhost AS;Programvare;Månedlig serverleie;1250,00;{mva};betalt",
        f"{year}-01-20;{year}-02-03;F-8821;Kontorrekvisita AS;Kontorrekvisita;"
        f"Papir og rekvisita;625,00;{mva};ubetalt",
    ]
    return ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8")
