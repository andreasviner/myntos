"""On-demand domain accounts and extended NS 4102 accounts (not seeded on signup)."""

from __future__ import annotations

from myntos.domain.ledger.models import AccountType

from .constants import (
    ACCRUED_INTEREST_ACCOUNT,
    AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
    AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
    BROKER_BANK_ACCOUNT,
    DEFERRED_TAX_ASSET_ACCOUNT,
    DEFERRED_TAX_CHANGE_ACCOUNT,
    DEFERRED_TAX_LIABILITY_ACCOUNT,
    DIVIDEND_DISPOSITION_ACCOUNT,
    DIVIDEND_INCOME_ACCOUNT,
    DIVIDEND_PAYABLE_ACCOUNT,
    FAIR_VALUE_DECREASE_ACCOUNT,
    FAIR_VALUE_INCREASE_ACCOUNT,
    FINANCIAL_WRITEDOWN_ACCOUNT,
    GROUP_INTEREST_EXPENSE_ACCOUNT,
    HOLIDAY_PAY_EXPENSE_ACCOUNT,
    HOLIDAY_PAY_PAYABLE_ACCOUNT,
    IMPORT_INPUT_VAT_ACCOUNT,
    LONG_TERM_BONDS_ACCOUNT,
    LONG_TERM_SHARES_ACCOUNT,
    MARKET_BONDS_ACCOUNT,
    MARKET_SHARES_ACCOUNT,
    MORTGAGE_LOAN_ACCOUNT,
    NAV_PARENTAL_REFUND_ACCOUNT,
    NAV_REFUND_RECEIVABLE_ACCOUNT,
    NAV_SICK_PAY_REFUND_ACCOUNT,
    NON_MARKET_SHARES_ACCOUNT,
    OTHER_FINANCE_COST_ACCOUNT,
    OTHER_FINANCE_INCOME_ACCOUNT,
    OTHER_FINANCIAL_INSTRUMENTS_ACCOUNT,
    OTHER_INTEREST_EXPENSE_ACCOUNT,
    OTHER_LONG_TERM_LOAN_ACCOUNT,
    OTHER_SHORT_TERM_DEBT_ACCOUNT,
    OTP_EXPENSE_ACCOUNT,
    OTP_PAYABLE_ACCOUNT,
    PAYMENT_CLEARING_ACCOUNT,
    SECURITY_GAIN_ACCOUNT,
    SECURITY_LOSS_ACCOUNT,
    SHAREHOLDER_LOAN_ACCOUNT,
    SHORT_TERM_LOAN_ACCOUNT,
    SHORT_TERM_SHAREHOLDER_LOAN_ACCOUNT,
    SUPPLIER_PREPAYMENT_ACCOUNT,
    SUPPLIER_PREPAYMENT_ALT_ACCOUNT,
    SeedAccount,
)

# --- The accounts the depreciation voucher posts to (docs/anlegg.md) ---------------------
#
# Created the first time a depreciation voucher needs one, for any business,
# and never seeded: a company with no driftsmidler has no use for them. Listed
# with their grouping because the proposal's neighbour rule would put 6010 and
# 6015 on 6004 «Annen avskrivning», and the næringsspesifikasjon wants every
# depreciation of a varig driftsmiddel on 6000. 6020 (immaterielle eiendeler,
# goodwill, time-limited rights) is the one that belongs on 6004. Gains and
# losses on 3880 and 7880 and income from a negative saldo on 3895 are the
# list's own posts, which is why the numbers are those and not 3800 or 7800
# (myntos.domain.anlegg.rules).
ANLEGG_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        "3880",
        "Gevinst ved avgang av driftsmidler",
        AccountType.INNTEKT,
        "annenDriftsinntekt",
        "3880",
    ),
    SeedAccount(
        "3895", "Inntekt fra negativ saldo", AccountType.INNTEKT, "annenDriftsinntekt", "3895"
    ),
    SeedAccount(
        "6000",
        "Avskrivning på bygninger og anlegg",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6000",
    ),
    SeedAccount(
        "6010",
        "Avskrivning på transportmidler",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6000",
    ),
    SeedAccount(
        "6015",
        "Avskrivning på maskiner, inventar og utstyr",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6000",
    ),
    SeedAccount(
        "6020",
        "Avskrivning på immaterielle eiendeler",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6004",
    ),
    SeedAccount(
        "6050",
        "Nedskrivning av varige driftsmidler og immaterielle eiendeler",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6050",
    ),
    SeedAccount(
        "7880",
        "Tap ved avgang av driftsmidler",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7880",
    ),
)

ANLEGG_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {a.number: a for a in ANLEGG_ACCOUNTS}

# --- Accrual balance accounts (myntos.domain.periodisering) ----------------------
#
# Created on demand the first time an accrual schedule uses one of these default
# balance accounts, rather than seeded into every brand-new company. Skatteetaten's
# 2025-2026 grouping list has no separate 1700 post, so NS 4102 1700 maps to
# 1570 ("Andre kortsiktige krav/fordringer"), while 2900 and 2970 have their own
# posts under kortsiktigGjeld. Every pair is verified against myntos.saft.codes.
PERIODISERING_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        "1700",
        "Forskuddsbetalte kostnader",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1570",
    ),
    SeedAccount(
        "2900",
        "Forskudd fra kunder",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2900",
    ),
    SeedAccount(
        "2970",
        "Uopptjent inntekt",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2970",
    ),
)

PERIODISERING_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {
    a.number: a for a in PERIODISERING_ACCOUNTS
}

# --- Travel, employee outlays and ENK kjørebok accounts (myntos.domain.reise) ----
#
# Created on demand the first time a travel claim, outlay or ENK kjørebok posts
# to one of these NS 4102 numbers, rather than seeded into every new company.
# Reportable allowances (7100, 7130, 7150) group to næringsspesifikasjon post
# 7155 ("Reise-, diett- og bilgodtgjørelser, med opplysningsplikt"), while
# non-reportable meal receipts (7160, beside seeded 7140) group to 7165, ENK
# private car deduction (7080) maps to its own post 7080, and employee payables
# (2910) maps to kortsiktigGjeld/2910. Every pair is verified against
# myntos.saft.codes (naeringsspesifikasjon_2025_2026.csv).
REISE_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        "7100",
        "Bilgodtgjørelse, opplysningspliktig",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7155",
    ),
    SeedAccount(
        "7130",
        "Reisekostnad, opplysningspliktig",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7155",
    ),
    SeedAccount(
        "7150",
        "Diettkostnad, opplysningspliktig",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7155",
    ),
    SeedAccount(
        "7160",
        "Diettkostnad, ikke opplysningspliktig",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7165",
    ),
    SeedAccount(
        "7080",
        "Bruk av privat bil i næring (ENK)",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7080",
    ),
    SeedAccount(
        "2910",
        "Gjeld til ansatte (utlegg og reiseregninger)",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2910",
    ),
)

REISE_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {a.number: a for a in REISE_ACCOUNTS}

# --- Payroll accounts (myntos.domain.lonn) ---------------------------------------
#
# Created on demand the first time a company posts a payroll run, rather than
# seeded into every zero-employee company. Every pair is verified against
# Skatteetaten's 2025-2026 SAF-T grouping list (:mod:`myntos.saft.codes`).
# Note: 2950 Skyldig OTP / pensjon maps to kortsiktigGjeld/2949 («Skyldig lønn og
# feriepenger med mer»), NEVER 2950 (which is «Skyldige gjeldsrenter» in SAF-T).
# 1950 Skattetrekkskonto is intentionally absent: abolished from 2026-01-01.
LONN_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        HOLIDAY_PAY_EXPENSE_ACCOUNT,
        "Feriepenger",
        AccountType.KOSTNAD,
        "loennskostnad",
        "5000",
    ),
    SeedAccount(
        AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
        "Arbeidsgiveravgift av feriepenger",
        AccountType.KOSTNAD,
        "loennskostnad",
        "5400",
    ),
    SeedAccount(
        OTP_EXPENSE_ACCOUNT,
        "Obligatorisk tjenestepensjon (OTP)",
        AccountType.KOSTNAD,
        "loennskostnad",
        "5420",
    ),
    SeedAccount(
        AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
        "Påløpt arbeidsgiveravgift på feriepenger",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2770",
    ),
    SeedAccount(
        HOLIDAY_PAY_PAYABLE_ACCOUNT,
        "Skyldige feriepenger",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2949",
    ),
    SeedAccount(
        OTP_PAYABLE_ACCOUNT,
        "Skyldig OTP / pensjon",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2949",
    ),
    SeedAccount(
        NAV_REFUND_RECEIVABLE_ACCOUNT,
        "Krav på refusjon fra NAV",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1570",
    ),
    SeedAccount(
        NAV_SICK_PAY_REFUND_ACCOUNT,
        "Refusjon av sykepenger",
        AccountType.KOSTNAD,
        "loennskostnad",
        "5000",
    ),
    SeedAccount(
        NAV_PARENTAL_REFUND_ACCOUNT,
        "Refusjon av foreldrepenger og andre NAV-ytelser",
        AccountType.KOSTNAD,
        "loennskostnad",
        "5000",
    ),
)

LONN_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {a.number: a for a in LONN_ACCOUNTS}

# --- Supplier prepayment accounts (myntos.domain.leverandor.prepayments) ----------
#
# Created on demand when a company books a supplier advance payment on 1480
# (default) or 1570. Skatteetaten's 2025-2026 SAF-T list maps both current
# advance claims to balanseverdiForOmloepsmiddel/1570.
SUPPLIER_PREPAYMENT_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        SUPPLIER_PREPAYMENT_ACCOUNT,
        "Forskuddsbetaling til leverandører",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1570",
    ),
    SeedAccount(
        SUPPLIER_PREPAYMENT_ALT_ACCOUNT,
        "Andre kortsiktige fordringer / forskudd leverandører",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1570",
    ),
)

SUPPLIER_PREPAYMENT_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {
    a.number: a for a in SUPPLIER_PREPAYMENT_ACCOUNTS
}

# --- Loans and AS dividend accounts (myntos.domain.laan) -------------------------
#
# Created on demand the first time a company books a loan or an AS dividend
# decision on one of these NS 4102 accounts, rather than seeded into every new
# company. 2220, 7770, and 8150 are already in STANDARD_ACCOUNTS. Every
# GroupingCategory/GroupingCode pair is verified against Skatteetaten's
# 2025-2026 SAF-T list (:mod:`myntos.saft.codes`).
LAAN_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        MORTGAGE_LOAN_ACCOUNT,
        "Pantelån",
        AccountType.GJELD,
        "langsiktigGjeld",
        "2220",
    ),
    SeedAccount(
        SHAREHOLDER_LOAN_ACCOUNT,
        "Gjeld til eiere og styremedlemmer",
        AccountType.GJELD,
        "langsiktigGjeld",
        "2250",
    ),
    SeedAccount(
        OTHER_LONG_TERM_LOAN_ACCOUNT,
        "Annen langsiktig gjeld",
        AccountType.GJELD,
        "langsiktigGjeld",
        "2290",
    ),
    SeedAccount(
        SHORT_TERM_LOAN_ACCOUNT,
        "Kortsiktig gjeld til kredittinstitusjoner",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2380",
    ),
    SeedAccount(
        DIVIDEND_PAYABLE_ACCOUNT,
        "Avsatt utbytte",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2800",
    ),
    # Short-term debt to personal shareholders/owners (< 12 months); maps to
    # Skatteetaten's kortsiktigGjeld/2910 «Gjeld til ansatte og personlige eiere».
    SeedAccount(
        SHORT_TERM_SHAREHOLDER_LOAN_ACCOUNT,
        "Kortsiktig gjeld til eiere og styremedlemmer",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2910",
    ),
    # Accrued unpaid loan interest; uses 2960 because 2950 holds OTP_PAYABLE_ACCOUNT,
    # while mapping to Skatteetaten's kortsiktigGjeld/2950 «Skyldige gjeldsrenter».
    SeedAccount(
        ACCRUED_INTEREST_ACCOUNT,
        "Påløpte renter",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2950",
    ),
    SeedAccount(
        GROUP_INTEREST_EXPENSE_ACCOUNT,
        "Rentekostnad til foretak i samme konsern",
        AccountType.KOSTNAD,
        "finanskostnad",
        "8130",
    ),
    # NS 4102 account 8159 «Annen rentekostnad» (commonly used for interest on
    # shareholder/other non-bank loans) MUST map to Skatteetaten's finanskostnad/8150
    # «Annen rentekostnad» rather than SAF-T code 8159 («Annen garantikostnad»).
    SeedAccount(
        OTHER_INTEREST_EXPENSE_ACCOUNT,
        "Annen rentekostnad",
        AccountType.KOSTNAD,
        "finanskostnad",
        "8150",
    ),
    SeedAccount(
        DIVIDEND_DISPOSITION_ACCOUNT,
        "Avsatt utbytte",
        AccountType.KOSTNAD,
        "resultatDisponeringForSAF-T",
        "8800",
    ),
)

LAAN_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {a.number: a for a in LAAN_ACCOUNTS}

# --- Common NS 4102 accounts referenced by Kontohjelp and /kontoplan/ ------------
#
# Never seeded into a brand-new company (STANDARD_ACCOUNTS stays minimal so the
# starter chart does not overwhelm a small business), yet well-known NS 4102
# numbers that Norwegian companies regularly add on /kontoplan/ and look up in
# Kontohjelp (advance corporate tax 2540, representation 7350/7360, employee
# gifts 5900, overtime meals 5910, freight 6100, leasing 6400/6440, courses
# 6860, postage 6940, non-deductible fines 7798, etc.). Keeping them in
# KNOWN_ACCOUNTS gives both Kontohjelp and kontoplan.default_grouping the exact
# Skatteetaten 2025-2026 grouping pair without altering any seeded chart.
EXTENDED_NS4102_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        "1280",
        "Kontormaskiner o.l. (saldogruppe a)",
        AccountType.EIENDEL,
        "balanseverdiForAnleggsmiddel",
        "1280",
    ),
    # On-demand import input VAT control account used by customs declarations
    # (skatt_ekstra) and cleared onto 2740 by MVA settlement. Typed EIENDEL and
    # grouped to kortsiktigGjeld/2740 exactly like 2710 Inngående merverdiavgift.
    SeedAccount(
        IMPORT_INPUT_VAT_ACCOUNT,
        "Inngående merverdiavgift, innførsel",
        AccountType.EIENDEL,
        "kortsiktigGjeld",
        "2740",
    ),
    SeedAccount(
        OTHER_SHORT_TERM_DEBT_ACCOUNT,
        "Annen kortsiktig gjeld",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2990",
    ),
    SeedAccount(
        "5900",
        "Gaver til ansatte",
        AccountType.KOSTNAD,
        "loennskostnad",
        "5900",
    ),
    SeedAccount(
        "5910",
        "Kantinekostnad og overtidsmat",
        AccountType.KOSTNAD,
        "loennskostnad",
        "5900",
    ),
    SeedAccount(
        "5920",
        "Yrkesskadeforsikring og personalforsikring",
        AccountType.KOSTNAD,
        "loennskostnad",
        "5900",
    ),
    SeedAccount(
        "6100",
        "Frakt og transportkostnad ved salg",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6100",
    ),
    SeedAccount(
        "6390",
        "Renhold, renovasjon og andre lokalekostnader",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6395",
    ),
    SeedAccount(
        "6400",
        "Leie av maskiner, inventar og utstyr",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6400",
    ),
    SeedAccount(
        "6440",
        "Leasing og langtidsleie av bil",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6440",
    ),
    SeedAccount(
        "6540",
        "Inventar, ikke aktivert (under 30 000 kr)",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6500",
    ),
    SeedAccount(
        "6551",
        "Datautstyr og PC, ikke aktivert (under 30 000 kr)",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6500",
    ),
    SeedAccount(
        "6600",
        "Reparasjon og vedlikehold av bygninger",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6600",
    ),
    SeedAccount(
        "6620",
        "Reparasjon og vedlikehold av utstyr",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6695",
    ),
    SeedAccount(
        "6720",
        "Honorar for økonomisk og juridisk bistand (advokat)",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6700",
    ),
    SeedAccount(
        "6840",
        "Aviser, tidsskrifter og faglitteratur",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6995",
    ),
    SeedAccount(
        "6860",
        "Møte, kurs og oppdatering",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7700",
    ),
    SeedAccount(
        "6940",
        "Porto",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6995",
    ),
    SeedAccount(
        "7020",
        "Vedlikehold av bil",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7020",
    ),
    SeedAccount(
        "7040",
        "Forsikring og trafikkforsikringsavgift bil",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7040",
    ),
    SeedAccount(
        "7350",
        "Representasjon, fradragsberettiget",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7350",
    ),
    SeedAccount(
        "7360",
        "Representasjon, ikke fradragsberettiget",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7370",
    ),
    SeedAccount(
        "7400",
        "Kontingenter, fradragsberettiget",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7400",
    ),
    SeedAccount(
        "7410",
        "Kontingenter, ikke fradragsberettiget",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7490",
    ),
    SeedAccount(
        "7420",
        "Gaver, fradragsberettiget",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7420",
    ),
    SeedAccount(
        "7430",
        "Gaver, ikke fradragsberettiget",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7440",
    ),
    SeedAccount(
        "7798",
        "Annen kostnad, ikke fradragsberettiget",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7700",
    ),
)

EXTENDED_NS4102_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {
    a.number: a for a in EXTENDED_NS4102_ACCOUNTS
}

# --- Payment settlement and Z-report accounts (myntos.domain.oppgjor) ------------
#
# Created on demand the first time a company books card/Vipps clearing
# receivables (1580), rather than seeded into every brand-new company. Mapped to
# balanseverdiForOmloepsmiddel/1500 in Skatteetaten's 2025-2026 SAF-T grouping
# list (:mod:`myntos.saft.codes`), matching kontoplan.default_grouping("1580").
OPPGJOR_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        PAYMENT_CLEARING_ACCOUNT,
        "Fordringer på kortselskap og betalingsformidlere",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1500",
    ),
)

OPPGJOR_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {a.number: a for a in OPPGJOR_ACCOUNTS}

# --- Tax accounts (myntos.domain.avstemming.skatt_booking) -----------------------
#
# 2540 Forskuddsskatt joined STANDARD_ACCOUNTS so the cash-flow register can
# offer a dedicated forskuddsskatt category out of the box. Kept as an empty
# table here for import compatibility; legacy companies without 2540 still
# auto-seed it on demand from ACCOUNTS_BY_NUMBER / KNOWN_ACCOUNTS.
SKATT_ACCOUNTS: tuple[SeedAccount, ...] = ()

SKATT_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {a.number: a for a in SKATT_ACCOUNTS}

# --- Deferred tax accounts created on demand (myntos.domain.arsoppgjor.closing) --
#
# Created on demand when an AS records deferred tax (utsatt skatt / utsatt
# skattefordel) during årsavslutning. Every pair is verified against
# Skatteetaten's 2025-2026 SAF-T grouping list (naeringsspesifikasjon_2025_2026.csv):
# 1070 maps to balanseverdiForAnleggsmiddel/1070, 2120 to langsiktigGjeld/2120,
# and NS 4102 8320 («Endring i utsatt skatt») maps to skattekostnad/8321
# («Økning i utsatt skatt/nedgang i utsatt skattefordel på ordinært resultat»).
DEFERRED_TAX_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        DEFERRED_TAX_ASSET_ACCOUNT,
        "Utsatt skattefordel",
        AccountType.EIENDEL,
        "balanseverdiForAnleggsmiddel",
        "1070",
    ),
    SeedAccount(
        DEFERRED_TAX_LIABILITY_ACCOUNT,
        "Utsatt skatt",
        AccountType.GJELD,
        "langsiktigGjeld",
        "2120",
    ),
    SeedAccount(
        DEFERRED_TAX_CHANGE_ACCOUNT,
        "Endring i utsatt skatt",
        AccountType.KOSTNAD,
        "skattekostnad",
        "8321",
    ),
)

DEFERRED_TAX_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {
    a.number: a for a in DEFERRED_TAX_ACCOUNTS
}

# --- Securities, financial instruments, and 1960 broker/foreign cash accounts ---
#
# Created on demand the first time a company adds a broker/foreign bank account
# (1960 and its sub-accounts 1961..1969) or books a security purchase, sale,
# dividend, or fair-value adjustment under /verdipapirer/. Every pair is verified
# against Skatteetaten's 2025-2026 SAF-T grouping list (:mod:`myntos.saft.codes`).
VERDIPAPIR_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        BROKER_BANK_ACCOUNT,
        "Bankinnskudd utenlandsk valuta / meglerkonto",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1920",
    ),
    SeedAccount(
        LONG_TERM_SHARES_ACCOUNT,
        "Investeringer i aksjer og andeler",
        AccountType.EIENDEL,
        "balanseverdiForAnleggsmiddel",
        "1350",
    ),
    SeedAccount(
        LONG_TERM_BONDS_ACCOUNT,
        "Obligasjoner (langsiktige)",
        AccountType.EIENDEL,
        "balanseverdiForAnleggsmiddel",
        "1360",
    ),
    SeedAccount(
        NON_MARKET_SHARES_ACCOUNT,
        "Ikke-markedsbaserte aksjer og fondsandeler",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1800",
    ),
    SeedAccount(
        MARKET_SHARES_ACCOUNT,
        "Markedsbaserte aksjer og verdipapirfondsandeler",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1810",
    ),
    SeedAccount(
        MARKET_BONDS_ACCOUNT,
        "Markedsbaserte obligasjoner og sertifikater",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1830",
    ),
    SeedAccount(
        OTHER_FINANCIAL_INSTRUMENTS_ACCOUNT,
        "Andre finansielle instrumenter",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1880",
    ),
    SeedAccount(
        SECURITY_GAIN_ACCOUNT,
        "Gevinst ved realisasjon av aksjer og fondsandeler",
        AccountType.INNTEKT,
        "finansinntekt",
        "8074",
    ),
    SeedAccount(
        OTHER_FINANCE_INCOME_ACCOUNT,
        "Annen finansinntekt",
        AccountType.INNTEKT,
        "finansinntekt",
        "8079",
    ),
    SeedAccount(
        FAIR_VALUE_INCREASE_ACCOUNT,
        "Verdiøkning av finansielle instrumenter",
        AccountType.INNTEKT,
        "finansinntekt",
        "8080",
    ),
    SeedAccount(
        DIVIDEND_INCOME_ACCOUNT,
        "Utbytte og annen inntekt av investeringer",
        AccountType.INNTEKT,
        "finansinntekt",
        "8090",
    ),
    SeedAccount(
        FAIR_VALUE_DECREASE_ACCOUNT,
        "Verdireduksjon av finansielle instrumenter",
        AccountType.KOSTNAD,
        "finanskostnad",
        "8100",
    ),
    SeedAccount(
        FINANCIAL_WRITEDOWN_ACCOUNT,
        "Nedskrivning av finansielle eiendeler",
        AccountType.KOSTNAD,
        "finanskostnad",
        "8115",
    ),
    SeedAccount(
        SECURITY_LOSS_ACCOUNT,
        "Tap ved realisasjon av aksjer og fondsandeler",
        AccountType.KOSTNAD,
        "finanskostnad",
        "8174",
    ),
    SeedAccount(
        OTHER_FINANCE_COST_ACCOUNT,
        "Annen finanskostnad",
        AccountType.KOSTNAD,
        "finanskostnad",
        "8179",
    ),
)

VERDIPAPIR_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {a.number: a for a in VERDIPAPIR_ACCOUNTS}
