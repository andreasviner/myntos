"""Account-number, journal, voucher-type, and seed record definitions for the chart of accounts."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from myntos.domain.ledger.models import (
    GROUPING_NOT_APPLICABLE,
    NON_REPORTABLE_STANDARD_TAX_CODES,
    AccountType,
)

# Accounts the posting logic refers to by name rather than by user choice.
BANK_ACCOUNT = "1920"
CASH_ACCOUNT = "1900"
# Defined alongside BANK_ACCOUNT/CASH_ACCOUNT rather than in kontoplan.py so
# CLI modules (such as ztl_sync) that import kontoplan before ledger.service
# never trigger a circular import at module load time.
PAYMENT_ACCOUNTS: frozenset[str] = frozenset({BANK_ACCOUNT, CASH_ACCOUNT})
CREDIT_CARD_ACCOUNT = "2385"
OUTPUT_VAT_ACCOUNT = "2700"
INPUT_VAT_ACCOUNT = "2710"
IMPORT_INPUT_VAT_ACCOUNT = "2711"
# Where a filed term's VAT waits to be paid (myntos.domain.mva.service, which
# names it SETTLEMENT_ACCOUNT, as do the SAF-T readers). Named here for the
# overview, which reads what is owed now off the three VAT accounts together.
VAT_SETTLEMENT_ACCOUNT = "2740"
# Where a filed term's øre go. The MVA-melding is whole kroner and the books are
# not, so the settlement puts the difference here and 2740 holds exactly what
# Skatteetaten assessed (myntos.domain.mva.melding). NS 4102's own number, the
# one Tripletex and Fiken settle against too.
ROUNDING_ACCOUNT = "7740"

# SAF-T BalanceAccountStructure: the GL account a party's sub-ledger settles
# against. Required on every customer and supplier, which is why the two are
# named here rather than chosen per party.
RECEIVABLES_ACCOUNT = "1500"
PAYABLES_ACCOUNT = "2400"

# Tax accounts created on demand (myntos.domain.avstemming.skatt_booking &
# myntos.domain.arsoppgjor.closing).
DEFERRED_TAX_ASSET_ACCOUNT = "1070"
DEFERRED_TAX_LIABILITY_ACCOUNT = "2120"
DEFERRED_TAX_CHANGE_ACCOUNT = "8320"

# Accounts used by invoice reminders (purring/inkassovarsel) and bad-debt
# write-offs (tap på fordring). Reminder fees (purregebyr) and statutory
# default interest (forsinkelsesrente) are exempt from VAT (merverdiavgiftsloven
# § 3-6 / erstatning) and land on 3900 and 8050; uncollectible receivables are
# written off to 7830.
REMINDER_FEE_ACCOUNT = "3900"
# Sales outside the scope of merverdiavgiftsloven (kap. 3 unntatt: healthcare,
# education, culture, real estate, financial services). Kept distinct from 3100
# (0 % zero-rated / pre-registration turnover within the VAT Act) so the
# rolling 12-month 50 000 kr registration threshold (mval § 2-1) excludes
# unntatt turnover accurately while Skatteetaten's næringsspesifikasjon post
# 3200 («Salg og uttak utenfor mva-loven») receives it directly.
EXEMPT_SALES_ACCOUNT = "3200"
INTEREST_INCOME_ACCOUNT = "8050"
BAD_DEBT_ACCOUNT = "7830"
# Customer overpayment advance liability (auto-seeded on demand from PERIODISERING_ACCOUNTS)
# and realized foreign-currency gain/loss accounts (NS 4102 standard).
CUSTOMER_ADVANCE_ACCOUNT = "2900"
OTHER_SHORT_TERM_DEBT_ACCOUNT = "2990"
FX_GAIN_ACCOUNT = "8060"
FX_LOSS_ACCOUNT = "8160"

# Payroll (lønn) NS 4102 accounts. Mandatory 1950 Skattetrekkskonto was abolished
# effective 2026-01-01 («Fremtidens innkreving»): withheld tax (2600) is paid
# directly to Skatteetaten (7694 05 24802) at latest the next Norwegian business
# day after payday, so 1950 is deliberately neither seeded nor posted to.
SALARY_EXPENSE_ACCOUNT = "5000"
HOLIDAY_PAY_EXPENSE_ACCOUNT = "5020"
AGA_EXPENSE_ACCOUNT = "5400"
AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT = "5401"
NAV_SICK_PAY_REFUND_ACCOUNT = "5800"
NAV_PARENTAL_REFUND_ACCOUNT = "5820"
OTP_EXPENSE_ACCOUNT = "5940"
NAV_REFUND_RECEIVABLE_ACCOUNT = "1579"
WITHHOLDING_TAX_ACCOUNT = "2600"
AGA_PAYABLE_ACCOUNT = "2770"
AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT = "2780"
SALARY_PAYABLE_ACCOUNT = "2930"
HOLIDAY_PAY_PAYABLE_ACCOUNT = "2940"
OTP_PAYABLE_ACCOUNT = "2950"

# Supplier prepayment NS 4102 accounts (created on demand on first use).
SUPPLIER_PREPAYMENT_ACCOUNT = "1480"
SUPPLIER_PREPAYMENT_ALT_ACCOUNT = "1570"

# The journal every cash-flow entry lands in. SAF-T wants entries grouped in
# journals; one is enough until there is more than one source of vouchers.
CASH_JOURNAL_ID = "KONTANT"
CASH_JOURNAL_DESCRIPTION = "Inn- og utbetalinger"
CASH_JOURNAL_TYPE = "bank"

# Issued sales documents land in their own journal rather than in the cash one.
# They are a different event: an invoice is revenue and a receivable on the day
# it is issued, while a payment is money moving, and the two are weeks apart. A
# shared journal would also make the bilagsnummer series interleave two sources.
SALES_JOURNAL_ID = "SALG"
SALES_JOURNAL_DESCRIPTION = "Utgående fakturaer"
SALES_JOURNAL_TYPE = "salg"

# Where a filed MVA-melding is settled: the period's 2700 and 2710 moved onto
# 2740 (myntos.domain.mva.service.post_settlement). A journal of its own because
# it is neither money moving nor a sale, and because the year's VAT figures have
# to be able to leave it out: summed in, a settled period reads as owing nothing
# while the amount still sits on 2740 waiting to be paid.
SETTLEMENT_JOURNAL_ID = "MVA"
SETTLEMENT_JOURNAL_DESCRIPTION = "Mva-oppgjør"
SETTLEMENT_JOURNAL_TYPE = "mva"
# The voucher type of a settlement, in that journal and wherever else one is
# posted: a term the previous program filed and settled comes across in the
# ``IMPORT`` journal with this type (myntos.saft.voucher_import), and has to be
# left out of the year's VAT figures exactly as Myntos's own are.
SETTLEMENT_VOUCHER_TYPE = "mva_avregning"

# The opening balance of a company whose earlier years were kept elsewhere
# (myntos.domain.arsoppgjor.opening). A journal of its own for two reasons. The
# SAF-T export reads it as the year's *opening* balance rather than as the
# year's movements, which is the only way the file's closing balance can equal
# its opening plus its transactions. And the register's year figures leave it
# out: the bank balance carried in from the old system is not money that came in
# this year.
OPENING_JOURNAL_ID = "IB"
OPENING_JOURNAL_DESCRIPTION = "Inngående balanse"
OPENING_JOURNAL_TYPE = "ib"

# The vouchers of the year so far, brought from the previous program's SAF-T
# file when a company moves in the middle of a year or runs both programs side
# by side (myntos.saft.voucher_import). A journal of its own, numbered as the old
# program numbered them, so «bilag 240» is the same voucher in both and can be
# looked up in the old program's archive, where its documentation stays. The
# register does not list it: it can read a voucher back only as one of its own
# categories, and these were booked by somebody else's rules.
IMPORT_JOURNAL_ID = "IMPORT"
IMPORT_JOURNAL_DESCRIPTION = "Bilag fra tidligere regnskapsprogram"
IMPORT_JOURNAL_TYPE = "import"
IMPORT_VOUCHER_TYPE = "importert"
IMPORT_VOUCHER_LABEL = "Bilag fra tidligere program"

# Årsavslutning: the tax cost and the disposition of the year's result
# (myntos.domain.arsoppgjor.closing). Its own journal so that a reopened year's
# closing vouchers, and their reversals, read as one event in the export.
CLOSING_JOURNAL_ID = "AVS"
CLOSING_JOURNAL_DESCRIPTION = "Årsavslutning"
CLOSING_JOURNAL_TYPE = "avs"

# The farm's year-end count of livestock and stock, and its list of private
# uttak (myntos.domain.arsoppgjor.buskap, .uttak). Each voucher is the posting
# of a stored list that documents it, and is corrected by posting a corrected
# list, so the register's reversal refuses both: undone from there, the voucher
# and its list would part. "telling" is seven characters, inside SAF-T's nine
# for a journal type (unlike "beholdning", which was ten and failed the XSD).
COUNT_JOURNAL_ID = "TELLING"
COUNT_JOURNAL_DESCRIPTION = "Telling av buskap og varelager ved årsslutt"
COUNT_JOURNAL_TYPE = "telling"
WITHDRAWAL_JOURNAL_ID = "UTTAK"
WITHDRAWAL_JOURNAL_DESCRIPTION = "Private uttak av egne produkter"
WITHDRAWAL_JOURNAL_TYPE = "uttak"

# Manual vouchers (manuelt bilag): accounts and debit/credit typed by a person,
# with no bank line, for what no register category describes: the accountant's
# year-end adjustments, accruals, reclassifications, corrections
# (myntos.domain.manuelt_bilag). A journal of its own because each voucher
# carries a written reason the others do not, and is reversed and corrected
# only from its own page, where that reason is asked for again; and because the
# register can read a voucher back only as one of its categories, which these
# are not. "manuelt" is seven characters, inside SAF-T's nine for a journal
# type.
MANUAL_JOURNAL_ID = "MANUELT"
MANUAL_JOURNAL_DESCRIPTION = "Manuelle bilag"
MANUAL_JOURNAL_TYPE = "manuelt"
MANUAL_VOUCHER_TYPE = "manuelt"
MANUAL_VOUCHER_LABEL = "Manuelt bilag"

# The year's depreciation from the anleggsregister (myntos.domain.anlegg.avskrivning):
# one voucher per year, dated its last day, whose lines are recorded per saldo
# beside it (fixed_asset_depreciation). A journal of its own because the next
# year's saldo is built on what this voucher posted, so it is corrected only
# from Anlegg, where the record and the voucher are reversed together; the
# register's reversal refuses it. "avskr" is inside SAF-T's nine characters.
DEPRECIATION_JOURNAL_ID = "AVSKR"
DEPRECIATION_JOURNAL_DESCRIPTION = "Avskrivninger"
DEPRECIATION_JOURNAL_TYPE = "avskr"
DEPRECIATION_VOUCHER_TYPE = "avskrivning"
ACCOUNTING_DEPRECIATION_VOUCHER_TYPE = "regnskapsmessig_avskrivning"
WRITEDOWN_VOUCHER_TYPE = "nedskrivning"

# A customer paying an issued invoice (myntos.domain.faktura.payments): the bank
# or cash account debited, 1500 credited, the 1500 line naming the invoice. In
# the cash journal with every other payment, because it is money that moved and
# belongs in the year's «inn» and in the bank reconciliation like the rest. Not
# a register category: the catalogue is what the KI reads a bilag into, and a
# category for 1500 would let it book a customer's payment without saying which
# invoice it paid, which is the half of the entry that matters.
INVOICE_PAYMENT_VOUCHER_TYPE = "innbetaling_faktura"
INVOICE_PAYMENT_VOUCHER_LABEL = "Innbetaling på faktura"

# Reminder fee and statutory default interest posted onto 1500 Kundefordringer
# (myntos.domain.faktura.reminders), linked via settles_document_pk so customer
# payments and kundespesifikasjon automatically include the accrued charges.
REMINDER_VOUCHER_TYPE = "purring"
REMINDER_VOUCHER_LABEL = "Purregebyr og forsinkelsesrente"

# Bad-debt write-off of an uncollectible sales invoice (tap på fordring, 7830),
# crediting 1500 with settles_document_pk and reclaiming proportional VAT on
# 2710 with vat_specification='tapPåKrav' when applicable (mval § 4-7).
BAD_DEBT_VOUCHER_TYPE = "tap_pa_fordring"
BAD_DEBT_VOUCHER_LABEL = "Tap på fordring"

# Refund paid back to a customer against an issued credit note: Dr 1500
# (settles_document_pk = credit_note.id, with customer party) / Cr 1920 or 1900,
# plus optional realized FX gain/loss on 8060/8160.
CREDIT_NOTE_REFUND_VOUCHER_TYPE = "refusjon_kreditnota"
CREDIT_NOTE_REFUND_VOUCHER_LABEL = "Utbetaling av kreditnota"

# Balanced 1500 Kundefordringer reallocation posted when an issued invoice's
# date is changed in one step (background credit note + replacement invoice):
# relieves standing customer payments off the credited invoice and applies them
# to the replacement invoice without touching 1920/1900 or bank reconciliation.
PAYMENT_REALLOCATION_VOUCHER_TYPE = "omforing_innbetaling"
PAYMENT_REALLOCATION_VOUCHER_LABEL = "Omføring av innbetaling"

# Unpaid supplier invoices and supplier credit notes (myntos.domain.leverandor):
# booked onto 2400 Leverandørgjeld when received, in their own journal so the
# purchase bilagsnummer series stays separate from cash payments and sales
# invoices. "kjop" is four characters, well inside SAF-T's nine-character limit.
PURCHASE_JOURNAL_ID = "KJOP"
PURCHASE_JOURNAL_DESCRIPTION = "Leverandørfakturaer"
PURCHASE_JOURNAL_TYPE = "kjop"
SUPPLIER_INVOICE_VOUCHER_TYPE = "leverandorfaktura"
SUPPLIER_CREDIT_NOTE_VOUCHER_TYPE = "leverandorkreditnota"

# Paying an open supplier invoice (or receiving a refund on a supplier credit
# note): 2400 debited, bank or cash credited, the 2400 line naming the supplier
# invoice (TransactionLine.settles_supplier_invoice_pk). Posted in the cash
# journal beside every other payment so it counts in the year's «ut» and can be
# matched to a bank line.
SUPPLIER_PAYMENT_VOUCHER_TYPE = "betaling_leverandor"
SUPPLIER_PAYMENT_VOUCHER_LABEL = "Betaling av leverandørfaktura"
SUPPLIER_PREPAYMENT_VOUCHER_TYPE = "forskuddsbetaling_leverandor"
SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE = "avregning_leverandorforskudd"
SUPPLIER_CREDIT_NOTE_OFFSET_VOUCHER_TYPE = "avregning_leverandorkreditnota"
FX_REVALUATION_VOUCHER_TYPE = "valutavurdering"
FX_REVALUATION_VOUCHER_LABEL = "Valutavurdering"

# Accruals (periodisering, myntos.domain.periodisering): spreading a prepaid
# cost or deferred income across monthly periods. Kept in its own journal so
# schedules and reversals are managed together on /periodisering/ and never
# confused with bank payments. "period" is six characters, inside SAF-T's
# nine-character limit for Journal/Type.
ACCRUAL_JOURNAL_ID = "PERIOD"
ACCRUAL_JOURNAL_DESCRIPTION = "Periodisering"
ACCRUAL_JOURNAL_TYPE = "period"
ACCRUAL_DEFERRAL_VOUCHER_TYPE = "periodisering_avsetning"
ACCRUAL_RELEASE_VOUCHER_TYPE = "periodisering_resultat"

# Travel claims, employee outlays and ENK mileage logbooks (myntos.domain.reise).
# Kept in its own journal so travel vouchers, payouts and reversals stay linked
# to their TravelClaim record and are reversed together with a written reason.
# "reise" is five characters, inside SAF-T's nine-character limit for Journal/Type.
REISE_JOURNAL_ID = "REISE"
REISE_JOURNAL_DESCRIPTION = "Reiseregninger og kjørebok"
REISE_JOURNAL_TYPE = "reise"
REISE_CLAIM_VOUCHER_TYPE = "reiseregning"
REISE_OUTLAY_VOUCHER_TYPE = "utlegg"
REISE_KJOREBOK_VOUCHER_TYPE = "kjorebok"
REISE_PAYOUT_VOUCHER_TYPE = "utbetaling_reise"

# Accounts used by travel claims, outlays and ENK kjørebok.
EMPLOYEE_PAYABLES_ACCOUNT = "2910"
CAR_ALLOWANCE_ACCOUNT = "7100"
TRAVEL_NON_REPORTABLE_ACCOUNT = "7140"
DIETT_REPORTABLE_ACCOUNT = "7150"
ENK_PRIVATE_CAR_ACCOUNT = "7080"
PRIVATE_ACCOUNT = "2060"

# Representation, customer meals, and gifts (auto-created on demand from
# EXTENDED_NS4102_ACCOUNTS so new companies keep deductible vs non-deductible
# accounts separated instead of falling back to 7790).
EMPLOYEE_GIFT_ACCOUNT = "5900"
REPRESENTATION_DEDUCTIBLE_ACCOUNT = "7350"
REPRESENTATION_NONDEDUCTIBLE_ACCOUNT = "7360"
GIFT_DEDUCTIBLE_ACCOUNT = "7420"
GIFT_NONDEDUCTIBLE_ACCOUNT = "7430"

# Payroll runs (lønnskjøringer, myntos.domain.lonn): one immutable voucher per
# posted run dated on payday, all lines VAT-free. Kept in its own journal so
# runs and reversals are managed together on /lonn/ and reconciled directly
# against Skatteetaten's A07 avstemmingsrapport. "lonn" is four characters,
# well inside SAF-T's nine-character limit for Journal/Type.
PAYROLL_JOURNAL_ID = "LONN"
PAYROLL_JOURNAL_DESCRIPTION = "Lønnskjøringer"
PAYROLL_JOURNAL_TYPE = "lonn"
PAYROLL_VOUCHER_TYPE = "lonnskjoring"
NAV_REFUND_ACCRUAL_VOUCHER_TYPE = "nav_refusjon_krav"
NAV_REFUND_PAYOUT_VOUCHER_TYPE = "nav_refusjon_utbetaling"

# Loans, amortization repayments, and AS dividends (myntos.domain.laan).
# Kept in its own journal so drawdowns, repayments, dividend provisions,
# dividend payouts, and their reversals stay tied to their loan/dividend
# records and are never accidentally reversed from the cashflow register.
# "laan" is four characters, inside SAF-T's nine-character Journal/Type limit.
LAAN_JOURNAL_ID = "LAAN"
LAAN_JOURNAL_DESCRIPTION = "Lån og utbytte"
LAAN_JOURNAL_TYPE = "laan"
LOAN_DRAWDOWN_VOUCHER_TYPE = "laan_utbetaling"
LOAN_EXPANSION_VOUCHER_TYPE = "laan_utvidelse"
LOAN_INSTALMENT_VOUCHER_TYPE = "laan_termin"
LOAN_EXTRA_REPAYMENT_VOUCHER_TYPE = "laan_ekstra_avdrag"
LOAN_INTEREST_VOUCHER_TYPE = "laan_renter"
DIVIDEND_PROVISION_VOUCHER_TYPE = "utbytte_avsetning"
DIVIDEND_PAYOUT_VOUCHER_TYPE = "utbytte_utbetaling"

# Accounts used by loans and AS dividends (myntos.domain.laan).
BANK_LOAN_ACCOUNT = "2220"
MORTGAGE_LOAN_ACCOUNT = "2240"
SHAREHOLDER_LOAN_ACCOUNT = "2255"
OTHER_LONG_TERM_LOAN_ACCOUNT = "2290"
SHORT_TERM_LOAN_ACCOUNT = "2380"
DIVIDEND_PAYABLE_ACCOUNT = "2800"
SHORT_TERM_SHAREHOLDER_LOAN_ACCOUNT = "2915"
# Accrued unpaid interest uses 2960 (never 2950, which holds OTP_PAYABLE_ACCOUNT)
# and maps to Skatteetaten's SAF-T post kortsiktigGjeld/2950 «Skyldige gjeldsrenter».
ACCRUED_INTEREST_ACCOUNT = "2960"
BANK_FEE_ACCOUNT = "7770"
GROUP_INTEREST_EXPENSE_ACCOUNT = "8130"
INTEREST_EXPENSE_ACCOUNT = "8150"
OTHER_INTEREST_EXPENSE_ACCOUNT = "8159"
DIVIDEND_DISPOSITION_ACCOUNT = "8920"

# Payment-service settlements (Vipps, Stripe, Klarna) and daily cash Z-reports
# (dagsoppgjør, myntos.domain.oppgjor). Posted as immutable balanced vouchers in
# journal BILAG so multi-rate sales, VAT, payment fees, clearing receivables
# (1580) and cash variances (7790/3900) stay auditable and reversible through
# normal voucher reversal. "diverse" is seven characters, inside SAF-T's nine-
# character limit for Journal/Type.
OPPGJOR_JOURNAL_ID = "BILAG"
OPPGJOR_JOURNAL_DESCRIPTION = "Betalings- og dagsoppgjør"
OPPGJOR_JOURNAL_TYPE = "diverse"
Z_REPORT_VOUCHER_TYPE = "dagsoppgjor"
Z_REPORT_VOUCHER_LABEL = "Dagsoppgjør (Z-rapport)"
PAYMENT_SETTLEMENT_VOUCHER_TYPE = "betalingsoppgjor"
PAYMENT_SETTLEMENT_VOUCHER_LABEL = "Betalingsoppgjør"

# Accounts used by payment-service settlements and daily cash Z-reports.
# 1580 is created on demand from OPPGJOR_ACCOUNTS; 2900 comes from
# PERIODISERING_ACCOUNTS; 1900, 1920, 3900, 7770 and 7790 are in STANDARD_ACCOUNTS.
PAYMENT_CLEARING_ACCOUNT = "1580"
PAYMENT_FEE_ACCOUNT = "7770"
CASH_VARIANCE_EXPENSE_ACCOUNT = "7790"
CASH_VARIANCE_INCOME_ACCOUNT = "3900"
GIFT_CARD_LIABILITY_ACCOUNT = "2900"

# Guided tax payments and annual tax settlements (forskuddsskatt and
# skatteoppgjør, myntos.domain.avstemming.skatt_booking): VAT-free immutable
# vouchers in the BILAG journal. "bilag" is five characters, well inside
# SAF-T's nine-character limit for Journal/Type.
TAX_JOURNAL_ID = "BILAG"
TAX_JOURNAL_DESCRIPTION = "Skatt og avstemming"
TAX_JOURNAL_TYPE = "bilag"
ADVANCE_TAX_VOUCHER_TYPE = "forskuddsskatt"
TAX_SETTLEMENT_VOUCHER_TYPE = "skatteoppgjor"

# Tax accounts used by guided forskuddsskatt and skatteoppgjør bookings.
# 2500, 2540, 8050, 8150, 8300, 1920 and 2060 are all in STANDARD_ACCOUNTS.
# 2540 maps to kortsiktigGjeld/2500 (Skatteetaten's 2025-2026 grouping list has
# no separate 2540 post).
TAX_PAYABLE_ACCOUNT = "2500"
ADVANCE_TAX_ACCOUNT = "2540"
TAX_EXPENSE_ACCOUNT = "8300"

# Owned securities, broker cash accounts (1960+), and account transfers
# (myntos.domain.verdipapirer). Kept in its own journal so purchases, sales,
# dividends, fair-value adjustments, and broker transfers stay linked to their
# security/transfer records and are reversed under /verdipapirer/ with a
# written explanation. "verd" is four characters, inside SAF-T's nine-character
# limit for Journal/Type.
VERDIPAPIR_JOURNAL_ID = "VERD"
VERDIPAPIR_JOURNAL_DESCRIPTION = "Verdipapirer og meglerkonto"
VERDIPAPIR_JOURNAL_TYPE = "verd"
VERDIPAPIR_BUY_VOUCHER_TYPE = "verdipapir_kjop"
VERDIPAPIR_SELL_VOUCHER_TYPE = "verdipapir_salg"
VERDIPAPIR_DIVIDEND_VOUCHER_TYPE = "verdipapir_utbytte"
VERDIPAPIR_VALUATION_VOUCHER_TYPE = "verdipapir_verdiendring"
VERDIPAPIR_TRANSFER_VOUCHER_TYPE = "kontooverforing"

# Standard NS 4102 accounts used by securities and non-domestic/broker cash
# accounts (created on demand via VERDIPAPIR_ACCOUNTS).
BROKER_BANK_ACCOUNT = "1960"
LONG_TERM_SHARES_ACCOUNT = "1350"
LONG_TERM_BONDS_ACCOUNT = "1360"
NON_MARKET_SHARES_ACCOUNT = "1800"
MARKET_SHARES_ACCOUNT = "1810"
MARKET_BONDS_ACCOUNT = "1830"
OTHER_FINANCIAL_INSTRUMENTS_ACCOUNT = "1880"
SECURITY_GAIN_ACCOUNT = "8074"
OTHER_FINANCE_INCOME_ACCOUNT = "8079"
FAIR_VALUE_INCREASE_ACCOUNT = "8080"
DIVIDEND_INCOME_ACCOUNT = "8090"
FAIR_VALUE_DECREASE_ACCOUNT = "8100"
FINANCIAL_WRITEDOWN_ACCOUNT = "8115"
SECURITY_LOSS_ACCOUNT = "8174"
OTHER_FINANCE_COST_ACCOUNT = "8179"

# VAT code meaning "no VAT treatment", the default for wages, interest,
# insurance and everything else outside the VAT system. Excluded from the
# MVA-melding by NON_REPORTABLE_STANDARD_TAX_CODES.
NO_VAT_CODE = "0"


@dataclass(frozen=True)
class SeedAccount:
    """One general ledger account, with its per-year grouping mapping."""

    number: str
    description: str
    account_type: AccountType
    # Balance-sheet accounts have no næringsspesifikasjon income post; SAF-T
    # prescribes "NA" rather than an empty element.
    grouping_category: str = GROUPING_NOT_APPLICABLE
    grouping_code: str = GROUPING_NOT_APPLICABLE


@dataclass(frozen=True)
class SeedTaxCode:
    """One internal VAT code, its standard code, and the rate it starts at."""

    code: str
    description: str
    standard_tax_code: str
    rate: Decimal
    # True for innførsel and for services bought abroad, where the VAT is not
    # *in* the amount on the invoice but computed on top of it.
    #
    # The arithmetic is genuinely different, which is why this is a flag and not
    # a rate. An ordinary 25 % purchase of 27 108,49 kroner is 21 686,79 of cost
    # and 5 421,70 of VAT carved out of the total the supplier charged. An
    # import of the same value is 27 108,49 of cost (the foreign seller charged
    # no Norwegian VAT) plus 6 777,12 the buyer both owes and (when deductible)
    # reclaims, posted to 2700 and 2710 so they cancel. Treating the second as
    # the first understates the cost by a fifth and invents a deduction nobody
    # was charged.
    reverse_charge: bool = False
    # Whether the buyer may reclaim what they just charged themselves. False for
    # imports serving something outside the VAT area, where the amount is owed
    # and not recovered, so only the 2700 side is posted.
    deductible: bool = True
    # True for codes 14 and 15: VAT paid at the border, usually on a bill from
    # the freight forwarder or Tolletaten. The whole amount on that bill *is*
    # the VAT. The goods themselves were paid to the foreign seller on another
    # voucher, so there is no basis to carve the VAT out of, and splitting the
    # bill as though it were an ordinary purchase would book four fifths of a
    # tax payment as a cost and deduct only the remaining fifth.
    vat_only: bool = False

    @property
    def is_reportable(self) -> bool:
        """False for the codes that must never reach the MVA-melding."""
        return self.standard_tax_code not in NON_REPORTABLE_STANDARD_TAX_CODES
