"""English texts for what comes from Skatteetaten: claims, payments and deadlines.

Covers the status sentences of Krav og betalinger and the Frister API, and the
tax check in the reconciliation report, which repeats the former.
"""

from __future__ import annotations

import re

SKATT_EXACT_EN: dict[str, str] = {
    # --- Krav og betalinger ---
    (
        "Skatteetatens Krav og betalinger API er i pilotperiode i produksjon og krever "
        "at selskapet har levert minst en melding via Myntos og godkjent Altinn-systembruker "
        "med tilgang til «Krav og betalinger hos Skatteetaten». Opplysningene vises kun for "
        "dette selskapet."
    ): (
        "Skatteetaten's claims and payments API is in a pilot period in production. It "
        "requires that the company has filed at least one report through Myntos and has "
        "approved an Altinn system user with access to “Krav og betalinger hos "
        "Skatteetaten”. The information is shown for this company only."
    ),
    (
        "Skatteetaten har skjermet noen av kravene for dette selskapet, så oversikten er ikke "
        "fullstendig. Se alle kravene hos Skatteetaten."
    ): (
        "Skatteetaten has withheld some of the claims for this company, so the overview is "
        "not complete. See all the claims at Skatteetaten."
    ),
    (
        "Myntos kunne ikke lese alle kravene fra Skatteetaten, så oversikten er ikke "
        "fullstendig. Se alle kravene hos Skatteetaten."
    ): (
        "Myntos could not read all the claims from Skatteetaten, so the overview is not "
        "complete. See all the claims at Skatteetaten."
    ),
    (
        "Skatteetaten svarte at deler av oversikten mangler akkurat nå. Det kan finnes krav som "
        "ikke står her. Prøv igjen senere."
    ): (
        "Skatteetaten answered that parts of the overview are missing right now. There may be "
        "claims that are not listed here. Try again later."
    ),
    "Åpne krav er hentet, men listen over betalinger er ikke fullstendig. Prøv igjen senere.": (
        "The open claims have been fetched, but the list of payments is not complete. Try "
        "again later."
    ),
    "Krav og betalinger fra Skatteetaten er ikke tilgjengelig i et testforetak.": (
        "Claims and payments from Skatteetaten are not available in a test company."
    ),
    (
        "Krav og betalinger fra Skatteetaten krever 9-sifret organisasjonsnummer og er ikke "
        "tilgjengelig for privatperson uten org.nr."
    ): (
        "Claims and payments from Skatteetaten require a 9-digit organisation number and are "
        "not available for a private person without one."
    ),
    "Krav og betalinger fra Skatteetaten er ikke satt opp i denne installasjonen.": (
        "Claims and payments from Skatteetaten are not set up in this installation."
    ),
    (
        "Selskapet har ikke en godkjent Altinn-systembruker med tilgang til «Krav og betalinger "
        "hos Skatteetaten» ennå. Opprett eller oppdater systembrukeren under Innstillinger for "
        "selskapet."
    ): (
        "The company does not have an approved Altinn system user with access to “Krav og "
        "betalinger hos Skatteetaten” yet. Create or update the system user under the "
        "company's Settings."
    ),
    (
        "Klarte ikke å hente tilgang fra Maskinporten for systembrukeren. Kontroller at "
        "systembrukeren fortsatt er aktiv i Altinn."
    ): (
        "Could not get access from Maskinporten for the system user. Check that the system "
        "user is still active in Altinn."
    ),
    (
        "Skatteetaten ga ikke tilgang til krav og betalinger for dette selskapet nå. Under "
        "Skatteetatens pilotperiode gjelder oppslag bare selskaper med innvilget tilgang og "
        "tidligere innrapportering via Myntos."
    ): (
        "Skatteetaten did not give access to claims and payments for this company now. During "
        "Skatteetaten's pilot period, lookups only work for companies that have been granted "
        "access and have filed through Myntos before."
    ),
    (
        "Skatteetaten kjente ikke igjen organisasjonsnummeret i oversikten over krav og "
        "betalinger. Det betyr ikke at selskapet er uten krav. Se kravene hos Skatteetaten."
    ): (
        "Skatteetaten did not recognise the organisation number in its overview of claims and "
        "payments. That does not mean that the company has no claims. See the claims at "
        "Skatteetaten."
    ),
    (
        "Klarte ikke å hente krav og betalinger fra Skatteetaten akkurat nå. Det betyr ikke at "
        "selskapet er uten krav. Prøv igjen senere."
    ): (
        "Could not fetch claims and payments from Skatteetaten right now. That does not mean "
        "that the company has no claims. Try again later."
    ),
    # --- Frister ---
    ("Privatperson uten organisasjonsnummer har ikke frister fra Skatteetatens virksomhets-API."): (
        "A private person without an organisation number has no deadlines in Skatteetaten's API "
        "for businesses."
    ),
    (
        "Skatteetatens Frister API er ikke satt opp i denne installasjonen. Viser beregnede "
        "lovpålagte frister."
    ): (
        "Skatteetaten's deadlines API is not set up in this installation. Showing the "
        "deadlines computed from the law."
    ),
    (
        "Selskapet mangler godkjent Altinn-systembruker med tilgang til «Frister hos "
        "Skatteetaten». Viser beregnede lovpålagte frister."
    ): (
        "The company does not have an approved Altinn system user with access to “Frister hos "
        "Skatteetaten”. Showing the deadlines computed from the law."
    ),
    (
        "Skatteetaten returnerte ingen egne frister for perioden. Viser beregnede lovpålagte "
        "frister."
    ): (
        "Skatteetaten returned no deadlines of its own for the period. Showing the deadlines "
        "computed from the law."
    ),
    (
        "Klarte ikke å hente tilgang fra Maskinporten for systembrukeren. Viser beregnede "
        "lovpålagte frister."
    ): (
        "Could not get access from Maskinporten for the system user. Showing the deadlines "
        "computed from the law."
    ),
    (
        "Skatteetaten ga ikke tilgang til Frister API for dette selskapet. Selskapet må ha "
        "levert minst en melding via Myntos og godkjent systembruker for «Frister hos "
        "Skatteetaten». Viser beregnede frister."
    ): (
        "Skatteetaten did not give access to the deadlines API for this company. The company "
        "must have filed at least one report through Myntos and approved a system user for "
        "“Frister hos Skatteetaten”. Showing computed deadlines."
    ),
    (
        "Klarte ikke å hente frister fra Skatteetaten akkurat nå. Viser beregnede lovpålagte "
        "frister."
    ): (
        "Could not fetch deadlines from Skatteetaten right now. Showing the deadlines computed "
        "from the law."
    ),
    (
        "Kommende frister er hentet fra Skatteetaten, men ikke listen over frister som er gått "
        "ut. Prøv igjen senere."
    ): (
        "Upcoming deadlines have been fetched from Skatteetaten, but not the list of deadlines "
        "that have passed. Try again later."
    ),
    (
        "Skatteetaten ga ikke alle fristene for skatt akkurat nå. Fristene som mangler, er "
        "beregnet etter loven."
    ): (
        "Skatteetaten did not give all the tax deadlines right now. The missing ones are "
        "computed from the law."
    ),
    (
        "Skatteetaten ga ikke alle fristene for mva akkurat nå. Fristene som mangler, er "
        "beregnet etter loven."
    ): (
        "Skatteetaten did not give all the VAT deadlines right now. The missing ones are "
        "computed from the law."
    ),
    (
        "Skatteetaten ga bare en del av fristene akkurat nå. Fristene som mangler, er beregnet "
        "etter loven."
    ): (
        "Skatteetaten gave only some of the deadlines right now. The missing ones are computed "
        "from the law."
    ),
    # --- The tax check in the reconciliation report ---
    (
        "Enkeltpersonforetak skal ikke ha saldo på 2500/2540. Privat skatt for ENK føres mot "
        "2060 Privatkonto."
    ): (
        "A sole proprietorship should have no balance on 2500/2540. The owner's private tax is "
        "posted to 2060 Private account."
    ),
    (
        "Enkeltpersonforetak fører ikke selskapsskatt på 2500/2540. Privat forskuddsskatt og "
        "restskatt føres mot 2060 Privatkonto."
    ): (
        "A sole proprietorship does not post corporate tax on 2500/2540. The owner's advance "
        "tax and residual tax are posted to 2060 Private account."
    ),
}

_KR = r"(-?[\d ]+,\d{2} kr)"
_DATED = r"(?: Kravene er slik de står i dag, ikke per (\d{2}\.\d{2}\.\d{4})\.)"
_DATED_EN = " The claims are as they stand today, not as of \\{}."


def _with_date(pattern: str, english: str, group: int) -> tuple[tuple[re.Pattern[str], str], ...]:
    """The sentence as it stands, and with the note that claims are only known for today."""
    return (
        (re.compile(f"^{pattern}$"), english),
        (re.compile(f"^{pattern}{_DATED}$"), english + _DATED_EN.format(group)),
    )


SKATT_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    *_with_date(
        rf"Skatteetaten viser forfalte krav på {_KR} "
        r"\(inkluderer eventuelle mva- og avgiftskrav\)\.",
        r"Skatteetaten shows overdue claims of \1 (including any VAT and duty claims).",
        2,
    ),
    *_with_date(
        rf"Skatteetaten viser forfalte krav på {_KR} \(utestående totalt {_KR}\)\.",
        r"Skatteetaten shows overdue claims of \1 (total outstanding \2).",
        3,
    ),
    *_with_date(
        r"Ingen selskapsskatt på 2500/2540 \(ENK\), og Skatteetaten viser ingen forfalte krav\.",
        r"No corporate tax on 2500/2540 (sole proprietorship), and Skatteetaten shows no "
        r"overdue claims.",
        1,
    ),
    *_with_date(
        rf"Hovedbok viser 2500: {_KR}, 2540: {_KR}\. "
        rf"Skatteetaten viser {_KR} netto uten forfalte krav\.",
        r"The general ledger shows 2500: \1, 2540: \2. Skatteetaten shows \3 net with no "
        r"overdue claims.",
        4,
    ),
    (
        re.compile(
            rf"^Konto 2540 Forskuddsskatt har negativ saldo \({_KR}\)\. "
            r"Kontroller om forskuddsskatt er avregnet dobbelt\.$"
        ),
        r"Account 2540 Advance tax has a negative balance (\1). Check whether advance tax has "
        r"been settled twice.",
    ),
    (
        re.compile(
            rf"^Saldo per (\d{{2}}\.\d{{2}}\.\d{{4}}): 2500 {_KR}, 2540 {_KR} \(netto {_KR}\)\. "
            r"Aktiver oppslag mot Skatteetaten eller føring av skatteoppgjør ved behov\.$"
        ),
        r"Balance as of \1: 2500 \2, 2540 \3 (net \4). Turn on the lookup at Skatteetaten or "
        r"post the tax settlement when needed.",
    ),
)
