"""Starter NS 4102 chart of accounts seeded for every brand-new company."""

from __future__ import annotations

from myntos.domain.ledger.models import AccountType

from .constants import (
    ADVANCE_TAX_ACCOUNT,
    AGA_PAYABLE_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    EXEMPT_SALES_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    TAX_PAYABLE_ACCOUNT,
    SeedAccount,
)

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
        "Salgsinntekt, avgiftsfri (0 % mva)",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3100",
    ),
    SeedAccount(
        "3120", "Salgsinntekt, utførsel (avgiftsfri)", AccountType.INNTEKT, "salgsinntekt", "3100"
    ),
    SeedAccount(
        EXEMPT_SALES_ACCOUNT,
        "Salgsinntekt, unntatt merverdiavgift",
        AccountType.INNTEKT,
        "salgsinntekt",
        "3200",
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
