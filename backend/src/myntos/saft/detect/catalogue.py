"""Machine-readable catalogue of supported accounting programs and export formats."""

from __future__ import annotations

from typing import Any

from myntos.saft.formats.common import PROGRAMS


def supported_programs_catalogue() -> dict[str, Any]:
    """Machine-readable catalogue of all supported accounting programs and export formats."""
    return {
        "programs": [
            {
                "slug": p.slug,
                "name": p.name,
                "region": p.region,
                "recommended_format": (
                    p.supported_formats[0] if p.supported_formats else "saft_zip"
                ),
                "supported_formats": list(p.supported_formats),
                "has_complete_export": any(
                    fmt in p.supported_formats
                    for fmt in ("complete_export_zip", "kronel_dump", "myntos_dump")
                ),
                "export_guide": p.export_hint,
            }
            for p in PROGRAMS
        ],
        "formats": [
            {
                "code": "kronel_dump",
                "label": "Kronel regnskapsdump (ZIP med PDF-er og bilder)",
                "extensions": [".zip"],
                "target_route": "ledger_import",
                "description": (
                    "Komplett regnskapsdump fra Kronel (kronel-dump-*.zip) uten SAF-T: "
                    "kontoplan, parter, produkter, bilag med mva og originale bilagsvedlegg "
                    "(PDF/bilder) lagt rett på hvert bilag."
                ),
            },
            {
                "code": "myntos_dump",
                "label": "Myntos regnskapsdump (ZIP med PDF-er og bilder)",
                "extensions": [".zip"],
                "target_route": "ledger_import",
                "description": (
                    "Komplett regnskapsdump fra Myntos (myntos-dump-*.zip) uten SAF-T: "
                    "kontoplan, parter, produkter, bilag med mva og originale bilagsvedlegg "
                    "(PDF/bilder) lagt rett på hvert bilag."
                ),
            },
            {
                "code": "saft",
                "label": "SAF-T Financial (XML / ZIP / Komplett eksport)",
                "extensions": [".xml", ".zip"],
                "target_route": "ledger_import",
                "description": (
                    "Norsk standardformat (v1.10-v1.40) fra Tripletex, Fiken "
                    "(inkludert Komplett eksport), PowerOffice Go, Conta, Visma "
                    "eAccounting/Business/Global/.net/Mamut, DNB Regnskap, SpareBank 1 "
                    "Regnskap, Uni Economy, 24SevenOffice/Finago, Duett, Xledger, Luca, "
                    "Systima og Agro."
                ),
            },
            {
                "code": "tripletex_csv",
                "label": "Tripletex Årsregnskap (CSV-eksport ZIP eller CSV-er)",
                "extensions": [".zip", ".csv"],
                "target_route": "ledger_import",
                "description": (
                    "Tripletex-eksport fra Regnskap → Årsregnskap (Kontospesifikasjon, "
                    "Bilagsoversikt og Saldobalanse). Krysskobler automatisk mva-koder, "
                    "mva-beløp, parter, dimensjoner og inngående balanse."
                ),
            },
            {
                "code": "sie4",
                "label": "Nordisk SIE4 (.se / .si)",
                "extensions": [".se", ".si"],
                "target_route": "ledger_import",
                "description": (
                    "Standard nordisk regnskapsformat brukt av Visma eAccounting "
                    "(Spiris), Fortnox, Bokio og Björn Lundén."
                ),
            },
            {
                "code": "gbat10",
                "label": "Norsk GBAT10",
                "extensions": [".txt", ".csv", ".gbat"],
                "target_route": "ledger_import",
                "description": (
                    "Eldre norsk bilagseksportformat brukt av Mamut, Visma "
                    "Global/Business, Tripletex og Duett."
                ),
            },
            {
                "code": "journal_tabular",
                "label": "Hovedbok / bilagsjournal (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "ledger_import",
                "description": (
                    "Generell hovedbok- eller bilagsjournaleksport fra PowerOffice, "
                    "Fiken Excel, Conta, Visma, Uni/DNB/SB1, Xero (Account Transactions), "
                    "QuickBooks (General Ledger) eller egne regneark."
                ),
            },
            {
                "code": "tripletex_printout_pdf",
                "label": "Tripletex bilagsutskrift med vedlegg (PDF)",
                "extensions": [".pdf"],
                "target_route": "printout_vedlegg",
                "description": (
                    "Samlet utskrift fra Tripletex (Bilag → Bilagsoversikt → Skriv ut "
                    "valgte bilag). Deles automatisk opp per bilag og legges i bilagsarkivet."
                ),
            },
            {
                "code": "bilag_zip",
                "label": "Bilagsarkiv (ZIP med PDF og bilder)",
                "extensions": [".zip"],
                "target_route": "bilag_zip",
                "description": (
                    "ZIP med bilagsvedlegg fra Fiken, PowerOffice, Conta, Visma, "
                    "Tripletex, DNB eller Uni. Matcher bilagsnumre automatisk og lagrer "
                    "øvrige filer trygt i dokumentarkivet."
                ),
            },
            {
                "code": "saldobalanse",
                "label": "Saldobalanse / Trial Balance (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "saldobalanse",
                "description": (
                    "Saldobalanse fra ethvert norsk eller internasjonalt program for å "
                    "opprette inngående balanse."
                ),
            },
            {
                "code": "parties",
                "label": "Kunder og leverandører (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "parties",
                "description": (
                    "Kontaktlister med automatisk org.nr.-validering og gjenkjenning av "
                    "kunde- vs. leverandørkolonner."
                ),
            },
            {
                "code": "products",
                "label": "Produkter og varer (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "products",
                "description": (
                    "Produkt- og varekartotek med pris, kostpris, salgskonto og mva-kode."
                ),
            },
            {
                "code": "invoices_csv",
                "label": "Salgsfakturaer (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "invoices_csv",
                "description": (
                    "Enkelt regneark med utgående salgsfakturaer (kunde, dato, beskrivelse, "
                    "beløp og mva) som importeres som utkast eller utstedte fakturaer uten "
                    "debet/kredit."
                ),
            },
            {
                "code": "expenses_csv",
                "label": "Utgifter og leverandørfakturaer (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "expenses_csv",
                "description": (
                    "Enkelt regneark med utgifter og innkommende fakturaer (dato, leverandør, "
                    "kategori, beløp, mva og betalt/ubetalt) uten debet/kredit."
                ),
            },
        ],
    }
