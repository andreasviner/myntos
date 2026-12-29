"""Cash-flow categories: the "type" the user picks when money moves.

A payment is not self-describing. The same 12 500 kroner leaving the bank
account is a deductible cost, a private withdrawal or a VAT settlement
depending on *what it was for*, and the difference is exactly what the
skattemelding and the næringsspesifikasjon are built from. So the register asks
for one thing the bank statement cannot tell it: the type.

Each type is a triple of decisions that would otherwise fall on the user:

1. **Which account** the amount is booked to, and through that account, which
   næringsspesifikasjon post it lands in (see :mod:`.chart` on the per-year
   ``GroupingCategory``/``GroupingCode`` mapping).
2. **Which VAT code** applies by default, which is what the MVA-melding
   aggregates over (``GROUP BY (mvaKode, spesifikasjon, sats)``).
3. **Which direction** money moves, so the double entry is built the right way
   round.

The default VAT code is a default, not a verdict. Rented premises may or may
not carry VAT depending on whether the landlord is voluntarily registered; a
car expense is deductible for a van and not for a passenger car; a purchase
abroad is reverse-charged. Every type therefore states its assumption in
``note`` and the caller may override the code; the UI shows the note next to
the choice. Guessing silently is what turns a bookkeeping tool into a liability.

This module is pure data and pure functions. The posting itself lives in
:mod:`myntos.domain.ledger.service`.
"""

from __future__ import annotations

from myntos.domain.ledger.chart import (
    ACCOUNTS_BY_NUMBER,
    ADVANCE_TAX_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    EXEMPT_SALES_ACCOUNT,
    KNOWN_ACCOUNTS,
    NO_VAT_CODE,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    TAX_CODES_BY_CODE,
    TAX_PAYABLE_ACCOUNT,
)
from myntos.domain.ledger.errors import UnknownCashFlowTypeError

from ._types import CashFlowDirection, CashFlowType
from .landbruk_types import FARM_TYPES as _FARM

#: The categories written out by hand. The reversals below are derived from
#: these, and never from each other: a refund of a kreditnota is a sale, which
#: the catalogue already has.
_BASE: tuple[CashFlowType, ...] = (
    # --- Money in ---
    CashFlowType(
        code="salg_hoy_sats",
        label="Salg med 25 % mva",
        direction=CashFlowDirection.INN,
        account_number="3000",
        default_tax_code="3",
        note="Vanlig avgiftspliktig salg av varer og tjenester.",
    ),
    CashFlowType(
        code="salg_middels_sats",
        label="Salg med 15 % mva",
        direction=CashFlowDirection.INN,
        account_number="3010",
        default_tax_code="31",
        note="Næringsmidler, og vann og avløp fra 1. juli 2025.",
    ),
    CashFlowType(
        code="salg_lav_sats",
        label="Salg med 12 % mva",
        direction=CashFlowDirection.INN,
        account_number="3020",
        default_tax_code="33",
        note="Persontransport, overnatting, kino, museer og idrettsarrangement.",
    ),
    CashFlowType(
        code="salg_utenfor_loven",
        label="Salg uten mva",
        direction=CashFlowDirection.INN,
        account_number="3100",
        default_tax_code="6",
        note=(
            "Salg uten beregnet mva på konto 3100, for eksempel avgiftsfri omsetning "
            "(bøker, aviser) eller vanlig salg før du er mva-registrert. Teller mot "
            "mva-grensen på 50 000 kr."
        ),
    ),
    CashFlowType(
        code="salg_unntatt_mva",
        label="Salg unntatt mva (utenfor mva-loven)",
        direction=CashFlowDirection.INN,
        account_number=EXEMPT_SALES_ACCOUNT,
        default_tax_code="6",
        note=(
            "Omsetning unntatt fra merverdiavgiftsloven (kap. 3), for eksempel "
            "helsetjenester, undervisning, kultur og utleie av fast eiendom. Teller "
            "ikke mot mva-grensen på 50 000 kr."
        ),
    ),
    CashFlowType(
        code="salg_eksport",
        label="Salg til utlandet (utførsel)",
        direction=CashFlowDirection.INN,
        account_number="3120",
        default_tax_code="52",
        note="Avgiftsfri utførsel av varer og tjenester. Skal rapporteres i mva-meldingen.",
    ),
    CashFlowType(
        code="salg_driftsmiddel",
        label="Salg av driftsmiddel",
        direction=CashFlowDirection.INN,
        # The same balance-sheet account the purchase went to. Selling used
        # equipment is not turnover: the money in is the asset leaving, and
        # booked to 3000 it would count as revenue while the thing sold stayed
        # on the balance sheet being depreciated.
        account_number="1250",
        default_tax_code="3",
        note=(
            "Salg av utstyr du har aktivert. Beløpet føres mot samme balansekonto (1250), "
            "så saldoen du avskriver går ned. Er salgssummen større enn det som står igjen "
            "på driftsmidlet, er differansen en gevinst som skal inntektsføres ved "
            "årsoppgjøret."
        ),
    ),
    CashFlowType(
        code="annen_inntekt",
        label="Annen inntekt",
        direction=CashFlowDirection.INN,
        account_number="3900",
        default_tax_code=NO_VAT_CODE,
        note="Tilskudd, refusjoner og annet som ikke er ordinært salg. Sjekk mva-koden selv.",
    ),
    CashFlowType(
        code="renteinntekt",
        label="Renteinntekt",
        direction=CashFlowDirection.INN,
        account_number="8050",
        default_tax_code=NO_VAT_CODE,
        note="Finansielle tjenester er unntatt merverdiavgift.",
    ),
    CashFlowType(
        code="valutagevinst",
        label="Valutagevinst",
        direction=CashFlowDirection.INN,
        account_number="8060",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Differansen når betalingen i kroner ble mindre enn fakturaen i utenlandsk "
            "valuta tilsa, fordi kursen endret seg. Dette er en finansinntekt og ikke et "
            "salg, så det skal ikke inn i mva-meldingen."
        ),
    ),
    CashFlowType(
        code="mva_tilgode",
        # Named for the melding rather than for the money, the same way its
        # money-out twin is, and for the same reason.
        label="Utbetaling av mva-melding fra Skatteetaten",
        direction=CashFlowDirection.INN,
        account_number="2740",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Utbetaling fra Skatteetaten når inngående mva var større enn utgående. Dette "
            "er ikke inntekt: meldingen er alt ført, og dette gjør bare opp den."
        ),
    ),
    CashFlowType(
        code="kundefordring_oppgjor",
        # Settles an open customer receivable on 1500 without a Myntos invoice
        # (for instance open receivables brought in through inngående balanse
        # or SAF-T import). Named explicitly with «Kundefordring» and «1500» so
        # bookkeepers find it immediately and the AI classifier never mistakes
        # an ordinary sales document for a balance-sheet settlement.
        label="Kundefordring (innbetaling, konto 1500)",
        direction=CashFlowDirection.INN,
        account_number=RECEIVABLES_ACCOUNT,
        default_tax_code=NO_VAT_CODE,
        note=(
            "Innbetaling fra en kunde som gjør opp en åpen kundefordring på konto 1500 uten mva, "
            "for eksempel fra inngående balanse. Velg kunden slik at kundereskontroen går i null. "
            "For fakturaer utstedt i Myntos fører du innbetalingen mot fakturaen i stedet."
        ),
    ),
    CashFlowType(
        code="laneopptak",
        label="Nytt lån",
        direction=CashFlowDirection.INN,
        account_number="2220",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Lånte penger inn på konto. Dette er ikke inntekt og skattlegges ikke: beløpet "
            "står som gjeld til det er nedbetalt. Avdragene føres som «Avdrag på lån»."
        ),
    ),
    CashFlowType(
        code="egenkapitalinnskudd",
        label="Innskudd fra eier",
        direction=CashFlowDirection.INN,
        account_number="2050",
        default_tax_code=NO_VAT_CODE,
        note="Egne penger inn i virksomheten. Dette er ikke inntekt og skattlegges ikke.",
    ),
    # --- Money out ---
    CashFlowType(
        code="varekjop",
        label="Varekjøp",
        direction=CashFlowDirection.UT,
        account_number="4000",
        default_tax_code="1",
        note="Varer for videresalg eller innsatsvarer i produksjonen.",
    ),
    CashFlowType(
        code="mva_innforsel",
        # Named for the bill people actually hold. The freight forwarder's
        # "tollpass" or Tolletaten's own bill is the only paper this payment
        # comes with, and "innførselsmerverdiavgift" is not a word anyone types.
        label="Mva betalt ved innførsel (tollpass)",
        direction=CashFlowDirection.UT,
        # Straight to inngående mva. The whole amount is the tax, so nothing
        # reaches the income statement; the goods themselves were a separate
        # payment to the seller abroad.
        account_number="2710",
        default_tax_code="14",
        note=(
            "Merverdiavgift du betalte da varene kom inn i landet, på regningen fra "
            "speditøren eller Tolletaten. Hele beløpet er avgift og føres til fradrag. "
            "Selve varene betalte du til selgeren, og de føres for seg. Er det mat og "
            "drikke, velg kode 15."
        ),
    ),
    CashFlowType(
        code="fremmed_tjeneste",
        label="Regnskap, revisjon og juridisk bistand",
        direction=CashFlowDirection.UT,
        account_number="6700",
        default_tax_code="1",
        note="Kjøpte tjenester fra andre næringsdrivende.",
    ),
    CashFlowType(
        code="lonn",
        label="Lønn til ansatte",
        direction=CashFlowDirection.UT,
        account_number="5000",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Kostnadsført lønn direkte ved utbetaling (når lønn ikke kjøres i Lønn-modulen). "
            "Har du kjørt lønn i Myntos, bruk «Utbetalt skyldig nettolønn» så gjelden på 2930 "
            "gjøres opp uten å kostnadsføre lønnen på nytt."
        ),
    ),
    CashFlowType(
        code="arbeidsgiveravgift",
        label="Arbeidsgiveravgift",
        direction=CashFlowDirection.UT,
        account_number="5400",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Kostnadsført arbeidsgiveravgift direkte ved betaling (når lønn ikke kjøres i "
            "Lønn-modulen). Har du kjørt lønn i Myntos, bruk «Innbetalt skyldig "
            "arbeidsgiveravgift» så gjelden på 2770 gjøres opp."
        ),
    ),
    CashFlowType(
        code="husleie",
        label="Leie av lokaler",
        direction=CashFlowDirection.UT,
        account_number="6300",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Utleie av fast eiendom er som hovedregel unntatt fra mva (mval. § 3-11), "
            "så standardvalget er uten mva. Står det 25 % mva på fakturaen fra en frivillig "
            "registrert utleier, velg kode 1 (25 % fradrag)."
        ),
    ),
    CashFlowType(
        code="strom",
        label="Strøm og oppvarming",
        direction=CashFlowDirection.UT,
        account_number="6340",
        default_tax_code="1",
        note="Strøm til næringslokaler.",
    ),
    CashFlowType(
        code="inventar",
        label="Verktøy og inventar",
        direction=CashFlowDirection.UT,
        account_number="6500",
        default_tax_code="1",
        note=(
            "Kjøp under beløpsgrensen, eller med kortere levetid enn tre år. "
            "Større og varige anskaffelser skal aktiveres og avskrives i stedet."
        ),
    ),
    CashFlowType(
        code="driftsmiddel",
        label="Større anskaffelse (driftsmiddel)",
        direction=CashFlowDirection.UT,
        # A balance-sheet account, which is the whole point: the money left, but
        # nothing was consumed. The value sits as an asset and reaches the
        # income statement over the following years as avskrivning.
        account_number="1250",
        default_tax_code="1",
        note=(
            "Kjøp fra 30 000 kroner som skal vare i tre år eller mer: maskiner, utstyr, "
            "inventar. Føres ikke som kostnad nå, men aktiveres og avskrives (skatteloven "
            "§ 14-40). Registrer driftsmidlet under Anlegg; avskrivningen føres derfra."
        ),
    ),
    CashFlowType(
        code="kontorrekvisita",
        label="Kontorrekvisita",
        direction=CashFlowDirection.UT,
        account_number="6800",
        default_tax_code="1",
        note="Rekvisita og forbruksmateriell til kontoret.",
    ),
    CashFlowType(
        code="datakostnad",
        label="Programvare og datakostnad",
        direction=CashFlowDirection.UT,
        account_number="6810",
        default_tax_code="1",
        note=(
            "Abonnementer og programvare. Utenlandske leverandører fakturerer ofte "
            "uten norsk mva, og da gjelder omvendt avgiftsplikt."
        ),
    ),
    CashFlowType(
        code="telefon_internett",
        label="Telefon og internett",
        direction=CashFlowDirection.UT,
        account_number="6900",
        default_tax_code="1",
        note="Husk at privat bruk skal fordelsbeskattes.",
    ),
    CashFlowType(
        code="bilkostnad",
        label="Drivstoff og bilkostnad",
        direction=CashFlowDirection.UT,
        account_number="7000",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Standardvalget er uten fradrag, fordi personbil ikke gir fradragsrett. "
            "For varebil klasse 2 og lastebil kan du velge inngående mva."
        ),
    ),
    CashFlowType(
        code="reise",
        label="Reise og opphold",
        direction=CashFlowDirection.UT,
        account_number="7140",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Satsene varierer: persontransport og overnatting har 12 %, "
            "servering 25 %, utenlandsreiser ingen norsk mva. Velg koden selv."
        ),
    ),
    CashFlowType(
        code="markedsforing",
        label="Reklame og markedsføring",
        direction=CashFlowDirection.UT,
        account_number="7320",
        default_tax_code="1",
        note="Annonsering, nettsider og profilering.",
    ),
    CashFlowType(
        code="forsikring",
        label="Forsikring",
        direction=CashFlowDirection.UT,
        account_number="7500",
        default_tax_code=NO_VAT_CODE,
        note="Forsikringstjenester er unntatt merverdiavgift.",
    ),
    CashFlowType(
        code="bankgebyr",
        label="Bank- og kortgebyr",
        direction=CashFlowDirection.UT,
        account_number="7770",
        default_tax_code=NO_VAT_CODE,
        note="Finansielle tjenester er unntatt merverdiavgift.",
    ),
    CashFlowType(
        code="rentekostnad",
        label="Renter og lånekostnad",
        direction=CashFlowDirection.UT,
        account_number="8150",
        default_tax_code=NO_VAT_CODE,
        note="Rentedelen av et avdrag. Selve avdraget er nedbetaling av gjeld, ikke kostnad.",
    ),
    CashFlowType(
        code="valutatap",
        label="Valutatap",
        direction=CashFlowDirection.UT,
        account_number="8160",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Differansen når betalingen i kroner ble større enn fakturaen i utenlandsk "
            "valuta tilsa, fordi kursen endret seg. Dette er en finanskostnad og ikke et "
            "kjøp: det gir ingen fradragsrett for mva og skal ikke inn i mva-meldingen."
        ),
    ),
    CashFlowType(
        code="avdrag_lan",
        label="Avdrag på lån",
        direction=CashFlowDirection.UT,
        # Gjeld, not kostnad. The money left, but nothing was consumed: the debt
        # went down. Booked as a cost it would deduct the same money twice, once
        # when the loan bought something and again when it was repaid.
        account_number="2220",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Nedbetaling av selve lånet. Dette er ikke en kostnad og gir ikke fradrag: "
            "gjelden går ned og resultatet er uberørt. Rentedelen av terminbeløpet føres "
            "for seg som «Renter og lånekostnad»."
        ),
    ),
    CashFlowType(
        code="kredittkort_oppgjor",
        label="Betaling av kredittkort",
        direction=CashFlowDirection.UT,
        # Clears 2385 Kredittkortgjeld built up by credit card purchases without
        # double-counting expenses or VAT. Shares 2385 with /firmakort/.
        account_number=CREDIT_CARD_ACCOUNT,
        default_tax_code=NO_VAT_CODE,
        note=(
            "Betaling av kredittkortregningen fra bankkonto. Kjøpene og eventuell mva er "
            "allerede ført da de ble betalt med kredittkort, så dette gjør bare opp "
            "kredittkortgjelden på konto 2385 uten mva."
        ),
    ),
    CashFlowType(
        code="leverandorgjeld_oppgjor",
        # Symmetric twin of kundefordring_oppgjor for clearing open supplier
        # payables on 2400 brought in via inngående balanse or SAF-T import.
        label="Leverandørgjeld (betaling, konto 2400)",
        direction=CashFlowDirection.UT,
        account_number=PAYABLES_ACCOUNT,
        default_tax_code=NO_VAT_CODE,
        note=(
            "Betaling til en leverandør som gjør opp åpen leverandørgjeld på konto 2400 uten mva, "
            "for eksempel fra inngående balanse. Velg leverandøren slik at leverandørreskontroen "
            "går i null. For leverandørfakturaer registrert i Myntos fører du betalingen mot "
            "leverandørfakturaen i stedet."
        ),
    ),
    CashFlowType(
        code="mva_oppgjor",
        # "Betalt merverdiavgift" was the first label and it was a trap. The
        # classifier is shown labels and nothing else, and that one reads as
        # "VAT that was paid", which describes every purchase invoice in the
        # catalogue. Brønnøysundregistrene's registreringsgebyr came back as
        # this category three runs out of three: a government body, 0 % mva on
        # the face of it, and a label that seemed to fit. Booked here the 6 825
        # kroner would land on 2740 and leave the income statement entirely.
        label="Oppgjør av mva-melding til Skatteetaten",
        direction=CashFlowDirection.UT,
        account_number="2740",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Innbetaling av en mva-melding til Skatteetaten. Beløpet er avgift som alt er "
            "ført på 2700 og 2710, ikke en ny kostnad, og skal ikke med i en ny melding."
        ),
    ),
    CashFlowType(
        code="lonn_utbetaling",
        label="Utbetalt skyldig nettolønn",
        direction=CashFlowDirection.UT,
        account_number="2930",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Utbetaling av nettolønn fra bankkonto etter en bokført lønnskjøring. Lønnskostnaden "
            "er allerede ført i lønnskjøringen, så dette gjør bare opp gjelden på 2930."
        ),
    ),
    CashFlowType(
        code="forskuddstrekk",
        label="Innbetalt forskuddstrekk",
        direction=CashFlowDirection.UT,
        account_number="2600",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Skattetrekket du holdt tilbake fra lønnen og nå betaler videre. Kostnaden ble "
            "ført med lønnen, så dette gjør bare opp gjelden. Arbeidsgiveravgiften har sin "
            "egen type."
        ),
    ),
    CashFlowType(
        code="arbeidsgiveravgift_oppgjor",
        label="Innbetalt skyldig arbeidsgiveravgift",
        direction=CashFlowDirection.UT,
        account_number="2770",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Innbetaling av arbeidsgiveravgift til Skatteetaten når avgiften allerede er "
            "beregnet i en lønnskjøring eller hentet inn fra tidligere regnskap. Gjør opp "
            "gjelden på 2770 uten å kostnadsføre den på nytt."
        ),
    ),
    CashFlowType(
        code="forskuddsskatt",
        label="Forskuddsskatt",
        direction=CashFlowDirection.UT,
        account_number=ADVANCE_TAX_ACCOUNT,
        default_tax_code=NO_VAT_CODE,
        note=(
            "Innbetaling av forskuddsskatt for aksjeselskap. Dette er ikke en driftskostnad "
            "og har ikke mva: beløpet føres i balansen på konto 2540 og avregnes mot fastsatt "
            "skatt når skatteoppgjøret kommer. For enkeltpersonforetak er skatt privat og "
            "føres som «Uttak til eier» (2060)."
        ),
    ),
    CashFlowType(
        code="skatt_oppgjor",
        label="Betalt restskatt / betalbar skatt",
        direction=CashFlowDirection.UT,
        account_number=TAX_PAYABLE_ACCOUNT,
        default_tax_code=NO_VAT_CODE,
        note=(
            "Innbetaling av fastsatt betalbar skatt eller restskatt for aksjeselskap. "
            "Skattekostnaden er allerede avsatt i årsavslutningen, så dette gjør opp "
            "skattegjelden på konto 2500 uten mva."
        ),
    ),
    CashFlowType(
        code="annen_kostnad",
        label="Annen driftskostnad",
        direction=CashFlowDirection.UT,
        account_number="7790",
        default_tax_code="1",
        note="Bruk denne bare når ingen av de andre passer. Den sier lite til Skatteetaten.",
    ),
    CashFlowType(
        code="privatuttak",
        label="Uttak til eier",
        direction=CashFlowDirection.UT,
        account_number="2060",
        default_tax_code=NO_VAT_CODE,
        note=(
            "Penger tatt ut av virksomheten til privat bruk. Dette er ikke en "
            "kostnad og gir ikke fradrag."
        ),
    ),
)


#: Money-out categories that get no refund counterpart, and why.
#:
#: ``privatuttak`` is equity and already has its own money-in twin
#: (``egenkapitalinnskudd``): an owner putting money back in is a deposit, not a
#: refund of a withdrawal. ``avdrag_lan``, ``mva_oppgjor`` and ``valutatap`` are
#: out for the same reason: ``laneopptak``, ``mva_tilgode`` and
#: ``valutagevinst`` are the other side of each of them, written out by hand
#: because none of the three is a *reversal*: money borrowed is not a refund of
#: an instalment, and a krone gained on the exchange rate is not a krone given
#: back.
#:
#: ``lonn``, ``arbeidsgiveravgift`` and ``forskuddstrekk`` are left out on
#: purpose. Money coming back on payroll is almost never a reversal of the cost:
#: refusjon av sykepenger and feriepenger belong on their own income account,
#: and a category that credited 5000 would quietly understate salaries in the
#: a-melding and the næringsspesifikasjon. A real reversal of a wrongly paid
#: salary is a correction of the voucher, which the register already does
#: properly.
#:
#: The farm's four deductions are lines of a settlement, not purchases, and a
#: "refund" of one is not a thing that happens: the levy and the bunnfradrag are
#: never paid back, and a share paid back is ``landbruk_andel_utbetalt``, written
#: out because it is the cooperative returning capital, not a refund. Money
#: coming back from the skogfond is ``landbruk_skogfond_frigitt``, for the same
#: reason.
_NO_REFUND = frozenset(
    {
        "privatuttak",
        "lonn",
        "lonn_utbetaling",
        "arbeidsgiveravgift",
        "arbeidsgiveravgift_oppgjor",
        "forskuddstrekk",
        "avdrag_lan",
        "kredittkort_oppgjor",
        "leverandorgjeld_oppgjor",
        "mva_oppgjor",
        "forskuddsskatt",
        "skatt_oppgjor",
        "valutatap",
        "landbruk_trekk_avgift",
        "landbruk_trekk_andel",
        "landbruk_trekk_skogfond",
        "landbruk_trekk_tilskudd",
    }
)

#: Money-in categories that get no kreditnota counterpart, and why.
#:
#: A kreditnota reverses a *sale*, so only the sales rows have one. The rest of
#: the money-in catalogue is either not a sale at all (``renteinntekt``,
#: ``valutagevinst``, ``egenkapitalinnskudd``, ``laneopptak``, ``mva_tilgode``)
#: or is one whose reversal already exists under another name:
#: ``salg_driftsmiddel`` cancelled is the asset coming back, which is
#: ``refusjon_driftsmiddel``, and pointing a second category at 1250 would let
#: the same event be booked two ways.
#:
#: On a farm the settlements are sales and keep their kreditnota (a dairy does
#: correct a settlement). Tilskudd, rent, compensation and the two balance
#: movements are not: a tilskudd clawed back is ``landbruk_trekk_tilskudd``,
#: and the rest is money nobody "credits".
_NO_CREDIT_NOTE = frozenset(
    {
        "renteinntekt",
        "valutagevinst",
        "egenkapitalinnskudd",
        "laneopptak",
        "mva_tilgode",
        "kundefordring_oppgjor",
        "salg_driftsmiddel",
        "landbruk_tilskudd_areal",
        "landbruk_tilskudd_kulturlandskap",
        "landbruk_tilskudd_husdyr",
        "landbruk_tilskudd_driftstilskudd",
        "landbruk_tilskudd_beite",
        "landbruk_tilskudd_avloser",
        "landbruk_tilskudd_miljo",
        "landbruk_tilskudd_annet",
        "landbruk_jordleie_inn",
        "landbruk_jakt",
        "landbruk_kvote_inn",
        "landbruk_erstatning",
        "landbruk_andel_utbetalt",
        "landbruk_skogfond_frigitt",
    }
)


def _refund_of(cost: CashFlowType) -> CashFlowType:
    """The money-in twin of one cost category.

    Derived rather than written out, so the account and the VAT code cannot
    drift from the purchase the refund reverses. That drift is the whole risk
    here: a refund booked to a different account than its purchase leaves both
    the cost and the deduction overstated, and nothing in the books says so.
    """
    reverses_vat = cost.default_tax_code != NO_VAT_CODE
    deduction = " Fradraget for inngående mva reverseres i samme føring." if reverses_vat else ""
    return CashFlowType(
        code=f"refusjon_{cost.code}",
        label=f"Refusjon: {cost.label.lower()}",
        direction=CashFlowDirection.INN,
        # The same account the purchase went to, which is what makes this a
        # reduction of that cost rather than income of its own.
        account_number=cost.account_number,
        default_tax_code=cost.default_tax_code,
        note=(
            f"Penger tilbake på noe som ble ført som «{cost.label}». Beløpet føres mot "
            f"samme konto ({cost.account_number}), så kostnaden går ned."
            f"{deduction}"
        ),
        reverses=cost.code,
        # A twin belongs to whatever its original belongs to: a refund of
        # kraftfôr is a farm category exactly as kraftfôr is.
        segment=cost.segment,
    )


def _credit_note_of(sale: CashFlowType) -> CashFlowType:
    """The money-out twin of one sales category: a kreditnota to a customer.

    The mirror of :func:`_refund_of`, and derived for the same reason. What it
    adds is the other half of a rule the register could not express: bokføringsloven
    forbids editing a posted sales document, so a cancelled sale is a kreditnota
    that reverses it (see :mod:`myntos.domain.faktura`). Paying the customer back
    had to be recorded here as *something*, and every money-out category on offer
    was a cost: filing a returned sale under "Annen driftskostnad" leaves the
    turnover standing and the output VAT owed on it with it.
    """
    reverses_vat = sale.default_tax_code != NO_VAT_CODE
    tax = " Den utgående mvaen på salget reverseres i samme føring." if reverses_vat else ""
    return CashFlowType(
        code=f"kreditnota_{sale.code}",
        label=f"Kreditnota: {sale.label.lower()}",
        direction=CashFlowDirection.UT,
        account_number=sale.account_number,
        default_tax_code=sale.default_tax_code,
        note=(
            f"Penger tilbake til en kunde på noe som ble ført som «{sale.label}». Beløpet "
            f"føres mot samme konto ({sale.account_number}), så inntekten går ned."
            f"{tax}"
        ),
        reverses=sale.code,
        segment=sale.segment,
    )


def _with_twins(base: tuple[CashFlowType, ...]) -> tuple[CashFlowType, ...]:
    """``base``, then its refunds, then its kreditnotaer."""
    return (
        base
        + tuple(
            _refund_of(entry)
            for entry in base
            if entry.direction is CashFlowDirection.UT and entry.code not in _NO_REFUND
        )
        + tuple(
            _credit_note_of(entry)
            for entry in base
            if entry.direction is CashFlowDirection.INN and entry.code not in _NO_CREDIT_NOTE
        )
    )


# Every business's categories first and the add-ons' after, so the order an
# ordinary company sees is exactly the order it always saw.
_TYPES: tuple[CashFlowType, ...] = _with_twins(_BASE) + _with_twins(_FARM)

CASH_FLOW_TYPES: dict[str, CashFlowType] = {entry.code: entry for entry in _TYPES}


def get_type(code: str) -> CashFlowType:
    """Look up a cash-flow type, or raise :class:`UnknownCashFlowTypeError`."""
    try:
        return CASH_FLOW_TYPES[code]
    except KeyError as error:
        raise UnknownCashFlowTypeError(f"ukjent type: {code!r}") from error


#: Organisation forms that are separate legal entities and therefore have no
#: personal private account (2060 Privatkonto). Owners take money out through
#: payroll (/lonn/), approved dividends (/laan/), or documented expense
#: reimbursements rather than ENK-style ``privatuttak``.
NON_PRIVATE_ACCOUNT_FORMS: frozenset[str] = frozenset(
    {"AS", "ASA", "SA", "NUF", "STI", "FLI", "BA", "BRL", "BBL", "IKS", "KF", "SF", "KS"}
)

PRIVATE_WITHDRAWAL_TYPE_CODE = "privatuttak"


def allows_private_withdrawal(organisation_form: str | None) -> bool:
    """Whether ``organisation_form`` may use 2060 Privatkonto / ``privatuttak``.

    Sole proprietorships (ENK), partnerships (ANS, DA), private profiles
    (PRIVAT), and companies without a registered organisation form may use
    ``privatuttak``. Separate legal entities (AS, ASA, SA, NUF, STI, FLI, etc.)
    have no private account.
    """
    form = (organisation_form or "").strip().upper()
    return form not in NON_PRIVATE_ACCOUNT_FORMS


def private_withdrawal_refusal_message(organisation_form: str | None) -> str:
    """Norwegian Bokmål refusal message when a separate legal entity attempts ``privatuttak``."""
    form = (organisation_form or "").strip().upper() or "AS"
    return (
        f"Et {form} er en egen juridisk person og har ikke privatkonto (2060). "
        "Uttak til eier føres i stedet som lønn under Lønn (/lonn/), vedtatt utbytte "
        "under Lån og utbytte (/laan/), eller et aksjonærlån som må innrapporteres."
    )


def types_for(
    direction: CashFlowDirection | None = None,
    *,
    segments: frozenset[str] = frozenset(),
    organisation_form: str | None = None,
) -> list[CashFlowType]:
    """The catalogue, optionally narrowed to one direction and legal form.

    ``segments`` are the add-ons whose categories to include beside everyone's;
    :func:`myntos.domain.ledger.landbruk.segments_for` says which a company has.
    ``organisation_form`` hides ``privatuttak`` for separate legal entities
    (AS, ASA, SA, NUF, STI, FLI, etc.) that have no 2060 Privatkonto. Left
    empty it returns the shared catalogue (signup, unauthenticated preview).
    """
    allow_private = allows_private_withdrawal(organisation_form)
    return [
        t
        for t in _TYPES
        if (direction is None or t.direction is direction)
        and (t.segment is None or t.segment in segments)
        and (allow_private or t.code != PRIVATE_WITHDRAWAL_TYPE_CODE)
    ]


def _validate_catalogue() -> None:
    """Fail at import if a type points at an account, a code or a twin we lack.

    A typo here would otherwise surface as a 500 the first time a user picks
    that particular category, long after the deployment that introduced it.

    The reversal checks are the part worth having. Both families are derived, so
    they hold today by construction; what these refuse is the shortcut of
    hand-writing one later. A reversal that has drifted from what it reverses,
    or that goes the same way as it, posts VAT to the wrong side and reads as an
    ordinary entry while doing it.
    """
    for entry in _TYPES:
        if entry.account_number not in KNOWN_ACCOUNTS:
            raise AssertionError(f"{entry.code}: konto {entry.account_number} finnes ikke i chart")
        if entry.segment is None and entry.account_number not in ACCOUNTS_BY_NUMBER:
            # A category every business sees must book to an account every
            # business has, or posting it would add a farm account to a
            # hairdresser's kontoplan.
            raise AssertionError(f"{entry.code}: konto {entry.account_number} er bare i et tillegg")
        if entry.default_tax_code not in TAX_CODES_BY_CODE:
            raise AssertionError(f"{entry.code}: mva-kode {entry.default_tax_code} finnes ikke")

    for entry in _TYPES:
        if entry.deducts_from_sale and (
            entry.direction is not CashFlowDirection.UT
            or KNOWN_ACCOUNTS[entry.account_number].account_type.value != "inntekt"
        ):
            raise AssertionError(f"{entry.code}: et trekk er penger ut mot en inntektskonto")

    by_code = {entry.code: entry for entry in _TYPES}
    for entry in _TYPES:
        if entry.reverses is None:
            continue
        original = by_code.get(entry.reverses)
        if original is None:
            raise AssertionError(f"{entry.code}: reverserer ukjent type {entry.reverses}")
        if original.reverses is not None:
            raise AssertionError(f"{entry.code}: reverserer en reversering ({original.code})")
        if original.direction is entry.direction:
            raise AssertionError(f"{entry.code}: går samme vei som {original.code}")
        if entry.account_number != original.account_number:
            raise AssertionError(f"{entry.code}: annen konto enn {original.code}")
        if entry.default_tax_code != original.default_tax_code:
            raise AssertionError(f"{entry.code}: annen mva-kode enn {original.code}")
        if entry.segment != original.segment:
            raise AssertionError(f"{entry.code}: annet tillegg enn {original.code}")


#: Categories where Norwegian bookkeeping law does not require an external
#: store receipt or supplier invoice (bank fees, interest, currency differences,
#: equity deposits/withdrawals, loans, statutory tax/MVA/payroll remittances).
#: Every other purchase, expense, or sales category requires a bilag.
NO_DOCUMENT_ALLOWED_TYPES: frozenset[str] = frozenset(
    {
        "egenkapitalinnskudd",
        "privatuttak",
        "bankgebyr",
        "refusjon_bankgebyr",
        "renteinntekt",
        "rentekostnad",
        "refusjon_rentekostnad",
        "valutagevinst",
        "valutatap",
        "laneopptak",
        "avdrag_lan",
        "kredittkort_oppgjor",
        "kundefordring_oppgjor",
        "leverandorgjeld_oppgjor",
        "mva_oppgjor",
        "mva_tilgode",
        "forskuddsskatt",
        "skatt_oppgjor",
        "forskuddstrekk",
        "arbeidsgiveravgift",
        "arbeidsgiveravgift_oppgjor",
        "lonn",
        "lonn_utbetaling",
    }
)


#: Subledger control accounts (1500 Kundefordringer, 2400 Leverandørgjeld)
#: settled directly through cash-flow entries (for example opening-balance
#: receivables and payables without a corresponding Myntos invoice row).
SUBLEDGER_SETTLEMENT_ACCOUNTS: frozenset[str] = frozenset({RECEIVABLES_ACCOUNT, PAYABLES_ACCOUNT})


def is_subledger_settlement(entry_type: CashFlowType) -> bool:
    """Whether ``entry_type`` directly settles 1500 Kundefordringer or 2400 Leverandørgjeld."""
    return entry_type.account_number in SUBLEDGER_SETTLEMENT_ACCOUNTS


def requires_bilag(type_code: str | None) -> bool:
    """Whether recording a payment under ``type_code`` normally requires a bilag."""
    if not type_code:
        return True
    return type_code not in NO_DOCUMENT_ALLOWED_TYPES


_validate_catalogue()

__all__ = [
    "CASH_FLOW_TYPES",
    "NON_PRIVATE_ACCOUNT_FORMS",
    "NO_DOCUMENT_ALLOWED_TYPES",
    "PRIVATE_WITHDRAWAL_TYPE_CODE",
    "SUBLEDGER_SETTLEMENT_ACCOUNTS",
    "CashFlowDirection",
    "CashFlowType",
    "allows_private_withdrawal",
    "get_type",
    "is_subledger_settlement",
    "private_withdrawal_refusal_message",
    "requires_bilag",
    "types_for",
]
