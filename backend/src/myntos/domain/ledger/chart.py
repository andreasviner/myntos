"""The starter chart of accounts and VAT-code table for a new company.

Pure data. :mod:`myntos.domain.ledger.service` turns it into rows; nothing here
touches a database, so the whole table is inspectable in a test and in a REPL.

Two things are deliberately modest:

**The chart is a starting point, not a complete kontoplan.** It holds the
accounts the cash-flow register actually posts to (:mod:`.cashflow`) plus the
handful the double entry needs on the other side: bank, cash, the two VAT
accounts, equity. A business with payroll, inventory or fixed assets will add
accounts; the point of seeding is that a brand-new company can record its first
payment without first being asked to build a kontoplan.

**The næringsspesifikasjon mapping is checked against the published list.**
Since SAF-T v1.30 every account carries a ``GroupingCategory``/``GroupingCode``
pair instead of the old ``StandardAccountID``, and the code lists are
**year-versioned** by Skatteetaten (``github.com/Skatteetaten/saf-t``, folder
"Grouping Category Code 2025-2026", vendored as
:mod:`myntos.saft.codes`). Every pair below is in that list, and a test says so.

It was not always. The first version of this table followed the documented
*shape* without the list at hand, and half the pairs did not exist: the payroll
category was spelt ``lonnskostnad`` where the list says ``loennskostnad``, 4000
pointed at a post 4000 that is 4005, and every balance-sheet account said
``NA`` although the list has a post for each of them. ``NA`` is for accounts
that genuinely have no post; using it for a bank account hides the account from
anyone reading the file by category. Migration ``b7d40e2c9a15`` rewrote the rows
already seeded. When the list for a new year is published, check this table
against it before that year is exported, not after.

**This table is the seed, not the kontoplan.** Since the kontoplan became
editable (:mod:`.kontoplan`) a company may hold accounts that are not here, and
groupings a person chose rather than the ones below. Nothing may assume an
account's number is in :data:`ACCOUNTS_BY_NUMBER`, and a migration correcting
seeded groupings must leave rows with ``chosen_at`` set alone.
"""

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
TRAVEL_REPORTABLE_ACCOUNT = "7130"
TRAVEL_NON_REPORTABLE_ACCOUNT = "7140"
DIETT_REPORTABLE_ACCOUNT = "7150"
DIETT_NON_REPORTABLE_ACCOUNT = "7160"
ENK_PRIVATE_CAR_ACCOUNT = "7080"
PRIVATE_ACCOUNT = "2060"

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


# NS 4102-style numbering, trimmed to what the cash-flow register uses.
STANDARD_ACCOUNTS: tuple[SeedAccount, ...] = (
    # --- Balance sheet ---
    # Anskaffelser that are not costs. Over the beløpsgrense in skatteloven
    # § 14-40 a purchase with three years' life or more is an asset that is
    # written down over time, not an expense in the year it was bought, and
    # until this account existed the register had nowhere to put one.
    SeedAccount(
        "1250",
        "Inventar og utstyr",
        AccountType.EIENDEL,
        "balanseverdiForAnleggsmiddel",
        "1205",
    ),
    SeedAccount(
        "1500", "Kundefordringer", AccountType.EIENDEL, "balanseverdiForOmloepsmiddel", "1500"
    ),
    SeedAccount("1900", "Kontanter", AccountType.EIENDEL, "balanseverdiForOmloepsmiddel", "1900"),
    SeedAccount(
        "1920", "Bankinnskudd", AccountType.EIENDEL, "balanseverdiForOmloepsmiddel", "1920"
    ),
    # The share capital of an AS, which an opening balance brought in from
    # another system always carries and which nothing in the register ever
    # posts to. Without it the only place to put an aksjekapital of 30 000 was
    # 2050, which would let the year-end disposition cover a loss out of money
    # the company is not allowed to pay out.
    SeedAccount("2000", "Aksjekapital", AccountType.EGENKAPITAL, "egenkapital", "2000"),
    # "Positiv egenkapital". A company whose equity has gone negative belongs on
    # 2080 instead, and a static mapping cannot know which; the export check
    # says so when the closing balance is on the wrong side.
    SeedAccount("2050", "Annen egenkapital", AccountType.EGENKAPITAL, "egenkapital", "2050"),
    # The list has no post for an owner's drawings, because in the
    # næringsspesifikasjon they are not a balance of their own: they reduce
    # equity, which is what this account is closed against at year end.
    SeedAccount("2060", "Privatkonto", AccountType.EGENKAPITAL, "egenkapital", "2050"),
    # Udekket tap: the part of an AS's loss that the free equity on 2050 could
    # not cover. Kept apart from 2050 rather than letting 2050 go negative,
    # because the balance sheet has to show it as a deduction of its own, and
    # because a later year's profit covers it before anything reaches 2050.
    SeedAccount("2080", "Udekket tap", AccountType.EGENKAPITAL, "egenkapital", "2080"),
    SeedAccount(
        "2220", "Gjeld til kredittinstitusjoner", AccountType.GJELD, "langsiktigGjeld", "2220"
    ),
    # Short-term credit card liability shared by In and out (PaymentMethod.KREDITTKORT
    # and kredittkort_oppgjor) and Firmakort (/firmakort/). Maps to kortsiktigGjeld/2380
    # in Skatteetaten's SAF-T grouping list.
    SeedAccount(
        CREDIT_CARD_ACCOUNT,
        "Kredittkortgjeld",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2380",
    ),
    SeedAccount("2400", "Leverandørgjeld", AccountType.GJELD, "kortsiktigGjeld", "2400"),
    # Withheld tax is not the employer's money and never was. It sits here from
    # the day the salary is booked until it is paid on, which is what makes the
    # payment a settlement of a debt rather than a second payroll cost.
    # The tax an AS owes on the year's profit, booked at årsavslutning and paid
    # the year after. "Ikke fastsatt" because at 31 December it is still the
    # company's own estimate.
    SeedAccount(
        TAX_PAYABLE_ACCOUNT,
        "Betalbar skatt, ikke fastsatt",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2500",
    ),
    # Advance corporate tax paid by an AS before assessment, cleared against 2500
    # when the tax assessment arrives. Maps to kortsiktigGjeld/2500 because
    # Skatteetaten's 2025-2026 grouping list has no separate 2540 post.
    SeedAccount(
        ADVANCE_TAX_ACCOUNT,
        "Forskuddsskatt",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2500",
    ),
    SeedAccount("2600", "Forskuddstrekk", AccountType.GJELD, "kortsiktigGjeld", "2600"),
    # All three VAT accounts map to "Skyldig merverdiavgift", input VAT included
    # although it is an asset here: the næringsspesifikasjon asks for the net
    # amount owed, and Skatteetaten's own example file maps 2700 and 2710 the
    # same way.
    SeedAccount("2700", "Utgående merverdiavgift", AccountType.GJELD, "kortsiktigGjeld", "2740"),
    SeedAccount("2710", "Inngående merverdiavgift", AccountType.EIENDEL, "kortsiktigGjeld", "2740"),
    # Where a filed MVA-melding goes to be paid or refunded. Without it the
    # register had nowhere to put the payment, and the only categories that fit
    # were a cost (inventing a deduction on tax already deducted) or a private
    # withdrawal (making the company's VAT the owner's spending money).
    SeedAccount(
        "2740", "Oppgjørskonto merverdiavgift", AccountType.GJELD, "kortsiktigGjeld", "2740"
    ),
    SeedAccount(
        AGA_PAYABLE_ACCOUNT,
        "Skyldig arbeidsgiveravgift",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2770",
    ),
    SeedAccount(
        SALARY_PAYABLE_ACCOUNT,
        "Skyldig lønn",
        AccountType.GJELD,
        "kortsiktigGjeld",
        "2949",
    ),
    # --- Income ---
    SeedAccount(
        "3000", "Salgsinntekt, avgiftspliktig høy sats", AccountType.INNTEKT, "salgsinntekt", "3000"
    ),
    SeedAccount(
        "3010",
        "Salgsinntekt, avgiftspliktig middels sats",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3000",
    ),
    SeedAccount(
        "3020", "Salgsinntekt, avgiftspliktig lav sats", AccountType.INNTEKT, "salgsinntekt", "3000"
    ),
    SeedAccount(
        "3100",
        "Salgsinntekt, utenfor merverdiavgiftsloven",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3100",
    ),
    SeedAccount(
        "3120", "Salgsinntekt, utførsel (avgiftsfri)", AccountType.INNTEKT, "salgsinntekt", "3100"
    ),
    SeedAccount("3900", "Annen driftsinntekt", AccountType.INNTEKT, "annenDriftsinntekt", "3900"),
    SeedAccount("8050", "Renteinntekt", AccountType.INNTEKT, "finansinntekt", "8050"),
    # A post of its own ("Gevinst ved kursendring på valuta"). An earlier
    # version grouped it under 8050 on the belief that the list had no such
    # post; it does, and interest and currency gains are separate lines in the
    # næringsspesifikasjon.
    SeedAccount("8060", "Valutagevinst", AccountType.INNTEKT, "finansinntekt", "8060"),
    # --- Expenses ---
    # 4005, not 4000: the list has no post 4000, and 4005 is "Varekostnader
    # inklusiv endring i beholdningen", which is what Skatteetaten's own example
    # file maps 4000 to.
    SeedAccount("4000", "Varekjøp", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount("5000", "Lønn til ansatte", AccountType.KOSTNAD, "loennskostnad", "5000"),
    SeedAccount("5400", "Arbeidsgiveravgift", AccountType.KOSTNAD, "loennskostnad", "5400"),
    SeedAccount("6300", "Leie av lokaler", AccountType.KOSTNAD, "annenDriftskostnad", "6300"),
    SeedAccount("6340", "Lys, varme og strøm", AccountType.KOSTNAD, "annenDriftskostnad", "6340"),
    SeedAccount("6500", "Verktøy og inventar", AccountType.KOSTNAD, "annenDriftskostnad", "6500"),
    SeedAccount(
        "6700",
        "Fremmed tjeneste (regnskap, revisjon, juridisk)",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6700",
    ),
    # 6995 is "Kontorrekvisita, elektronisk kommunikasjon, porto med mer": one
    # post for office supplies and telephone both, so 6800 and 6900 share it.
    SeedAccount("6800", "Kontorrekvisita", AccountType.KOSTNAD, "annenDriftskostnad", "6995"),
    SeedAccount(
        "6810", "Datakostnad og programvare", AccountType.KOSTNAD, "annenDriftskostnad", "6350"
    ),
    SeedAccount("6900", "Telefon og internett", AccountType.KOSTNAD, "annenDriftskostnad", "6995"),
    SeedAccount(
        "7000", "Drivstoff og bilkostnad", AccountType.KOSTNAD, "annenDriftskostnad", "7000"
    ),
    # 7165 is travel *without* opplysningsplikt. Travel paid to employees as
    # allowances is 7155 and belongs on an account of its own when payroll
    # exists; what the register books here is tickets and hotels.
    SeedAccount("7140", "Reisekostnad", AccountType.KOSTNAD, "annenDriftskostnad", "7165"),
    SeedAccount(
        "7320", "Reklame og markedsføring", AccountType.KOSTNAD, "annenDriftskostnad", "7330"
    ),
    SeedAccount("7500", "Forsikringspremie", AccountType.KOSTNAD, "annenDriftskostnad", "7500"),
    # The MVA settlement's rounding to whole kroner (ROUNDING_ACCOUNT). A
    # company seeded before it existed gets it from this row the first time a
    # settlement has øre to put on it.
    SeedAccount("7740", "Øreavrunding", AccountType.KOSTNAD, "annenDriftskostnad", "7700"),
    SeedAccount("7770", "Bank- og kortgebyr", AccountType.KOSTNAD, "annenDriftskostnad", "7700"),
    SeedAccount("7790", "Annen driftskostnad", AccountType.KOSTNAD, "annenDriftskostnad", "7700"),
    # Where a customer's unpaid invoice goes when it is given up on, and where
    # the MVA-melding's «tap på krav» takes its basis from
    # (myntos.domain.mva.adjustments). A company seeded before it existed gets
    # it the first time it records one, from this row.
    SeedAccount("7830", "Tap på fordringer", AccountType.KOSTNAD, "annenDriftskostnad", "7830"),
    SeedAccount("8150", "Rentekostnad", AccountType.KOSTNAD, "finanskostnad", "8150"),
    # Its own post, "Tap ved kursendring på valuta"; see 8060.
    SeedAccount("8160", "Valutatap", AccountType.KOSTNAD, "finanskostnad", "8160"),
    # --- Tax and disposition (årsavslutning) ---
    # Only an AS books this: an enkeltpersonforetak is not a taxpayer, its owner
    # is, and the owner's tax is not a cost of the business.
    SeedAccount("8300", "Betalbar skatt", AccountType.KOSTNAD, "skattekostnad", "8300"),
    # The three disposition accounts. Typed as P&L, because that is where they
    # sit: they are the lines that bring the result to zero, which is what lets
    # the next year open its income and costs at nothing while the balance
    # sheet carries the result on equity. All three share Skatteetaten's one
    # post for it, "Disponering av årets overskudd/dekning av årets underskudd".
    #
    # 8800 is the ENK's, 8960 and 8990 the AS's: an enkeltpersonforetak has no
    # disposition to decide, the result simply is the owner's, while an AS
    # transfers to annen egenkapital and carries what that cannot cover as
    # udekket tap.
    SeedAccount(
        "8800",
        "Årsresultat overført egenkapital",
        AccountType.KOSTNAD,
        "resultatDisponeringForSAF-T",
        "8800",
    ),
    SeedAccount(
        "8960",
        "Overføringer annen egenkapital",
        AccountType.KOSTNAD,
        "resultatDisponeringForSAF-T",
        "8800",
    ),
    SeedAccount("8990", "Udekket tap", AccountType.KOSTNAD, "resultatDisponeringForSAF-T", "8800"),
)

ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {a.number: a for a in STANDARD_ACCOUNTS}

# --- The farming add-on (docs/landbruk.md) ---------------------------------------
#
# The accounts a farm needs that an ordinary business does not, added to a
# company's kontoplan when the add-on is switched on and never seeded into
# anyone else's. Myntos is for every business; a hairdresser's kontoplan must
# not open with «Kjøp av kraftfôr».
#
# **The numbers are NIBIO's.** Landbrukets kodesystem (NIBIO, version 1.3.6,
# December 2025) is the chart every farm program and every farm accountant uses,
# and the coding Tine, Nortura and Felleskjøpet put on their settlements
# through Landbrukets Dataflyt. NIBIO writes an account as department.account
# (20.3071 is milk in jordbruk); Myntos keeps NS 4102's four digits and the
# jordbruk department's numbers, so a farm accountant reads 3071 as milk
# without a translation table, and a later Dataflyt import maps one to one. The
# department becomes a næring dimension when the books need two næringer (see
# docs/landbruk.md, What is not built yet).
#
# Only NIBIO's leaf accounts, never a heading: 3010 is NIBIO's heading for
# potatoes and vegetables and the starter chart's «Salgsinntekt, avgiftspliktig
# middels sats», and the two must never meet. Forestry is the one place NIBIO's
# department numbers could not be kept: department 30 reuses 3010 and 3030 for
# timber, so timber goes on the jordbruk department's 3094 «Skogsvirke» instead.
#
# **The VAT a category defaults to follows the account's name**, and the names
# say the rate because the rate is the trap. Milk sold to the dairy, slaughter
# animals and grain are 25 %, not the 15 % for food: none of them is a
# næringsmiddel until the dairy, the slaughterhouse or the mill has processed it
# (Merverdiavgiftshåndboken M-5-2.4). NIBIO's own table says the same (O_S).
#
# Every pair below is in Skatteetaten's list, and a test says so.
LANDBRUK_ACCOUNTS: tuple[SeedAccount, ...] = (
    # --- Balance sheet ---
    # Bought milk quota is a right, capitalised and not depreciated unless its
    # value has plainly fallen (Skatte-ABC J-2-8.43).
    SeedAccount(
        "1010", "Melkekvote, kjøpt", AccountType.EIENDEL, "balanseverdiForAnleggsmiddel", "1020"
    ),
    # Saldogruppe h. Husdyrbygg (at least half the floor for animals) is
    # written down at 6 % rather than 4 % (skatteloven § 14-43 tredje ledd),
    # which is a matter for the asset register when it exists, not for the
    # account.
    SeedAccount(
        "1100",
        "Driftsbygninger (saldogruppe h)",
        AccountType.EIENDEL,
        "balanseverdiForAnleggsmiddel",
        "1115",
    ),
    SeedAccount(
        "1140", "Jordbrukseiendom", AccountType.EIENDEL, "balanseverdiForAnleggsmiddel", "1140"
    ),
    SeedAccount(
        "1200",
        "Traktorer, maskiner og redskap (saldogruppe d)",
        AccountType.EIENDEL,
        "balanseverdiForAnleggsmiddel",
        "1205",
    ),
    SeedAccount(
        "1230",
        "Vare- og lastebiler (saldogruppe c)",
        AccountType.EIENDEL,
        "balanseverdiForAnleggsmiddel",
        "1238",
    ),
    # Andelsinnskudd in Tine, Nortura or Felleskjøpet, deducted on the
    # settlements. An asset the member owns, not a cost: a settlement that
    # booked it as one would deduct money the farmer still has.
    SeedAccount(
        "1355",
        "Andeler i samvirke (Tine, Nortura, Felleskjøpet)",
        AccountType.EIENDEL,
        "balanseverdiForAnleggsmiddel",
        "1350",
    ),
    SeedAccount(
        "1400",
        "Lager av innkjøpt fôr, gjødsel og såvarer",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1400",
    ),
    # Livestock is omløpsmidler, not driftsmidler (skatteloven § 8-1 fjerde
    # ledd), valued at year end by the takseringsregler.
    SeedAccount(
        "1450", "Buskap (husdyr)", AccountType.EIENDEL, "balanseverdiForOmloepsmiddel", "1400"
    ),
    # Hay, silage and grain grown for the farm's own animals. A post of its own
    # in the næringsspesifikasjon, because it is income inventory but not
    # taxable formue (skatteloven § 4-2 første ledd h).
    SeedAccount(
        "1490",
        "Egenproduserte varer til eget bruk (fôr, såkorn)",
        AccountType.EIENDEL,
        "balanseverdiForOmloepsmiddel",
        "1401",
    ),
    # --- Sales ---
    SeedAccount("3001", "Salg av korn og frø (25 %)", AccountType.INNTEKT, "salgsinntekt", "3000"),
    SeedAccount(
        "3005", "Salg av høy, halm og grovfôr (25 %)", AccountType.INNTEKT, "salgsinntekt", "3000"
    ),
    SeedAccount("3011", "Salg av poteter (15 %)", AccountType.INNTEKT, "salgsinntekt", "3000"),
    SeedAccount(
        "3015", "Salg av grønnsaker og urter (15 %)", AccountType.INNTEKT, "salgsinntekt", "3000"
    ),
    SeedAccount("3021", "Salg av frukt (15 %)", AccountType.INNTEKT, "salgsinntekt", "3000"),
    SeedAccount("3025", "Salg av bær (15 %)", AccountType.INNTEKT, "salgsinntekt", "3000"),
    SeedAccount("3041", "Salg av slakt (25 %)", AccountType.INNTEKT, "salgsinntekt", "3000"),
    # Paid by the slaughterhouse with the settlement and taxed like the price
    # it tops up: NIBIO codes it O_S.
    SeedAccount(
        "3047", "Distriktstilskudd slakt (25 %)", AccountType.INNTEKT, "salgsinntekt", "3000"
    ),
    SeedAccount("3051", "Salg av livdyr (25 %)", AccountType.INNTEKT, "salgsinntekt", "3000"),
    SeedAccount("3071", "Salg av melk (25 %)", AccountType.INNTEKT, "salgsinntekt", "3000"),
    SeedAccount(
        "3073",
        "Distriktstilskudd og grunntilskudd melk (25 %)",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3000",
    ),
    SeedAccount(
        "3075",
        "Salg av egg og andre husdyrprodukter (15 %)",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3000",
    ),
    SeedAccount("3079", "Salg av ull og skinn (25 %)", AccountType.INNTEKT, "salgsinntekt", "3000"),
    SeedAccount(
        "3091", "Leiekjøring og maskinarbeid (25 %)", AccountType.INNTEKT, "salgsinntekt", "3000"
    ),
    # Forestry, on the jordbruk department's own account for skogsvirke (see
    # above): timber, massevirke, ved and flis alike.
    SeedAccount(
        "3094",
        "Salg av tømmer, ved og annet skogsvirke (25 %)",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3000",
    ),
    # --- Private uttak of the farm's own produce (domain/arsoppgjor/uttak.py) ---
    # NIBIO's uttak accounts, one per kind of produce, so the list behind the
    # voucher and the account read the same. Grouped «0 prosent mva»: a farm
    # on the yearly primærnæring melding takes them out VAT-free (mval. § 6-20
    # første ledd, FMVA § 6-20-1 første ledd), and § 6-20 is a fritak, which is
    # the zero rate. A farm on an alminnelig melding pays VAT on them and moves
    # the grouping to 3000 on /kontoplan/. (3170-3173 are NIBIO's kår, which
    # needs the a-melding and is not built.)
    SeedAccount(
        "3161",
        "Uttak av planteprodukter til privat bruk",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3100",
    ),
    SeedAccount(
        "3162", "Uttak av slakt til privat bruk", AccountType.INNTEKT, "salgsinntekt", "3100"
    ),
    SeedAccount(
        "3163",
        "Uttak av melk, egg og andre husdyrprodukter til privat bruk",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3100",
    ),
    SeedAccount(
        "3164",
        "Uttak av ved og virke fra egen skog til privat bruk",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3100",
    ),
    SeedAccount(
        "3166",
        "Uttak av stallplass og grovfôr til privat hest",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3100",
    ),
    # --- Tilskudd: outside VAT, income in the year they are paid out
    # (Skatte-ABC J-2-8.63.2), counted in the jordbruksfradrag basis ---
    SeedAccount(
        "3410",
        "Produksjonstilskudd, areal og planteproduksjon",
        AccountType.INNTEKT,
        "annenDriftsinntekt",
        "3400",
    ),
    SeedAccount(
        "3413", "Kulturlandskapstilskudd", AccountType.INNTEKT, "annenDriftsinntekt", "3400"
    ),
    SeedAccount(
        "3430",
        "Produksjonstilskudd, grovfôrareal",
        AccountType.INNTEKT,
        "annenDriftsinntekt",
        "3400",
    ),
    SeedAccount("3440", "Avløsertilskudd", AccountType.INNTEKT, "annenDriftsinntekt", "3400"),
    SeedAccount(
        "3442",
        "Tilskudd til avløsning ved sykdom",
        AccountType.INNTEKT,
        "annenDriftsinntekt",
        "3400",
    ),
    SeedAccount(
        "3450",
        "Produksjonstilskudd, husdyr",
        AccountType.INNTEKT,
        "annenDriftsinntekt",
        "3400",
    ),
    SeedAccount("3455", "Driftstilskudd melk", AccountType.INNTEKT, "annenDriftsinntekt", "3400"),
    SeedAccount(
        "3457", "Tilskudd til dyr på beite", AccountType.INNTEKT, "annenDriftsinntekt", "3400"
    ),
    SeedAccount(
        "3460",
        "Miljøtilskudd (RMP, økologisk)",
        AccountType.INNTEKT,
        "annenDriftsinntekt",
        "3400",
    ),
    SeedAccount("3490", "Andre tilskudd", AccountType.INNTEKT, "annenDriftsinntekt", "3400"),
    # Negative: the bunnfradrag Landbruksdirektoratet subtracts, and any
    # avkorting. Kept apart so the tilskudd above stay the amounts granted.
    SeedAccount(
        "3499",
        "Bunnfradrag og avkorting i tilskudd",
        AccountType.INNTEKT,
        "annenDriftsinntekt",
        "3400",
    ),
    # --- Rent ---
    # Exempt (merverdiavgiftsloven § 3-11 første ledd), unless the lessor has
    # registered voluntarily.
    SeedAccount(
        "3605",
        "Jordleie, beiteleie og forpaktning (uten mva)",
        AccountType.INNTEKT,
        "annenDriftsinntekt",
        "3600",
    ),
    # Taxable at 25 % (§ 3-11 annet ledd h), and outside the exemption for
    # land, which is the mistake this account is here to prevent.
    SeedAccount(
        "3631", "Utleie av jakt og fiske (25 %)", AccountType.INNTEKT, "annenDriftsinntekt", "3650"
    ),
    SeedAccount(
        "3675", "Utleie av melkekvote (25 %)", AccountType.INNTEKT, "annenDriftsinntekt", "3695"
    ),
    SeedAccount(
        "3901",
        "Erstatning for avlingsskade og tap av dyr",
        AccountType.INNTEKT,
        "annenDriftsinntekt",
        "3900",
    ),
    # Money paid out of the skogfondskonto is income (Skatte-ABC S-17-14.27),
    # of which only 15 % is taxed when it went to a qualifying purpose
    # (skatteloven § 8-2 annet ledd a). The split is the skattemelding's, so
    # the whole payout lands here. NIBIO's department 30 number, which in
    # Skatteetaten's list happens to be the post for tømmerkonto income; the
    # explicit pair below is what reaches the næringsspesifikasjon.
    SeedAccount(
        "3910",
        "Skogfond frigitt (utbetalt fra skogfondskonto)",
        AccountType.INNTEKT,
        "annenDriftsinntekt",
        "3900",
    ),
    # --- Costs ---
    SeedAccount("4001", "Såvarer og settepoteter", AccountType.KOSTNAD, "varekostnad", "4005"),
    # Feed is 25 %: it is not food for people (M-5-2.4).
    SeedAccount("4020", "Kraftfôr", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount("4030", "Grovfôr og halm", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount(
        "4040", "Annet fôr (mineraler, tilskuddsfôr)", AccountType.KOSTNAD, "varekostnad", "4005"
    ),
    # The year-end count's two other change accounts (domain/arsoppgjor/buskap.py),
    # beside 4690 for the livestock: bought stock is a varekostnad like what it
    # was bought as; the farm's own feed and grain is «endring i beholdningen
    # av egenproduserte varer», a post of its own.
    SeedAccount(
        "4090",
        "Beholdningsendring innkjøpt fôr, gjødsel og såvarer",
        AccountType.KOSTNAD,
        "varekostnad",
        "4005",
    ),
    SeedAccount(
        "4290",
        "Beholdningsendring egenproduserte varer (fôr, korn, poteter)",
        AccountType.KOSTNAD,
        "varekostnad",
        "4295",
    ),
    SeedAccount("4410", "Plantevernmidler", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount("4420", "Medisin til dyr", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount(
        "4430",
        "Forbruksmateriell (plast, strø, garn)",
        AccountType.KOSTNAD,
        "varekostnad",
        "4005",
    ),
    SeedAccount("4451", "Handelsgjødsel", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount("4457", "Kalk", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount("4480", "Konserveringsmidler", AccountType.KOSTNAD, "varekostnad", "4005"),
    # Services bought for the production, which NS 4102 keeps in class 4 and
    # the næringsspesifikasjon has no post of its own for. Varekostnad, beside
    # what they are spent on, is the nearest honest post; an accountant who
    # disagrees moves the grouping on /kontoplan/, which carries forward.
    SeedAccount("4521", "Veterinær", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount("4522", "Inseminering og sædavgift", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount("4531", "Husdyrkontroll", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount(
        "4559",
        "Kjøpt leiekjøring (pressing, tresking, jordarbeid)",
        AccountType.KOSTNAD,
        "varekostnad",
        "4005",
    ),
    # Hired labour, which is what the post is.
    SeedAccount("4570", "Avløserlag", AccountType.KOSTNAD, "varekostnad", "4500"),
    SeedAccount("4580", "Landbruksvikar", AccountType.KOSTNAD, "varekostnad", "4500"),
    SeedAccount("4600", "Kjøp av dyr til buskapen", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount("4690", "Beholdningsendring buskap", AccountType.KOSTNAD, "varekostnad", "4005"),
    SeedAccount(
        "6471",
        "Leie av jord og beite (uten mva)",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "6300",
    ),
    SeedAccount("6472", "Forpaktningsavgift", AccountType.KOSTNAD, "annenDriftskostnad", "6300"),
    SeedAccount("6475", "Leie av melkekvote", AccountType.KOSTNAD, "annenDriftskostnad", "6400"),
    # The skogfond share the buyer withholds from a timber settlement and pays
    # into the skogfondskonto: a deductible cost in the year of the sale
    # (Skatte-ABC S-17-14.27), outside VAT. NIBIO 30.7761.
    SeedAccount(
        "7761",
        "Avsetning til skogfond (trukket i tømmeroppgjør)",
        AccountType.KOSTNAD,
        "annenDriftskostnad",
        "7700",
    ),
)

LANDBRUK_ACCOUNTS_BY_NUMBER: dict[str, SeedAccount] = {a.number: a for a in LANDBRUK_ACCOUNTS}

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

#: Every account Myntos itself knows how to create: the starter chart, and the
#: add-ons'. What :func:`myntos.domain.ledger.kontoplan.ensure_seeded_account`
#: and the catalogue check read, so a category can point at an add-on account,
#: and what the grouping proposal reads for an exact number (a 4020 added by
#: anyone is varekostnad). The proposal's *neighbour* rule still reads only the
#: starter chart (``ACCOUNTS_BY_NUMBER``): a hairdresser adding a 4575 should
#: not be steered by a farm's avløserlag.
KNOWN_ACCOUNTS: dict[str, SeedAccount] = (
    ACCOUNTS_BY_NUMBER
    | LANDBRUK_ACCOUNTS_BY_NUMBER
    | ANLEGG_ACCOUNTS_BY_NUMBER
    | PERIODISERING_ACCOUNTS_BY_NUMBER
    | REISE_ACCOUNTS_BY_NUMBER
    | LONN_ACCOUNTS_BY_NUMBER
    | SUPPLIER_PREPAYMENT_ACCOUNTS_BY_NUMBER
    | LAAN_ACCOUNTS_BY_NUMBER
    | OPPGJOR_ACCOUNTS_BY_NUMBER
    | SKATT_ACCOUNTS_BY_NUMBER
    | DEFERRED_TAX_ACCOUNTS_BY_NUMBER
    | EXTENDED_NS4102_ACCOUNTS_BY_NUMBER
)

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
