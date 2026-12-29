"""Constants, label dictionaries, and text normalization helpers for cash-flow import."""

from __future__ import annotations

import re
from decimal import Decimal

from myntos.core.brand import brand_name
from myntos.core.i18n import Language
from myntos.domain.ledger.cashflow import CashFlowDirection, CashFlowType

MAX_IMPORT_BYTES = 5 * 1024 * 1024  # 5 MiB ceiling
MAX_IMPORT_ROWS = 500
MAX_IMPORT_COLS = 256
MAX_IMPORT_SCANNED_ROWS = 20_000
_MAX_AMOUNT = Decimal("100000000000.00")
_SAFT_LONG_TEXT_MAX = 255
_DATA_VALIDATION_LAST_ROW = 503  # Row 4..503 = 500 data rows matching MAX_IMPORT_ROWS

_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
_SPACE_COLLAPSE_RE = re.compile(r"\s+")
_FOUR_DIGIT_ACCOUNT_RE = re.compile(r"^([1-8]\d{3})(?:$|\s*[-\u2013:(]|\s+[A-Za-zæøåÆØÅ])")
_LEADING_CODE_RE = re.compile(r"^(\d{1,2})(?:$|\s*[-\u2013:(]|\s+[A-Za-zæøåÆØÅ])")
_BARE_PERCENT_RE = re.compile(r"^\d+(?:[.,]\d+)?\s*%$")
_TRAILING_ACCOUNT_PARENS_RE = re.compile(r"\s*\(\d{4}\)\s*$")
_BRAND_SLUG_RE = re.compile(r"[^a-z0-9]+")

_NS_CONTENT_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_NS_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_DOC_RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL_OFFICE_DOC = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
_REL_WORKSHEET = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
_REL_STYLES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"

# Style indices matching _styles_xml().
_STYLE_BODY = 0
_STYLE_HEADER = 1
_STYLE_BANNER = 2
_STYLE_TIP = 3
_STYLE_MONEY = 4
_STYLE_NOTE = 5
_STYLE_EXAMPLE = 6
_STYLE_EXAMPLE_MONEY = 7

# Expected normalized header keys used to locate the real header row (skipping
# instruction banners in rows 1-2 of the downloadable template).
_EXPECTED_HEADERS = frozenset(
    {
        "dato",
        "date",
        "betalingsdato",
        "bilagsdato",
        "transaksjonsdato",
        "payment_date",
        "occurred_on",
        "retning",
        "direction",
        "inn_ut",
        "inn_eller_ut",
        "in_out",
        "kategori",
        "category",
        "hva_gjaldt_det",
        "typekode",
        "type_code",
        "beskrivelse",
        "description",
        "belop_inkl_mva",
        "belop",
        "amount_incl_vat",
        "amount",
        "mva_kode",
        "vat_code",
        "mva_belop",
        "vat_amount",
        "mva",
        "vat",
        "motpart",
        "counterparty",
        "betalt_via",
        "payment_method",
    }
)

_PREFERRED_SHEET_KEYWORDS = (
    "inn og ut",
    "in and out",
    "betalinger",
    "payments",
    "kontantstrom",
    "kontantstrøm",
    "cashflow",
)

_REFERENCE_SHEET_NAMES = frozenset(
    {
        "kategorier",
        "categories",
        "mva-koder",
        "mva koder",
        "vat codes",
        "veiledning",
        "instructions",
    }
)

_INN_TOKENS = frozenset(
    {
        "inn",
        "in",
        "penger inn",
        "money in",
        "innbetaling",
        "inntekt",
        "income",
        "salg",
        "sale",
        "credit",
        "kredit",
        "+",
    }
)
_UT_TOKENS = frozenset(
    {
        "ut",
        "out",
        "penger ut",
        "money out",
        "utbetaling",
        "utgift",
        "kostnad",
        "expense",
        "kjop",
        "kjøp",
        "purchase",
        "debit",
        "debet",
        "-",
    }
)
_CASH_METHOD_TOKENS = frozenset({"kontant", "kasse", "cash", "1900", "kontanter"})
_CREDIT_CARD_METHOD_TOKENS = frozenset(
    {
        "kredittkort",
        "credit card",
        "creditcard",
        "credit_card",
        "firmakort",
        "company card",
        "corporate card",
        "kort",
        "card",
        "visa",
        "mastercard",
        "eurocard",
        "amex",
        "cc",
        "2385",
    }
)
_BANK_METHOD_TOKENS = frozenset(
    {
        "bank",
        "bankkonto",
        "bank account",
        "bankkort",
        "debit",
        "debit card",
        "debetkort",
        "vipps",
        "overforing",
        "overføring",
        "transfer",
        "1920",
    }
)

# English labels for base cash-flow categories, used both when generating the
# English Excel template and when matching English category names on upload.
_EN_BASE_CATEGORY_LABELS: dict[str, str] = {
    # Money in
    "salg_hoy_sats": "Sales with 25% VAT",
    "salg_middels_sats": "Sales with 15% VAT",
    "salg_lav_sats": "Sales with 12% VAT",
    "salg_utenfor_loven": "Sales without VAT",
    "salg_unntatt_mva": "VAT-exempt sales (outside VAT Act)",
    "salg_eksport": "Export sales (abroad)",
    "salg_driftsmiddel": "Sale of fixed asset",
    "annen_inntekt": "Other income",
    "renteinntekt": "Interest income",
    "valutagevinst": "Foreign exchange gain",
    "mva_tilgode": "VAT refund from Skatteetaten",
    "kundefordring_oppgjor": "Accounts receivable settlement (account 1500)",
    "laneopptak": "New loan received",
    "egenkapitalinnskudd": "Owner deposit",
    # Money out
    "varekjop": "Purchase of goods",
    "mva_innforsel": "Import VAT paid (customs)",
    "fremmed_tjeneste": "Accounting, audit, and consulting",
    "lonn": "Employee salary",
    "arbeidsgiveravgift": "Employer's national insurance",
    "husleie": "Rent of premises",
    "strom": "Electricity and heating",
    "inventar": "Tools and equipment",
    "driftsmiddel": "Major asset purchase (driftsmiddel)",
    "kontorrekvisita": "Office supplies",
    "datakostnad": "Software and IT expenses",
    "telefon_internett": "Phone and internet",
    "bilkostnad": "Fuel and vehicle expenses",
    "reise": "Travel and accommodation",
    "markedsforing": "Advertising and marketing",
    "forsikring": "Insurance",
    "bankgebyr": "Bank and card fees",
    "rentekostnad": "Interest and loan costs",
    "valutatap": "Foreign exchange loss",
    "avdrag_lan": "Loan repayment",
    "kredittkort_oppgjor": "Credit card bill payment",
    "leverandorgjeld_oppgjor": "Accounts payable settlement (account 2400)",
    "mva_oppgjor": "VAT payment to Skatteetaten",
    "lonn_utbetaling": "Net salary paid (payable)",
    "forskuddstrekk": "Withholding tax paid",
    "arbeidsgiveravgift_oppgjor": "Employer national insurance paid (payable)",
    "forskuddsskatt": "Advance corporate tax",
    "skatt_oppgjor": "Corporate tax settlement / payable tax",
    "annen_kostnad": "Other operating expenses",
    "privatuttak": "Owner withdrawal",
    # Farming add-on (landbruk)
    "landbruk_melk": "Milk settlement",
    "landbruk_distriktstilskudd_melk": "Regional milk subsidy",
    "landbruk_slakt": "Slaughter settlement",
    "landbruk_distriktstilskudd_slakt": "Regional slaughter subsidy",
    "landbruk_livdyr": "Sale of livestock",
    "landbruk_korn": "Grain settlement and seed sales",
    "landbruk_grovfor_salg": "Sale of hay, straw, and roughage",
    "landbruk_poteter": "Sale of potatoes",
    "landbruk_gront": "Sale of vegetables, fruit, and berries",
    "landbruk_egg": "Sale of eggs and animal products",
    "landbruk_ull": "Sale of wool and hides",
    "landbruk_leiekjoring": "Contract farming for others",
    "landbruk_skogsvirke": "Timber settlement and firewood sales",
    "landbruk_tilskudd_areal": "Production subsidy: acreage",
    "landbruk_tilskudd_kulturlandskap": "Production subsidy: cultural landscape",
    "landbruk_tilskudd_husdyr": "Production subsidy: livestock",
    "landbruk_tilskudd_driftstilskudd": "Production subsidy: operations",
    "landbruk_tilskudd_beite": "Production subsidy: grazing",
    "landbruk_tilskudd_avloser": "Farm relief subsidy",
    "landbruk_tilskudd_miljo": "Environmental subsidy",
    "landbruk_tilskudd_annet": "Other farm subsidy",
    "landbruk_jordleie_inn": "Land and pasture rental income",
    "landbruk_jakt": "Hunting and fishing rental income",
    "landbruk_kvote_inn": "Milk quota rental income",
    "landbruk_erstatning": "Crop or livestock compensation",
    "landbruk_andel_utbetalt": "Cooperative share capital payout",
    "landbruk_skogfond_frigitt": "Forestry fund payout",
    "landbruk_trekk_avgift": "Deduction: marketing and research levy",
    "landbruk_trekk_andel": "Deduction: cooperative share deposit",
    "landbruk_trekk_skogfond": "Deduction: forestry fund",
    "landbruk_trekk_tilskudd": "Subsidy reduction or deductible",
    "landbruk_kraftfor": "Concentrate feed",
    "landbruk_grovfor_kjop": "Purchase of roughage and straw",
    "landbruk_annet_for": "Minerals and supplementary feed",
    "landbruk_gjodsel": "Fertilizer and lime",
    "landbruk_savarer": "Seeds and seed potatoes",
    "landbruk_plantevern": "Crop protection products",
    "landbruk_forbruksmateriell": "Bale wrap, bedding, and consumables",
    "landbruk_konservering": "Silage additives and preservation",
    "landbruk_veterinaer": "Veterinary services",
    "landbruk_medisin": "Animal medicine",
    "landbruk_semin": "Insemination and breeding fees",
    "landbruk_husdyrkontroll": "Livestock recording",
    "landbruk_leiekjoring_kjop": "Hired agricultural machinery work",
    "landbruk_avloser": "Farm relief worker",
    "landbruk_kjop_dyr": "Purchase of livestock",
    "landbruk_jordleie_ut": "Land and pasture lease",
    "landbruk_kvote_ut": "Milk quota lease",
}

# Common plain-language Norwegian and English shorthand names people type into spreadsheets.
_CATEGORY_ALIASES: dict[str, str] = {
    # Money in
    "salg": "salg_hoy_sats",
    "sales": "salg_hoy_sats",
    "salg 25": "salg_hoy_sats",
    "salg 25%": "salg_hoy_sats",
    "sales 25%": "salg_hoy_sats",
    "salg 15": "salg_middels_sats",
    "salg 15%": "salg_middels_sats",
    "sales 15%": "salg_middels_sats",
    "salg 12": "salg_lav_sats",
    "salg 12%": "salg_lav_sats",
    "sales 12%": "salg_lav_sats",
    "salg 0%": "salg_utenfor_loven",
    "salg uten mva": "salg_utenfor_loven",
    "sales without vat": "salg_utenfor_loven",
    "salg unntatt mva": "salg_unntatt_mva",
    "unntatt mva": "salg_unntatt_mva",
    "vat-exempt sales": "salg_unntatt_mva",
    "eksport": "salg_eksport",
    "export": "salg_eksport",
    "inntekt": "annen_inntekt",
    "income": "annen_inntekt",
    "other income": "annen_inntekt",
    "tilskudd": "annen_inntekt",
    "grant": "annen_inntekt",
    "renter inn": "renteinntekt",
    "interest income": "renteinntekt",
    "innskudd": "egenkapitalinnskudd",
    "eierinnskudd": "egenkapitalinnskudd",
    "owner deposit": "egenkapitalinnskudd",
    "kundefordring": "kundefordring_oppgjor",
    "kundefordringer": "kundefordring_oppgjor",
    "innbetaling kundefordring": "kundefordring_oppgjor",
    "konto 1500": "kundefordring_oppgjor",
    "1500": "kundefordring_oppgjor",
    "accounts receivable": "kundefordring_oppgjor",
    "receivable settlement": "kundefordring_oppgjor",
    "lan": "laneopptak",
    "loan": "laneopptak",
    # Money out
    "varer": "varekjop",
    "varekostnad": "varekjop",
    "goods": "varekjop",
    "cogs": "varekjop",
    "programvare": "datakostnad",
    "programvare og it-tjenester": "datakostnad",
    "it": "datakostnad",
    "it-kostnader": "datakostnad",
    "software": "datakostnad",
    "saas": "datakostnad",
    "hosting": "datakostnad",
    "server": "datakostnad",
    "kontor": "kontorrekvisita",
    "rekvisita": "kontorrekvisita",
    "office": "kontorrekvisita",
    "office supplies": "kontorrekvisita",
    "husleie": "husleie",
    "leie": "husleie",
    "rent": "husleie",
    "strom": "strom",
    "electricity": "strom",
    "telefon": "telefon_internett",
    "internett": "telefon_internett",
    "mobil": "telefon_internett",
    "phone": "telefon_internett",
    "internet": "telefon_internett",
    "reise": "reise",
    "reisekostnad": "reise",
    "travel": "reise",
    "bil": "bilkostnad",
    "drivstoff": "bilkostnad",
    "fuel": "bilkostnad",
    "car": "bilkostnad",
    "markedsforing": "markedsforing",
    "reklame": "markedsforing",
    "marketing": "markedsforing",
    "ads": "markedsforing",
    "annonsering": "markedsforing",
    "konsulent": "fremmed_tjeneste",
    "regnskap": "fremmed_tjeneste",
    "revisor": "fremmed_tjeneste",
    "advokat": "fremmed_tjeneste",
    "accounting": "fremmed_tjeneste",
    "consulting": "fremmed_tjeneste",
    "legal": "fremmed_tjeneste",
    "utstyr": "inventar",
    "verktoy": "inventar",
    "equipment": "inventar",
    "tools": "inventar",
    "forsikring": "forsikring",
    "insurance": "forsikring",
    "gebyr": "bankgebyr",
    "bankgebyr": "bankgebyr",
    "bank fee": "bankgebyr",
    "bank fees": "bankgebyr",
    "renter": "rentekostnad",
    "interest": "rentekostnad",
    "lonn": "lonn",
    "salary": "lonn",
    "payroll": "lonn",
    "nettolonn": "lonn_utbetaling",
    "utbetalt lonn": "lonn_utbetaling",
    "utbetalt skyldig nettolonn": "lonn_utbetaling",
    "lonnsutbetaling": "lonn_utbetaling",
    "net salary": "lonn_utbetaling",
    "salary payout": "lonn_utbetaling",
    "salary payment": "lonn_utbetaling",
    "uttak": "privatuttak",
    "privat": "privatuttak",
    "withdrawal": "privatuttak",
    "annet": "annen_kostnad",
    "diverse": "annen_kostnad",
    "other": "annen_kostnad",
    "other expense": "annen_kostnad",
    "other expenses": "annen_kostnad",
    "mva": "mva_oppgjor",
    "vat payment": "mva_oppgjor",
    "skyldig arbeidsgiveravgift": "arbeidsgiveravgift_oppgjor",
    "innbetalt skyldig arbeidsgiveravgift": "arbeidsgiveravgift_oppgjor",
    "aga payment": "arbeidsgiveravgift_oppgjor",
    "employer tax payment": "arbeidsgiveravgift_oppgjor",
    "forskuddsskatt": "forskuddsskatt",
    "advance tax": "forskuddsskatt",
    "restskatt": "skatt_oppgjor",
    "betalbar skatt": "skatt_oppgjor",
    "selskapsskatt": "skatt_oppgjor",
    "corporate tax": "skatt_oppgjor",
    "tax settlement": "skatt_oppgjor",
    "kredittkort": "kredittkort_oppgjor",
    "betaling av kredittkort": "kredittkort_oppgjor",
    "kredittkortregning": "kredittkort_oppgjor",
    "kredittkortbetaling": "kredittkort_oppgjor",
    "kortregning": "kredittkort_oppgjor",
    "credit card": "kredittkort_oppgjor",
    "credit card payment": "kredittkort_oppgjor",
    "credit card bill": "kredittkort_oppgjor",
    "credit card bill payment": "kredittkort_oppgjor",
    "card payment": "kredittkort_oppgjor",
    "leverandorgjeld": "leverandorgjeld_oppgjor",
    "betaling leverandorgjeld": "leverandorgjeld_oppgjor",
    "konto 2400": "leverandorgjeld_oppgjor",
    "2400": "leverandorgjeld_oppgjor",
    "accounts payable": "leverandorgjeld_oppgjor",
    "payable settlement": "leverandorgjeld_oppgjor",
}

_EN_TAX_DESCRIPTIONS: dict[str, str] = {
    "0": "No VAT (outside VAT scope or not VAT-registered)",
    "1": "Input VAT, standard rate (25%)",
    "11": "Input VAT, food and beverage rate (15%)",
    "12": "Input VAT, purchase of fish and marine resources (11.11%)",
    "13": "Input VAT, low rate (12%)",
    "14": "Import VAT deducted, standard rate (25%)",
    "15": "Import VAT deducted, food rate (15%)",
    "3": "Output VAT, standard rate (25%)",
    "31": "Output VAT, food and beverage rate (15%)",
    "32": "Output VAT, sale of fish and marine resources (11.11%)",
    "33": "Output VAT, low rate (12%)",
    "5": "Zero-rated domestic sales (exempt with right to deduct)",
    "51": "Sales of emissions allowances and gold to businesses (0%)",
    "52": "Zero-rated export sales outside Norway",
    "6": "Sales outside the Norwegian VAT Act",
    "81": "Import of goods, standard rate with deduction (25%)",
    "82": "Import of goods, standard rate without deduction (25%)",
    "83": "Import of goods, food rate with deduction (15%)",
    "84": "Import of goods, food rate without deduction (15%)",
    "85": "Import of goods, zero-rated (0%)",
    "86": "Services bought from abroad, reverse charge with deduction (25%)",
    "87": "Services bought from abroad, reverse charge without deduction (25%)",
    "88": "Services bought from abroad, low rate with deduction (12%)",
    "89": "Services bought from abroad, low rate without deduction (12%)",
    "91": "Domestic reverse charge with deduction (25%)",
    "92": "Domestic reverse charge without deduction (25%)",
}


_EN_BASE_CATEGORY_NOTES: dict[str, str] = {
    "salg_hoy_sats": "Ordinary taxable sales of goods and services (25% VAT).",
    "salg_middels_sats": "Food and beverages, and water/wastewater from 1 July 2025 (15% VAT).",
    "salg_lav_sats": "Passenger transport, lodging, cinema, museums, and sports events (12% VAT).",
    "salg_utenfor_loven": (
        "Sales without VAT on account 3100, e.g. zero-rated goods or ordinary sales before "
        "VAT registration. Counts towards the NOK 50,000 VAT threshold."
    ),
    "salg_unntatt_mva": (
        "Sales exempt from the VAT Act (Ch. 3), e.g. healthcare, education, culture, and "
        "real-estate rental. Does not count towards the NOK 50,000 VAT threshold."
    ),
    "salg_eksport": "Zero-rated export of goods and services. Must be reported on the VAT return.",
    "salg_driftsmiddel": ("Sale of a capitalised fixed asset booked against balance account 1250."),
    "annen_inntekt": "Grants, reimbursements, and other non-sales income. Check the VAT code.",
    "renteinntekt": "Financial services are exempt from VAT.",
    "valutagevinst": "Realised foreign exchange gain (financial income, outside VAT).",
    "mva_tilgode": "VAT refund from Skatteetaten settling an already filed VAT return (2740).",
    "kundefordring_oppgjor": (
        "Customer payment settling an open receivable on account 1500 without VAT."
    ),
    "laneopptak": "Loan proceeds received (balance-sheet liability on 2220, not income).",
    "egenkapitalinnskudd": "Owner's own funds contributed to the business (equity, not income).",
    "varekjop": "Goods for resale or direct inputs in production.",
    "mva_innforsel": (
        "Import VAT paid on customs/freight-forwarder invoice (code 14 standard, 15 food)."
    ),
    "fremmed_tjeneste": "Purchased accounting, audit, legal, and consulting services.",
    "lonn": "Direct salary expense (use Net salary paid if booked via the Payroll module).",
    "arbeidsgiveravgift": (
        "Direct employer national insurance expense (use payable category for Payroll runs)."
    ),
    "husleie": (
        "Premises rental is VAT-exempt by default; select code 1 if landlord charges 25% VAT."
    ),
    "strom": "Electricity and heating for business premises.",
    "inventar": "Tools and equipment below capitalisation threshold or under 3 years life.",
    "driftsmiddel": (
        "Capitalised asset from NOK 30,000 with >= 3 years useful life (balance account 1250)."
    ),
    "kontorrekvisita": "Office supplies and consumables.",
    "datakostnad": (
        "Software and IT subscriptions. Foreign suppliers normally require reverse-charge VAT."
    ),
    "telefon_internett": "Phone and internet expenses (remember taxable private-use rules).",
    "bilkostnad": (
        "No VAT deduction by default (passenger cars); select input VAT for class-2 vans/trucks."
    ),
    "reise": "Rates vary (12% transport/lodging, 25% meals, 0% foreign travel); choose code.",
    "markedsforing": "Advertising, websites, and marketing.",
    "forsikring": "Insurance services are exempt from VAT.",
    "bankgebyr": "Financial and card processing fees are exempt from VAT.",
    "rentekostnad": "Interest portion of loan payments (not principal repayments).",
    "valutatap": "Realised foreign exchange loss (financial cost, no VAT deduction).",
    "avdrag_lan": "Loan principal repayment (reduces liability on 2220, not an expense).",
    "kredittkort_oppgjor": "Payment settling the company credit-card liability on account 2385.",
    "leverandorgjeld_oppgjor": (
        "Supplier payment settling an open payable on account 2400 without VAT."
    ),
    "mva_oppgjor": "Payment of a filed VAT return to Skatteetaten (settles account 2740).",
    "lonn_utbetaling": "Payout of net salary settling payroll liability on account 2930.",
    "forskuddstrekk": "Payment of withheld employee income tax settling account 2600.",
    "arbeidsgiveravgift_oppgjor": (
        "Payment of accrued employer national insurance settling account 2770."
    ),
    "forskuddsskatt": "Advance corporate tax for AS (balance account 2540, no VAT).",
    "skatt_oppgjor": "Payment of assessed corporate tax settling account 2500.",
    "annen_kostnad": "Use only when no more specific operating-expense category fits.",
    "privatuttak": "Owner withdrawal for private use (equity 2060, not a deductible expense).",
    "landbruk_melk": "Milk delivered to dairy (25% VAT; record settlement deductions separately).",
    "landbruk_distriktstilskudd_melk": "Regional milk subsidy paid with price (25% VAT).",
    "landbruk_slakt": "Slaughter animals delivered (25% VAT; record deductions separately).",
    "landbruk_distriktstilskudd_slakt": "Regional slaughter subsidy paid with price (25% VAT).",
    "landbruk_livdyr": "Sale of live animals (25% VAT).",
    "landbruk_korn": "Grain settlement and seed sales (25% VAT).",
    "landbruk_grovfor_salg": "Sale of hay, straw, and roughage (25% VAT).",
    "landbruk_poteter": "Food potatoes 15% VAT (seed/feed potatoes 25%, code 3).",
    "landbruk_gront": "Food vegetables, fruit, and berries (15% VAT).",
    "landbruk_egg": "Food eggs and animal products 15% VAT (hatching eggs 25%, code 3).",
    "landbruk_ull": "Sale of wool and hides (25% VAT).",
    "landbruk_leiekjoring": "Contract agricultural machinery work for others (25% VAT).",
    "landbruk_skogsvirke": "Timber, firewood, and woodchips (25% VAT; log forestry fund line).",
    "landbruk_tilskudd_areal": "Acreage production subsidy (VAT-free, income in payout year).",
    "landbruk_tilskudd_kulturlandskap": "Cultural landscape subsidy (VAT-free, payout year).",
    "landbruk_tilskudd_husdyr": "Livestock production subsidy (VAT-free, payout year).",
    "landbruk_tilskudd_driftstilskudd": "Operations subsidy for dairy/beef (VAT-free).",
    "landbruk_tilskudd_beite": "Grazing production subsidy (VAT-free, payout year).",
    "landbruk_tilskudd_avloser": "Farm relief subsidy for holiday/leisure (VAT-free).",
    "landbruk_tilskudd_miljo": "Regional environmental and organic farming subsidies (VAT-free).",
    "landbruk_tilskudd_annet": "Other operating farm subsidies (VAT-free; not investment grants).",
    "landbruk_jordleie_inn": "Land/pasture rental income (VAT-exempt; code 3 if opted in).",
    "landbruk_jakt": "Hunting and fishing rights rental (25% VAT).",
    "landbruk_kvote_inn": "Milk quota rental income (25% VAT).",
    "landbruk_erstatning": "Crop or livestock compensation (VAT-free).",
    "landbruk_andel_utbetalt": "Cooperative share capital returned (asset 1355, not income).",
    "landbruk_skogfond_frigitt": "Forestry fund payout (taxable split handled in tax return).",
    "landbruk_trekk_avgift": "Marketing/research levy deducted from settlement (25% VAT).",
    "landbruk_trekk_andel": "Cooperative share deposit withheld (asset 1355, not expense).",
    "landbruk_trekk_skogfond": "Forestry fund deposit deducted by timber buyer (VAT-free).",
    "landbruk_trekk_tilskudd": "Subsidy deductible or reduction posted against subsidies.",
    "landbruk_kraftfor": "Concentrate feed (25% VAT).",
    "landbruk_grovfor_kjop": "Purchased roughage and straw (25% VAT).",
    "landbruk_annet_for": "Minerals and supplementary feed (25% VAT).",
    "landbruk_gjodsel": "Fertilizer and lime (25% VAT).",
    "landbruk_savarer": "Seeds and seed potatoes (25% VAT).",
    "landbruk_plantevern": "Crop protection products (25% VAT).",
    "landbruk_forbruksmateriell": "Bale wrap, bedding, and farm consumables (25% VAT).",
    "landbruk_konservering": "Silage additives and preservation (25% VAT).",
    "landbruk_veterinaer": "Veterinary services (25% VAT).",
    "landbruk_medisin": "Animal medicine (25% VAT).",
    "landbruk_semin": "Insemination and breeding fees (25% VAT).",
    "landbruk_husdyrkontroll": "Livestock recording and breeding levies (25% VAT).",
    "landbruk_leiekjoring_kjop": "Hired agricultural machinery work (25% VAT).",
    "landbruk_avloser": "Farm relief association invoice (select code 0 if VAT-free).",
    "landbruk_kjop_dyr": "Purchase of livestock (25% VAT).",
    "landbruk_jordleie_ut": "Land/pasture lease expense (VAT-exempt; code 1 if opted in).",
    "landbruk_kvote_ut": "Milk quota lease expense (25% VAT).",
}


def category_label_for_language(entry: CashFlowType, lang: Language) -> str:
    """Return a human-readable category label in ``nb`` or ``en``."""
    if lang != "en":
        return entry.label
    direct = _EN_BASE_CATEGORY_LABELS.get(entry.code)
    if direct is not None:
        return direct
    if entry.reverses is not None:
        base_en = _EN_BASE_CATEGORY_LABELS.get(entry.reverses)
        if base_en is not None:
            if entry.direction is CashFlowDirection.INN:
                return f"Refund: {base_en}"
            return f"Credit note: {base_en}"
    return entry.label


def _branded_note(note: str) -> str:
    brand = brand_name()
    return note if brand == "Myntos" else note.replace("Myntos", brand)


def category_note_for_language(entry: CashFlowType, lang: Language) -> str:
    """Return a category guidance note in ``nb`` or ``en``."""
    if lang != "en":
        return _branded_note(entry.note)
    direct = _EN_BASE_CATEGORY_NOTES.get(entry.code)
    if direct is not None:
        return _branded_note(direct)
    if entry.reverses is not None:
        base_en = _EN_BASE_CATEGORY_LABELS.get(entry.reverses)
        if base_en is not None:
            if entry.direction is CashFlowDirection.INN:
                return f"Supplier refund reversing {base_en.lower()} (same account and VAT side)."
            return f"Credit note reversing {base_en.lower()} (same account and VAT side)."
    return ""


def template_filename(lang: Language) -> str:
    """Download filename for the cash-flow Excel import template."""
    slug = _BRAND_SLUG_RE.sub("-", brand_name().lower()).strip("-") or "myntos"
    return f"{slug}-in-and-out-template.xlsx" if lang == "en" else f"{slug}-inn-og-ut-mal.xlsx"


def _fold(text: str) -> str:
    lowered = text.strip().lower()
    lowered = lowered.replace("æ", "ae").replace("ø", "o").replace("å", "a")
    return _SPACE_COLLAPSE_RE.sub(" ", lowered)


def _name_key(name: str) -> str:
    return _SPACE_COLLAPSE_RE.sub(" ", name.strip()).lower()
