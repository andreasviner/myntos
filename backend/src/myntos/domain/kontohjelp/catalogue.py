"""Norwegian Bokmål Kontohjelp ("Hvilken konto?"), Regnskapsordbok and route context.

Pure, immutable reference data grounded in NS 4102, skatteloven,
bokføringsloven, merverdiavgiftsloven, aksjeloven and 2026 Norwegian statutory
rates. Every ``recommended_account`` and ``alternative_accounts`` number is
checked by tests against :data:`myntos.domain.ledger.chart.KNOWN_ACCOUNTS`, and
every ``help_articles`` path in :data:`ROUTE_HELP_SPECS` is checked against
``docs/agents/help/``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from myntos.domain.ledger.deduction_limits import DEDUCTION_LIMITS_BY_YEAR
from myntos.domain.reise.rates import RATES_BY_YEAR, DiettType

TaxDeductible = Literal["ja", "delvis", "nei"]
AppliesTo = Literal["alle", "AS", "ENK"]

#: The two newest years, as the texts below name them.
_LIMITS = sorted(DEDUCTION_LIMITS_BY_YEAR.items())[-2:]
_MEAL_PER_PERSON = " og ".join(f"{one.client_meal} kr per person i {year}" for year, one in _LIMITS)
_MEAL = " / ".join(f"{one.client_meal} kr i {year}" for year, one in _LIMITS)
_GIFT = " og ".join(f"{one.client_gift} kr inkl. mva i {year}" for year, one in _LIMITS)
_HOTEL_DIETT_2026 = int(RATES_BY_YEAR[2026].diett[DiettType.OVER_HOTELL].tax_free)


@dataclass(frozen=True)
class ScenarioEntry:
    """One practical everyday Norwegian bookkeeping scenario."""

    id: str
    title: str
    keywords: tuple[str, ...]
    summary: str
    recommended_account: str
    alternative_accounts: tuple[str, ...]
    vat_rule: str
    tax_deductible: TaxDeductible
    applies_to: AppliesTo
    legal_ref: str
    app_path: str


@dataclass(frozen=True)
class GlossaryTerm:
    """One plain-language entry in Regnskapsordbok."""

    id: str
    term: str
    short_definition: str
    example: str
    related_path: str


@dataclass(frozen=True)
class HelpArticleRef:
    """A link to a published help article under /llms/help/<area>/<topic>.md."""

    slug: str
    title: str

    @property
    def path(self) -> str:
        return f"/llms/help/{self.slug}.md"


@dataclass(frozen=True)
class RouteHelpSpec:
    """Curated contextual help bundle for a Myntos page route."""

    route: str
    page_title: str
    summary: str
    scenario_ids: tuple[str, ...]
    glossary_ids: tuple[str, ...]
    help_articles: tuple[HelpArticleRef, ...]


SCENARIOS: tuple[ScenarioEntry, ...] = (
    # --- Kontor, telekom, IT og hjemmekontor ---
    ScenarioEntry(
        id="telefon-mobil",
        title="Telefon og mobilabonnement",
        keywords=(
            "telefon",
            "mobil",
            "mobilabonnement",
            "ekom",
            "telenor",
            "telia",
            "ice",
            "sim",
            "mobilregning",
        ),
        summary=(
            "Løpende mobil- og telefonabonnement føres på konto 6900. Når bedriften dekker "
            "mobil for ansatt (eller eier i AS/ENK) som også brukes privat, skal det "
            "fordelsbeskattes med sjablongtillegget på 4 392 kr i året (ekom-regelen), og du "
            "kan bare kreve mva-fradrag for den delen som knytter seg til næringsbruken."
        ),
        recommended_account="6900",
        alternative_accounts=("6810",),
        vat_rule=(
            "25 % inngående mva (kode 1) på næringsandelen. Ingen fradrag for privat andel "
            "(kode 0)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 5-12, FSFIN § 5-12-20, mval. § 8-1 og § 8-2",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="internett-bredband",
        title="Internett og bredbånd",
        keywords=(
            "internett",
            "bredbånd",
            "fiber",
            "wifi",
            "altibox",
            "telenor",
            "telia",
            "nett",
            "ekom",
        ),
        summary=(
            "Bredbånd til kontorlokaler føres på 6900 med fullt fradrag. Dekker bedriften "
            "bredbånd hjemme hos ansatt eller eier, inngår det i samme sjablongregel for "
            "elektronisk kommunikasjon (maks 4 392 kr i skattepliktig fordel totalt per år for "
            "mobil og bredbånd samlet)."
        ),
        recommended_account="6900",
        alternative_accounts=("6810",),
        vat_rule=(
            "25 % inngående mva (kode 1) på næringsdelen. Ingen fradrag for privat bruk (kode 0)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="FSFIN § 5-12-20, mval. § 8-1 og § 8-2",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="hjemmekontor-enk",
        title="Hjemmekontor i enkeltpersonforetak (ENK)",
        keywords=(
            "hjemmekontor",
            "enk",
            "standardfradrag",
            "kontor hjemme",
            "bolig",
            "husleie hjemme",
            "2240",
            "2 240",
        ),
        summary=(
            "I ENK kan du kreve fradrag for eget rom i boligen som utelukkende brukes til "
            "næringsvirksomhet. Du velger hvert år mellom standardfradraget på 2 240 kr per år "
            "(2026-sats) eller faktiske, dokumenterte utgifter (strøm, forsikring, kommunale "
            "avgifter) fordelt etter areal. Føres vanligvis ved årsslutt mot privatkonto 2060 "
            "via manuelt bilag."
        ),
        recommended_account="6300",
        alternative_accounts=("2060", "6340"),
        vat_rule="Ingen merverdiavgift (kode 0). Privat bolig er utenfor mva-området.",
        tax_deductible="ja",
        applies_to="ENK",
        legal_ref="Skatteloven § 6-1, FSFIN § 6-13-2",
        app_path="/manuelt-bilag/",
    ),
    ScenarioEntry(
        id="hjemmekontor-as",
        title="Hjemmekontor i aksjeselskap (AS)",
        keywords=(
            "hjemmekontor",
            "as",
            "leieavtale",
            "leie av kontor fra aksjonær",
            "utleie fra eier",
            "leie av rom",
            "kontor hjemme",
        ),
        summary=(
            "Et AS kan leie eget kontorrom hjemme hos eier eller ansatt når det foreligger en "
            "skriftlig leieavtale, reelt behov og markedsleie. Leieinntekten er skattefri for "
            "utleier når vilkårene for skattefri utleie av egen bolig er oppfylt, men vær "
            "oppmerksom på reglene om utleie til eget selskap og mulig skatteplikt ved utleie "
            "til arbeidsgiver utenfor vanlig boligutleie."
        ),
        recommended_account="6300",
        alternative_accounts=("6340",),
        vat_rule="Ingen merverdiavgift (kode 0). Privat boligutleie er unntatt mva.",
        tax_deductible="ja",
        applies_to="AS",
        legal_ref="Skatteloven § 6-1 og § 7-2, mval. § 3-11",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="programvare-norsk",
        title="Programvare, lisenser og SaaS fra norsk leverandør",
        keywords=(
            "programvare",
            "saas",
            "abonnement",
            "lisens",
            "sky",
            "app",
            "datakostnad",
            "it",
            "norsk",
        ),
        summary=(
            "Løpende programvareabonnementer, skytjenester og lisenser kjøpt fra en norsk "
            "leverandør med norsk mva på fakturaen føres på 6810 Datakostnad og programvare. "
            "Betaler du for et helt år på forskudd og beløpet er vesentlig, bør du periodisere "
            "kostnaden over månedene på /periodisering/."
        ),
        recommended_account="6810",
        alternative_accounts=("1700", "6800"),
        vat_rule="25 % inngående mva (kode 1) når norsk mva står på fakturaen.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="programvare-utland",
        title="Programvare og skytjenester fra utlandet (SaaS)",
        keywords=(
            "utland",
            "utenlandsk",
            "saas",
            "programvare",
            "openai",
            "anthropic",
            "github",
            "aws",
            "microsoft",
            "adobe",
            "figma",
            "slack",
            "notion",
            "omvendt avgiftsplikt",
            "kode 86",
            "fjernleverbare tjenester",
        ),
        summary=(
            "Når du kjøper fjernleverbare tjenester (programvare, skytjenester, KI-verktøy, "
            "lisenser) fra en leverandør utenfor Norge, faktureres det uten norsk mva. Som "
            "mva-registrert bedrift skal du beregne 25 % mva selv med omvendt avgiftsplikt "
            "(kode 86 ved fradragsrett, kode 87 uten fradragsrett). Da blir både utgående og "
            "inngående mva innberettet i mva-meldingen, og nettobeløpet blir 0 kr når du har "
            "full fradragsrett."
        ),
        recommended_account="6810",
        alternative_accounts=("7320",),
        vat_rule=(
            "Omvendt avgiftsplikt 25 %: bruk kode 86 (med fradragsrett) eller kode 87 (uten "
            "fradragsrett). Ikke mva-registrert bedrift med kjøp over 2 000 kr i kvartalet må "
            "levere egen omvendt mva-melding."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 3-30, § 11-3 og § 15-6",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="domene-webhotell",
        title="Domene, webhotell og e-posttjenester",
        keywords=(
            "domene",
            "webhotell",
            "hosting",
            "nettside",
            "epost",
            "e-post",
            "domeneshop",
            "cloudflare",
            "server",
        ),
        summary=(
            "Domeneavgifter, webhotell, DNS og e-posttjenester er løpende IT-kostnader på "
            "konto 6810. Sjekk om leverandøren er norsk (med norsk mva på fakturaen) eller "
            "utenlandsk (omvendt avgiftsplikt kode 86)."
        ),
        recommended_account="6810",
        alternative_accounts=("7320",),
        vat_rule="25 % inngående mva (kode 1) fra norsk leverandør. Kode 86 ved kjøp fra utlandet.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 3-30 og § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="pc-mobil-under-30000",
        title="PC, mobil, verktøy og utstyr under 30 000 kr",
        keywords=(
            "pc",
            "mac",
            "macbook",
            "laptop",
            "datamaskin",
            "skjerm",
            "mobiltelefon",
            "iphone",
            "verktøy",
            "verktoy",
            "håndverktøy",
            "elektroverktøy",
            "drill",
            "verktøykasse",
            "småutstyr",
            "utstyr",
            "30000",
            "30 000",
            "6500",
            "6551",
            "direkte kostnadsføring",
        ),
        summary=(
            "Verktøy, utstyr og datautstyr som koster under 30 000 kr (ekskl. mva hvis du har "
            "mva-fradrag, inkl. mva hvis du ikke har fradrag), eller har kortere levetid enn "
            "3 år, kan kostnadsføres direkte i kjøpsåret. Bruk 6500 Verktøy og inventar eller "
            "6551 Datautstyr."
        ),
        recommended_account="6500",
        alternative_accounts=("6551", "6540", "6810"),
        vat_rule="25 % inngående mva (kode 1) for avgiftspliktig virksomhet.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 14-40 (beløpsgrense 30 000 kr fra inntektsåret 2024)",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="driftsmiddel-over-30000",
        title="PC, maskiner og utstyr fra 30 000 kr (aktivering)",
        keywords=(
            "aktivering",
            "driftsmiddel",
            "anleggsmiddel",
            "saldogruppe",
            "avskrivning",
            "over 30000",
            "over 30 000",
            "maskin",
            "dyr pc",
            "investering",
        ),
        summary=(
            "Kjøp fra 30 000 kr (ekskl. fradragsberettiget mva) som skal brukes i virksomheten "
            "i minst 3 år, skal aktiveres på balansen i stedet for å føres som kostnad med en "
            "gang. Kontormaskiner og PC føres på 1280 (saldogruppe a, 30 % avskrivning), mens "
            "annet inventar og maskiner føres på 1250 (saldogruppe d, 20 % avskrivning). "
            "Registrer eiendelen på /anlegg/ slik at årsavskrivningen beregnes automatisk."
        ),
        recommended_account="1250",
        alternative_accounts=("1280", "6015"),
        vat_rule="25 % inngående mva (kode 1) trekkes fra med en gang i kjøpsterminen.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 14-40 og § 14-43 (saldogruppe a og d)",
        app_path="/anlegg/",
    ),
    ScenarioEntry(
        id="kontorrekvisita",
        title="Kontorrekvisita og forbruksmateriell",
        keywords=(
            "kontorrekvisita",
            "papir",
            "penn",
            "blekk",
            "toner",
            "permer",
            "kontorutstyr",
            "staples",
            "lyreco",
            "clas ohlson",
        ),
        summary=(
            "Forbruksmateriell til kontoret som papir, penner, blekkpatroner, kabler og små "
            "rekvisita føres på 6800 Kontorrekvisita."
        ),
        recommended_account="6800",
        alternative_accounts=("6500",),
        vat_rule="25 % inngående mva (kode 1).",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 8-1",
        app_path="/kontantstrom/",
    ),
    # --- Lokaler og drift ---
    ScenarioEntry(
        id="husleie-med-mva",
        title="Husleie og kontorleie med mva",
        keywords=(
            "husleie",
            "kontorleie",
            "leie lokale",
            "coworking",
            "kontorplass",
            "felleskostnader",
            "lokale",
        ),
        summary=(
            "Leie av kontor, verksted, lager eller coworking-plass føres på 6300 Leie av "
            "lokaler. Når utleier er frivillig registrert for utleie av næringseiendom, står "
            "det 25 % mva på fakturaen og du har fradragsrett hvis du driver mva-pliktig "
            "virksomhet."
        ),
        recommended_account="6300",
        alternative_accounts=("6390",),
        vat_rule="25 % inngående mva (kode 1) når mva er spesifisert på husleiefakturaen.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 2-3 og § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="husleie-uten-mva",
        title="Husleie og kontorleie uten mva",
        keywords=(
            "husleie uten mva",
            "leie lokale uten mva",
            "utleie unntatt mva",
            "kontorleie",
        ),
        summary=(
            "Utleie av fast eiendom er som hovedregel unntatt fra mva. Står det ikke mva på "
            "husleiefakturaen, fører du hele beløpet på 6300 med mva-kode 0 (ingen mva). Du "
            "skal aldri beregne eller trekke fra mva som utleier ikke har fakturert."
        ),
        recommended_account="6300",
        alternative_accounts=("6390",),
        vat_rule="Ingen merverdiavgift (kode 0) når utleier ikke er frivillig registrert.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 3-11 første ledd",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="strom-oppvarming",
        title="Strøm, nettleie og oppvarming",
        keywords=(
            "strøm",
            "strom",
            "nettleie",
            "fjernvarme",
            "oppvarming",
            "tibber",
            "fjordkraft",
            "hafslund",
            "elektrisitet",
        ),
        summary=(
            "Strøm, nettleie og fjernvarme til næringslokaler føres på 6340 Lys, varme og "
            "strøm. Gjelder det hjemmekontor i privat bolig, følger det reglene for "
            "hjemmekontor i stedet."
        ),
        recommended_account="6340",
        alternative_accounts=("6300",),
        vat_rule=(
            "25 % inngående mva (kode 1). Merk at Nordland, Troms og Finnmark har fritak (0 %)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 6-6 og § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="renhold-vedlikehold-lokaler",
        title="Renhold, renovasjon og vedlikehold av lokaler",
        keywords=(
            "renhold",
            "vask",
            "vaskehjelp",
            "renovasjon",
            "søppel",
            "vedlikehold",
            "maling",
            "reparasjon",
            "vann og avløp",
        ),
        summary=(
            "Løpende renhold, renovasjon og vann/avløp til næringslokaler føres på 6390 (eller "
            "6300). Reparasjon og vedlikehold som holder lokalet i opprinnelig stand føres på "
            "6600. Påkostninger som øker standarden utover opprinnelig stand må aktiveres."
        ),
        recommended_account="6390",
        alternative_accounts=("6600", "6300", "6620"),
        vat_rule=(
            "25 % inngående mva (kode 1) på renhold og vedlikehold. "
            "15 % (kode 11) på vann og avløp."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-11, mval. § 5-16 og § 8-1",
        app_path="/kontantstrom/",
    ),
    # --- Mat, representasjon, gaver og ansatte ---
    ScenarioEntry(
        id="representasjon-kundemiddag",
        title="Representasjon, kundemiddag og forretningslunsj",
        keywords=(
            "representasjon",
            "kundemiddag",
            "restaurant",
            "middag",
            "lunsj med kunde",
            "bevertning",
            "bevertningsgrense",
            *(str(one.client_meal) for _, one in _LIMITS),
            "alkohol",
            "brennevin",
            "vin",
            "øl",
            "deltakerliste",
            "forretningsforbindelse",
        ),
        summary=(
            "Utgifter til mat og drikke for kunder, leverandører og forretningsforbindelser "
            "(representasjon) er som hovedregel IKKE skattemessig fradragsberettiget og gir "
            "ALDRI fradrag for mva (mval. § 8-3). Før på 7360 Representasjon, ikke "
            "fradragsberettiget. Kun beskjeden bevertning innenfor beløpsgrensen på "
            f"{_MEAL_PER_PERSON} (FSFIN § 6-21-2, i forretningstiden eller "
            "i direkte tilknytning til forhandlinger, og helt uten brennevin; øl og vin i rimelig "
            "mengde kan inngå) gir skattefradrag på 7350. Grensen er absolutt: overstiges "
            f"beløpsgrensen per person ({_MEAL}) eller serveres det "
            "brennevin, faller skattefradraget bort for hele beløpet. Noter alltid "
            "navn på deltakere, bedrift og formål på kvitteringen (bokføringsforskriften § 5-11)."
        ),
        recommended_account="7360",
        alternative_accounts=("7350", "7790"),
        vat_rule="Ingen mva-fradrag (kode 0). Servering og representasjon er avskåret fra fradrag.",
        tax_deductible="nei",
        applies_to="alle",
        legal_ref="Skatteloven § 6-21, FSFIN § 6-21-2, bokføringsforskriften § 5-11, mval. § 8-3",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="overtidsmat",
        title="Overtidsmat til ansatte",
        keywords=(
            "overtidsmat",
            "overtid",
            "mat på jobb",
            "pizza",
            "takeaway",
            "kveldsarbeid",
            "200 kr",
        ),
        summary=(
            "Arbeidsgiver kan dekke overtidsmat skattefritt opptil 200 kr per døgn (2026-sats) "
            "når den ansatte har sammenhengende fravær fra hjemmet på minst 10 timer "
            "(arbeidstid + reisevei). Føres på 5910 Kantinekostnad og overtidsmat (eller 7790). "
            "Det er ikke mva-fradrag på mat og servering til ansatte."
        ),
        recommended_account="5910",
        alternative_accounts=("7790", "7160"),
        vat_rule="Ingen mva-fradrag (kode 0). Servering og kost til ansatte gir ikke fradrag.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="FSFIN § 5-15-5, mval. § 8-3 første ledd bokstav d",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="motemat-kaffe-kontor",
        title="Møtemat, kaffe, frukt og lunsj på kontoret",
        keywords=(
            "møtemat",
            "motemat",
            "kaffe",
            "te",
            "frukt",
            "lunsj",
            "internt møte",
            "styremøte",
            "velferd",
            "kantine",
            "dagligvare",
        ),
        summary=(
            "Kaffe, te, fruktordning og enkel mat til interne møter eller styremøter er en "
            "fradragsberettiget drifts- eller velferdskostnad for bedriften når det finnes "
            "ansatte. Før på 5910 (eller 6860 for møter / 7790). Merk at mva på mat, drikke og "
            "servering til ansatte og kontoret IKKE er fradragsberettiget, og i et ENK uten "
            "ansatte regnes vanlig lunsj som privat kostnad."
        ),
        recommended_account="5910",
        alternative_accounts=("6860", "7790"),
        vat_rule="Ingen mva-fradrag (kode 0). Kost og servering er unntatt fra mva-fradrag.",
        tax_deductible="delvis",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1 og § 5-15, mval. § 8-3 første ledd bokstav d",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="gaver-til-ansatte",
        title="Gaver til ansatte (jul, bursdag, jubileum)",
        keywords=(
            "gave",
            "gaver",
            "julegave",
            "bursdagsgave",
            "jubileum",
            "ansatt",
            "gavekort",
            "blomster",
            "5000",
            "4000",
            "8000",
        ),
        summary=(
            "Bedriften kan gi skattefrie alminnelige gaver til ansatte opptil 5 000 kr per år "
            "(2026, må være naturalytelse eller gavekort som ikke kan veksles inn i kontanter). "
            "I tillegg gjelder egne skattefrie satser for anlednings- og oppmerksomhetsgaver "
            "opptil 4 000 kr (bryllup, 50-, 60-, 70-, 75- eller 80-årsdag, pensjonering eller "
            "slutt etter minst 10 år, og bedriftens 25-årsjubileum mfl.) og opptil 8 000 kr ved "
            "lang tjenestetid (20 år i bedriften, og deretter hvert 10. år). Før på 5900 Gaver "
            "til ansatte. Ingen mva-fradrag på gaver."
        ),
        recommended_account="5900",
        alternative_accounts=("7420", "7790"),
        vat_rule="Ingen mva-fradrag (kode 0). Gaver er avskåret fra mva-fradrag.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="FSFIN § 5-15-1, mval. § 8-3 første ledd bokstav f",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="gaver-til-kunder",
        title="Gaver og reklameartikler til kunder og samarbeidspartnere",
        keywords=(
            "kundegave",
            "gave til kunde",
            "reklameartikkel",
            "blomster til kunde",
            "vin til kunde",
            "profilartikkel",
            "merch",
            *(str(one.client_gift) for _, one in _LIMITS),
        ),
        summary=(
            "Gaver til kunder er som hovedregel ikke fradragsberettiget (konto 7430, ingen "
            "mva-fradrag). Unntaket er enkle reklamegjenstander med firmalogo og bagatellmessig "
            f"verdi (inntil {_GIFT} for skatt etter FSFIN § 6-21-5, og maks "
            "100 kr inkl. mva for mva-fradrag på profilartikler etter mval. § 8-3). Slike "
            "reklameartikler føres på 7420 eller 7320."
        ),
        recommended_account="7430",
        alternative_accounts=("7420", "7320"),
        vat_rule=(
            "Ingen mva-fradrag (kode 0) på gaver over 100 kr inkl. mva. Reklameartikler med "
            "verdi inntil 100 kr inkl. mva kan gi 25 % mva-fradrag (kode 1)."
        ),
        tax_deductible="delvis",
        applies_to="alle",
        legal_ref="Skatteloven § 6-21, FSFIN § 6-21-5, mval. § 8-3 bokstav f, FMVA § 1-3-6",
        app_path="/kontantstrom/",
    ),
    # --- Forsikring, bank, rådgivning og markedsføring ---
    ScenarioEntry(
        id="forsikring-bedrift",
        title="Forsikring (ansvars-, innbo-, drifts- og styreforsikring)",
        keywords=(
            "forsikring",
            "ansvarsforsikring",
            "styreforsikring",
            "innboforsikring",
            "driftsforsikring",
            "gjensidige",
            "if",
            "tryg",
            "fremtind",
            "premie",
        ),
        summary=(
            "Bedriftsforsikringer som ansvarsforsikring, innbo, bygg, maskiner og "
            "styreansvarsforsikring føres på 7500 Forsikringspremie. Forsikringstjenester er "
            "unntatt mva. Betaler du årsforsikring over årsskiftet, kan du periodisere den "
            "på /periodisering/."
        ),
        recommended_account="7500",
        alternative_accounts=("5920", "1700"),
        vat_rule="Ingen merverdiavgift (kode 0). Forsikring er unntatt mva.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 3-6",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="yrkesskadeforsikring",
        title="Yrkesskadeforsikring og personalforsikring",
        keywords=(
            "yrkesskadeforsikring",
            "yrkesskade",
            "personalforsikring",
            "reiseforsikring ansatt",
            "helseforsikring",
        ),
        summary=(
            "Lovpålagt yrkesskadeforsikring for ansatte (også hvis du er eneste ansatt i eget "
            "AS) føres på 5920 eller 7500. Behandlingsforsikring (helseforsikring) betalt av "
            "arbeidsgiver er skattepliktig for den ansatte og skal innberettes i a-meldingen."
        ),
        recommended_account="5920",
        alternative_accounts=("7500",),
        vat_rule="Ingen merverdiavgift (kode 0). Forsikring er unntatt mva.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Yrkesskadeforsikringsloven § 3, mval. § 3-6",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="bankgebyr-kortgebyr",
        title="Bankgebyr, kortgebyr og betalingsformidling",
        keywords=(
            "bankgebyr",
            "gebyr",
            "kortgebyr",
            "transaksjonsgebyr",
            "vipps",
            "stripe",
            "nets",
            "izettle",
            "zettle",
            "årsgebyr",
            "nettbank",
            "valutapåslag",
        ),
        summary=(
            "Månedsgebyr i nettbank, transaksjonsgebyrer, kortinnløsning (Stripe, Vipps, Nets) "
            "og årsgebyr på firmakort føres på 7770 Bank- og kortgebyr. Finansielle tjenester "
            "er unntatt mva, så dette skal aldri ha mva-fradrag."
        ),
        recommended_account="7770",
        alternative_accounts=("7790",),
        vat_rule="Ingen merverdiavgift (kode 0). Bank- og betalingstjenester er unntatt mva.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 3-6 bokstav c",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="regnskapsforer-revisor",
        title="Regnskapsfører, revisor og regnskapshjelp",
        keywords=(
            "regnskapsfører",
            "regnskapsforer",
            "revisor",
            "revisjon",
            "årsoppgjør",
            "honorar",
            "fremmed tjeneste",
        ),
        summary=(
            "Honorar til statsautorisert regnskapsfører, revisor eller annen økonomisk "
            "rådgiver føres på 6700 Fremmed tjeneste (regnskap, revisjon, juridisk)."
        ),
        recommended_account="6700",
        alternative_accounts=("6720",),
        vat_rule="25 % inngående mva (kode 1).",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="advokat-juridisk",
        title="Advokat og juridisk bistand",
        keywords=(
            "advokat",
            "juridisk",
            "kontrakt",
            "rettshjelp",
            "rådgivning",
            "konsulent",
            "honorar",
        ),
        summary=(
            "Advokathonorar og juridisk rådgivning knyttet til driften føres på 6720 (eller "
            "6700). Gjelder advokathjelpen stiftelse, oppkjøp av aksjer eller private forhold, "
            "kan skatte- og mva-fradraget være begrenset eller avskåret."
        ),
        recommended_account="6720",
        alternative_accounts=("6700", "7798"),
        vat_rule="25 % inngående mva (kode 1) når bistanden gjelder avgiftspliktig virksomhet.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="konsulent-utland",
        title="Konsulenttjenester og frilansere fra utlandet",
        keywords=(
            "konsulent",
            "konsulenttjenester",
            "frilanser",
            "frilans",
            "underleverandør",
            "fremmed tjeneste",
            "utland",
            "utenlandsk",
            "utenlandsk leverandør",
            "storbritannia",
            "uk",
            "gbp",
            "eur",
            "usd",
            "valuta",
            "iban",
            "swift",
            "bic",
            "omvendt avgiftsplikt",
            "snudd avregning",
            "fjernleverbare tjenester",
            "kode 86",
            "kode 87",
            "rf-1199",
            "6700",
        ),
        summary=(
            "Kjøper selskapet fjernleverbare konsulent-, IT-, design- eller frilanstjenester fra "
            "en leverandør i utlandet (for eksempel Storbritannia, EU eller USA), faktureres det "
            "uten norsk mva. Registrer leverandørfakturaen i fakturavalutaen (GBP, EUR, USD mfl.) "
            "på /leverandorfaktura/ (Norges Bank-kurs hentes automatisk), før på 6700 (eller "
            "6810/7320) og bruk omvendt avgiftsplikt (kode 86 med fradragsrett, kode 87 uten). "
            "Betal fra Norge via direkte PSD2-utenlandsbetaling (IBAN og BIC/SWIFT), pain.001 "
            "på /betalinger/ eller nettbanken; eventuell valutadifferanse føres automatisk på "
            "8060 eller 8160. Utføres fysisk arbeid i Norge av utenlandsk oppdragstaker, må "
            "oppdraget også vurderes for RF-1199 hos Skatteetaten."
        ),
        recommended_account="6700",
        alternative_accounts=("6720", "6810", "7320", "8060", "8160"),
        vat_rule=(
            "Omvendt avgiftsplikt 25 %: kode 86 (med fradragsrett, netto 0 kr) eller kode 87 "
            "(uten fradragsrett, eller ikke mva-registrert ved kjøp over 2 000 kr i kvartalet)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 3-30, § 11-3 og § 15-6, skatteloven § 6-1",
        app_path="/leverandorfaktura/",
    ),
    ScenarioEntry(
        id="markedsforing-norsk",
        title="Markedsføring og annonsering fra norsk leverandør",
        keywords=(
            "markedsføring",
            "markedsforing",
            "reklame",
            "annonse",
            "annonsering",
            "byrå",
            "design",
            "profilering",
            "finn.no",
            "skilt",
            "flyers",
        ),
        summary=(
            "Annonsering i norske medier, Finn.no, reklamebyrå, grafisk design og trykksaker "
            "fra norsk leverandør føres på 7320 Reklame og markedsføring."
        ),
        recommended_account="7320",
        alternative_accounts=("6810",),
        vat_rule="25 % inngående mva (kode 1).",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="markedsforing-utland",
        title="Annonsering fra utlandet (Meta, Google Ads, LinkedIn)",
        keywords=(
            "meta",
            "facebook",
            "instagram",
            "google ads",
            "google",
            "linkedin",
            "tiktok",
            "snapchat",
            "annonser utland",
            "omvendt avgiftsplikt",
        ),
        summary=(
            "Annonsering hos Meta (Irland), Google Ads (Irland), LinkedIn og tilsvarende "
            "utenlandske plattformer faktureres uten norsk mva når du oppgir ditt norske "
            "orgnr. Før kostnaden på 7320 med omvendt avgiftsplikt (kode 86 ved fradragsrett, "
            "kode 87 uten fradragsrett)."
        ),
        recommended_account="7320",
        alternative_accounts=("6810",),
        vat_rule=(
            "Omvendt avgiftsplikt 25 %: bruk kode 86 (med fradragsrett) eller "
            "kode 87 (uten fradragsrett)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 3-30 og § 11-3",
        app_path="/kontantstrom/",
    ),
    # --- Reise, diett og bil ---
    ScenarioEntry(
        id="reise-fly-tog-taxi",
        title="Fly, tog, buss og taxi på tjenestereise",
        keywords=(
            "fly",
            "flybillett",
            "sas",
            "norwegian",
            "widerøe",
            "tog",
            "vy",
            "flytoget",
            "buss",
            "ruter",
            "taxi",
            "uber",
            "reise",
            "tjenestereise",
        ),
        summary=(
            "Billetter til fly, tog, buss, trikk og taxi på yrkesreise føres på 7140 "
            "Reisekostnad. Innenlands persontransport i Norge har 12 % mva (kode 13). "
            "Utenlandsreiser og internasjonale flybilletter har ikke norsk mva og føres med "
            "kode 0. Ansattes utlegg og reiseregninger kan også registreres direkte på /reise/."
        ),
        recommended_account="7140",
        alternative_accounts=("7130",),
        vat_rule="12 % inngående mva (kode 13) for innenlands persontransport. Kode 0 for utland.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 5-3 og § 8-1, skatteloven § 6-1",
        app_path="/reise/",
    ),
    ScenarioEntry(
        id="hotell-overnatting",
        title="Hotell og overnatting på tjenestereise",
        keywords=(
            "hotell",
            "overnatting",
            "strawberry",
            "scandic",
            "thon",
            "airbnb",
            "frokost",
            "reise",
        ),
        summary=(
            "Hotellrom og overnatting på tjenestereise føres på 7140 Reisekostnad. I Norge er "
            "romutleie 12 % mva (kode 13), mens frokost og mat på hotellregningen har 25 % "
            "mva som IKKE er fradragsberettiget. Splitt derfor fakturaen på to linjer: rom med "
            "kode 13 og frokost/mat med kode 0. Utenlandske hotell føres uten norsk mva (kode 0)."
        ),
        recommended_account="7140",
        alternative_accounts=("7160", "7130"),
        vat_rule=(
            "12 % inngående mva (kode 13) på selve rommet i Norge. Ingen mva-fradrag (kode 0) "
            "på frokost/servering og på hotell i utlandet."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 5-5 og § 8-3 første ledd bokstav d",
        app_path="/reise/",
    ),
    ScenarioEntry(
        id="diett-reisegodtgjorelse",
        title="Diett og reisegodtgjørelse til ansatte",
        keywords=(
            "diett",
            "diettgodtgjørelse",
            "reiseregning",
            "nattillegg",
            "kostgodtgjørelse",
            "statens satser",
            "tjenestereise",
        ),
        summary=(
            f"Skattefri diett og nattillegg etter statens satser (for eksempel {_HOTEL_DIETT_2026} "
            "kr/døgn med overnatting på hotell i 2026) er opplysningspliktig på a-meldingen og "
            "føres på 7150 Diettkostnad, opplysningspliktig. Mat etter kvittering på tjenestereise "
            "føres på 7160 (ikke opplysningspliktig). Registrer hele reisen på /reise/ så Myntos "
            "beregner 2026-satsene automatisk."
        ),
        recommended_account="7150",
        alternative_accounts=("7160", "2910"),
        vat_rule="Ingen merverdiavgift (kode 0) på diettgodtgjørelse og mat etter regning.",
        tax_deductible="ja",
        applies_to="AS",
        legal_ref="Skattedirektoratets forskuddssatser 2026, mval. § 8-3 bokstav d",
        app_path="/reise/",
    ),
    ScenarioEntry(
        id="km-godtgjorelse-ansatt",
        title="Kilometergodtgjørelse til ansatt med privat bil",
        keywords=(
            "km",
            "kilometer",
            "kilometergodtgjørelse",
            "bilgodtgjørelse",
            "kjøregodtgjørelse",
            "kjoregodtgjorelse",
            "privat bil",
            "3,50",
        ),
        summary=(
            "Når en ansatt (inkludert ansatt eier i eget AS) bruker privat bil i yrket, kan "
            "selskapet utbetale skattefri kilometergodtgjørelse på 3,50 kr per km (2026-sats). "
            "Kjøringen må dokumenteres med dato, fra/til, formål og antall km, og føres på "
            "7100 Bilgodtgjørelse, opplysningspliktig. Bruk /reise/ for automatisk beregning "
            "og bokføring mot 2910."
        ),
        recommended_account="7100",
        alternative_accounts=("2910", "7130"),
        vat_rule="Ingen merverdiavgift (kode 0).",
        tax_deductible="ja",
        applies_to="AS",
        legal_ref="Skattedirektoratets satser 2026, skattebetalingsforskriften § 5-6-12",
        app_path="/reise/",
    ),
    ScenarioEntry(
        id="privat-bil-enk",
        title="Privat bil i næring for ENK (inntil 6 000 km)",
        keywords=(
            "privat bil",
            "kjørebok",
            "kjorebok",
            "enk",
            "6000 km",
            "6 000 km",
            "yrkeskjøring",
            "bilfradrag",
        ),
        summary=(
            "Driver du ENK og kjører privat bil under 6 000 km i næring per år, får du et "
            "standardfradrag på 3,50 kr per km (2026) i stedet for å føre drivstoff og "
            "verkstedregninger i regnskapet. Kjøreboken føres på /reise/, som debiterer 7080 "
            "Bruk av privat bil i næring (ENK) og krediterer 2060 Privatkonto. Kjører du over "
            "6 000 km i året, regnes bilen som yrkesbil og skal inn i regnskapet."
        ),
        recommended_account="7080",
        alternative_accounts=("2060", "7000"),
        vat_rule="Ingen merverdiavgift (kode 0). Kjørebokfradrag gir ikke mva-fradrag.",
        tax_deductible="ja",
        applies_to="ENK",
        legal_ref="Skatteloven § 6-12, takseringsreglene (6 000 km-grensen)",
        app_path="/reise/",
    ),
    ScenarioEntry(
        id="firmabil-drivstoff-vedlikehold",
        title="Firmabil og næringsbil (drivstoff, lading, service, dekk)",
        keywords=(
            "bil",
            "firmabil",
            "næringsbil",
            "drivstoff",
            "bensin",
            "diesel",
            "elbil",
            "lading",
            "verksted",
            "service",
            "dekk",
            "bilforsikring",
            "varebil",
        ),
        summary=(
            "Kostnader til bedriftens egen bil føres på 7000 Drivstoff og bilkostnad (eller "
            "spesifisert på 7020 Vedlikehold og 7040 Forsikring/avgifter). For personbil er det "
            "IKKE mva-fradrag på kjøp, drift, lading eller vedlikehold. For varebil klasse 2 "
            "(grønne skilter) og lastebil kan du kreve 25 % mva-fradrag."
        ),
        recommended_account="7000",
        alternative_accounts=("7020", "7040"),
        vat_rule=(
            "Personbil: ingen mva-fradrag (kode 0). Varebil klasse 2 / lastebil: 25 % inngående "
            "mva (kode 1) på drivstoff, lading og service, kode 0 på forsikring og avgifter."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 8-4, skatteloven § 6-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="parkering-bompenger-ferge",
        title="Parkering, bompenger og ferge",
        keywords=(
            "parkering",
            "bompenger",
            "bompassering",
            "autopass",
            "ferge",
            "easypark",
            "apcoa",
            "fremtind service",
        ),
        summary=(
            "Bompenger, ferge og parkering på yrkesreise føres på 7140 Reisekostnad (eller "
            "7000 for bedriftens egen bil). Bompenger er offentlig avgift uten mva, og "
            "parkering for personbil gir ikke mva-fradrag. For varebil klasse 2 kan parkering "
            "ha 25 % mva-fradrag (kode 1)."
        ),
        recommended_account="7140",
        alternative_accounts=("7000", "7130"),
        vat_rule=(
            "Bompenger: kode 0. Ferge med bil: 12 % mva (kode 13) på persontransport for "
            "yrkesreise. Parkering: kode 0 for personbil, kode 1 (25 %) for varebil klasse 2."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 8-4 og § 5-3",
        app_path="/reise/",
    ),
    # --- Varekjøp, import, frakt og leasing ---
    ScenarioEntry(
        id="varekjop-innenlands",
        title="Varekjøp fra norsk leverandør (videresalg og råvarer)",
        keywords=(
            "varekjøp",
            "varekjop",
            "varer",
            "råvarer",
            "innkjøp",
            "videresalg",
            "varelager",
            "materialer",
            "grossist",
        ),
        summary=(
            "Varer du kjøper inn for videresalg eller som går direkte inn i produksjon av "
            "varer/tjenester du selger, føres på 4000 Varekjøp. Ubetalte leverandørfakturaer "
            "kan føres på /leverandorfaktura/ (eller fra /innkommende/ ved EHF/e-post)."
        ),
        recommended_account="4000",
        alternative_accounts=("2400", "6100"),
        vat_rule="25 % inngående mva (kode 1), eller 15 % (kode 11) for næringsmidler.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 8-1",
        app_path="/leverandorfaktura/",
    ),
    ScenarioEntry(
        id="vareimport-utland",
        title="Vareimport fra utlandet og innførselsmva",
        keywords=(
            "import",
            "innførsel",
            "innforsel",
            "toll",
            "tollpass",
            "tollgebyr",
            "omfortolling",
            "utleggsgebyr",
            "utlegg mva",
            "voec",
            "kina",
            "aliexpress",
            "temu",
            "amazon",
            "alibaba",
            "ebay",
            "kjøp fra utlandet",
            "pakke fra utlandet",
            "speditør",
            "dhl",
            "fedex",
            "ups",
            "utland",
            "kode 81",
            "kode 14",
        ),
        summary=(
            "Når en mva-registrert bedrift importerer varer fra utlandet (for eksempel fra Kina, "
            "EU, USA, AliExpress, Temu eller Amazon), fakturerer leverandøren uten norsk mva "
            "(VOEC-ordningen gjelder bare forbrukere, ikke næringsdrivende). Selve varekjøpet "
            "føres på 4000 med kode 81 (25 % innførselsmva med fradragsrett) eller kode 83 "
            "(15 % matvarer) basert på tolldeklarasjonen. Får du regning fra speditør (UPS, "
            "DHL, FedEx eller Posten) med både «Utlegg MVA» og mva-fritt «Utleggsgebyr» / "
            "omfortolling, føres det som et sammensatt bilag: mva-beløpet på 2710 med kode 14 "
            "(eller 15) og utleggsgebyret på 4000 (eller 6100) med kode 0."
        ),
        recommended_account="4000",
        alternative_accounts=("2710", "6100"),
        vat_rule=(
            "Innførsel med omvendt avgiftsplikt: kode 81 (25 %, fradragsrett) eller kode 83 "
            "(15 %, mat). Ren mva-faktura fra speditør/tollpass: kode 14 (25 %) eller 15 (15 %), "
            "og kode 0 på mva-fritt utleggsgebyr."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 11-1 annet ledd og § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="frakt-transport-salg",
        title="Frakt, budbil og transport ved salg",
        keywords=(
            "frakt",
            "transport",
            "bring",
            "postnord",
            "posten",
            "budbil",
            "pakke",
            "levering",
            "sending",
        ),
        summary=(
            "Fraktkostnader for å sende varer til kunder føres på 6100 Frakt og "
            "transportkostnad ved salg. Frakt på innkjøpte varer (inngående frakt) kan føres "
            "sammen med varekjøpet på 4000."
        ),
        recommended_account="6100",
        alternative_accounts=("4000", "6940"),
        vat_rule=(
            "25 % inngående mva (kode 1) i Norge. Kode 0 ved grenseoverskridende varetransport."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 6-28 og § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="porto-brevpost",
        title="Porto, frimerker og brevpost",
        keywords=(
            "porto",
            "frimerker",
            "posten",
            "brev",
            "rekommandert",
            "postboks",
        ),
        summary=(
            "Porto, frimerker, postboksleie og mindre postsendinger føres på 6940 Porto (eller "
            "6800 Kontorrekvisita)."
        ),
        recommended_account="6940",
        alternative_accounts=("6800", "6100"),
        vat_rule="25 % inngående mva (kode 1).",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="leie-utstyr-leasing",
        title="Leie av utstyr, maskiner og leasing av bil",
        keywords=(
            "leie",
            "leasing",
            "leie av utstyr",
            "leiebil",
            "maskinleie",
            "kaffemaskin",
            "skriver",
            "kopimaskin",
            "bil-leasing",
        ),
        summary=(
            "Løpende leie av maskiner, verktøy, kaffemaskin, skriver eller utstyr føres på "
            "6400. Langtidsleie/leasing av bil føres på 6440. Husk at leasing av personbil "
            "IKKE gir mva-fradrag, mens utstyr og varebil klasse 2 gir 25 % mva-fradrag."
        ),
        recommended_account="6400",
        alternative_accounts=("6440", "7000"),
        vat_rule=(
            "25 % inngående mva (kode 1) for maskiner, utstyr og varebil klasse 2. Ingen "
            "mva-fradrag (kode 0) for leasing av personbil."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 8-4, skatteloven § 6-1",
        app_path="/kontantstrom/",
    ),
    # --- Lønn, feriepenger, AGA og OTP ---
    ScenarioEntry(
        id="lonn-feriepenger-aga-otp",
        title="Fastlønn, feriepenger, arbeidsgiveravgift og OTP",
        keywords=(
            "lønn",
            "lonn",
            "fastlønn",
            "ta ut penger",
            "ta ut lønn",
            "lønn til eier",
            "eierlønn",
            "uttak fra as",
            "privat forbruk",
            "lønn til meg selv",
            "ansette meg selv",
            "feriepenger",
            "arbeidsgiveravgift",
            "aga",
            "otp",
            "pensjon",
            "forskuddstrekk",
            "skattetrekk",
            "a-melding",
        ),
        summary=(
            "Lønn til ansatte (inkludert deg selv når du vil ta ut penger fra eget AS) skal "
            "kjøres gjennom /lonn/ og innrapporteres i a-meldingen på /amelding/. Myntos "
            "posterer bruttolønn på 5000, feriepenger på 5020, arbeidsgiveravgift på "
            "5400/5401 og OTP på 5940 automatisk. Fra 1. januar 2026 er skattetrekkskonto "
            "(1950) avviklet: forskuddstrekk på 2600 betales direkte til Skatteetaten senest "
            "første virkedag etter lønnsutbetaling."
        ),
        recommended_account="5000",
        alternative_accounts=("5020", "5400", "5940", "2600"),
        vat_rule="Ingen merverdiavgift (kode 0). Lønn og personalkostnader er utenfor mva-loven.",
        tax_deductible="ja",
        applies_to="AS",
        legal_ref="Skattebetalingsloven § 5-12 (2026-reformen), a-opplysningsloven, OTP-loven",
        app_path="/lonn/",
    ),
    ScenarioEntry(
        id="sykepenger-arbeidsgiverperiode",
        title="Sykepenger, arbeidsgiverperiode (16 dager) og refusjon fra NAV",
        keywords=(
            "sykepenger",
            "sykmelding",
            "sykemelding",
            "sykefravær",
            "sykefravaer",
            "syk",
            "syk ansatt",
            "arbeidsgiverperiode",
            "arbeidsgiverperioden",
            "16 dager",
            "nav",
            "nav refusjon",
            "refusjon nav",
            "refusjon sykepenger",
            "inntektsmelding",
            "6g",
            "48 dager",
            "1579",
            "5800",
        ),
        summary=(
            "Når en ansatt er sykmeldt, betaler arbeidsgiver sykepenger i arbeidsgiverperioden "
            "de første 16 kalenderdagene som vanlig lønn på konto 5000 (med arbeidsgiveravgift "
            "på 5400 og feriepenger på 5020). Fra og med dag 17 overtar NAV sykepengene etter "
            "at du sender inntektsmelding fra /fravaer/ (begrenset oppad til 6G). Forskutterer "
            "bedriften lønn utover dag 16, bokføres refusjonskravet mot NAV på debet 1579 Krav "
            "på refusjon fra NAV mot kredit 5800 Refusjon av sykepenger (samt tilhørende "
            "reduksjon av arbeidsgiveravgift på 5400). NAV dekker feriepenger av sykepenger "
            "kun for de første 48 sykepengedagene i opptjeningsåret. I et ENK har eier uten "
            "ansatte 16 dagers ventetid før eventuell utbetaling direkte fra NAV."
        ),
        recommended_account="1579",
        alternative_accounts=("5000", "5800", "5400", "5020"),
        vat_rule="Ingen merverdiavgift (kode 0). Lønn og NAV-refusjoner er utenfor mva-loven.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Folketrygdloven § 8-19, § 8-22 og § 8-33, ferieloven § 10 nr. 4",
        app_path="/lonn/",
    ),
    # --- Egenkapital, utbytte, privatuttak og skatt ---
    ScenarioEntry(
        id="utbytte-as",
        title="Utbytte og uttak av penger til aksjonærer i AS",
        keywords=(
            "utbytte",
            "aksjeutbytte",
            "tilleggsutbytte",
            "generalforsamling",
            "rf-1086",
            "aksjonær",
            "aksjonærlån",
            "aksjonaerlan",
            "låne av eget as",
            "ta ut penger",
            "ta ut penger fra as",
            "ta ut penger fra selskapet",
            "uttak",
            "uttak fra as",
            "privatuttak as",
            "privat forbruk",
            "eieruttak",
            "penger ut av selskapet",
            "8920",
            "2800",
        ),
        summary=(
            "I et AS er selskapet en egen juridisk person, så du kan ikke gjøre vanlig "
            "privatuttak slik som i ENK. Lovlige måter å ta ut penger fra et AS på er vanlig "
            "lønn (5000 via /lonn/), vedtatt utbytte fra fri egenkapital, eller tilbakebetaling "
            "av dokumenterte utlegg (2910) og lån du tidligere har gitt selskapet (2255/2915). "
            "Utbytte er disponering av overskudd (ikke kostnad): ved årsavslutning debiteres "
            "8920 og krediteres 2800 Avsatt utbytte, og ved utbetaling etter "
            "generalforsamlingsvedtak debiteres 2800 mot 1920 Bankinnskudd. Registrer utbytte "
            "på /aksjonaer/ for riktig RF-1086. Advarsel: lån eller uformelle uttak fra AS "
            "til personlig aksjonær (aksjonærlån) beskattes som hovedregel umiddelbart som "
            "utbytte etter skatteloven § 10-11 uten fradrag for selskapet."
        ),
        recommended_account="8920",
        alternative_accounts=("2800", "2050", "5000", "2255"),
        vat_rule="Ingen merverdiavgift (kode 0).",
        tax_deductible="nei",
        applies_to="AS",
        legal_ref=(
            "Aksjeloven § 8-1 og § 8-2, skatteloven § 10-11, "
            "skatteforvaltningsloven § 7-7 (RF-1086)"
        ),
        app_path="/aksjonaer/",
    ),
    ScenarioEntry(
        id="privatuttak-enk",
        title="Privatuttak og innskudd av egne penger (ENK)",
        keywords=(
            "privatuttak",
            "uttak",
            "privat forbruk",
            "privat bruk",
            "lønn i enk",
            "lønn til meg selv",
            "ta ut penger",
            "ta ut penger fra enk",
            "ta ut penger fra selskapet",
            "overføre til privatkonto",
            "eieruttak",
            "privatkonto",
            "egenkapitalinnskudd",
            "innskudd",
            "2060",
        ),
        summary=(
            "I et enkeltpersonforetak (ENK) kan du ikke ansette deg selv eller ta ut lønn. "
            "Penger du overfører fra firmakonto til privat forbruk føres som «Uttak til eier» "
            "på 2060 Privatkonto (ikke en kostnad). Setter du inn egne penger i foretaket, "
            "føres det som «Innskudd fra eier» på 2050 (ikke inntekt). Du skatter av "
            "overskuddet i foretaket uansett hvor mye du tar ut."
        ),
        recommended_account="2060",
        alternative_accounts=("2050",),
        vat_rule="Ingen merverdiavgift (kode 0).",
        tax_deductible="nei",
        applies_to="ENK",
        legal_ref="Skatteloven § 12-10, regnskapsloven / NS 4102 klasse 2",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="forskuddsskatt-as",
        title="Forskuddsskatt og selskapsskatt i AS",
        keywords=(
            "forskuddsskatt",
            "selskapsskatt",
            "betalbar skatt",
            "skatteetaten",
            "restskatt",
            "2540",
            "2500",
        ),
        summary=(
            "Et AS betaler forskuddsskatt i to terminer (15. februar og 15. april året etter "
            "inntektsåret). Selve skattekostnaden (22 %) bokføres ved årsavslutning på 8300 "
            "mot 2500 Betalbar skatt. Når du betaler forskuddsskatt eller restskatt til "
            "Skatteetaten, føres utbetalingen mot 2540 (eller direkte mot 2500) slik at "
            "skattegjelden gjøres opp. Skatt er aldri en fradragsberettiget driftskostnad."
        ),
        recommended_account="2540",
        alternative_accounts=("2500", "8300"),
        vat_rule="Ingen merverdiavgift (kode 0).",
        tax_deductible="nei",
        applies_to="AS",
        legal_ref="Skattebetalingsloven § 10-20, skatteloven § 6-15",
        app_path="/manuelt-bilag/",
    ),
    ScenarioEntry(
        id="forskuddsskatt-enk",
        title="Forskuddsskatt for eier i ENK",
        keywords=(
            "forskuddsskatt enk",
            "forskuddsskatt",
            "personlig skatt",
            "restskatt enk",
            "skatt enk",
        ),
        summary=(
            "I et enkeltpersonforetak (ENK) er det du personlig som er skattesubjekt, ikke "
            "foretaket. Betaler du forskuddsskatt fra firmakontoen, skal den føres som «Uttak "
            "til eier» på 2060 Privatkonto. Den er ikke en driftskostnad og gir ikke fradrag "
            "i næringsregnskapet."
        ),
        recommended_account="2060",
        alternative_accounts=("2050",),
        vat_rule="Ingen merverdiavgift (kode 0).",
        tax_deductible="nei",
        applies_to="ENK",
        legal_ref="Skatteloven § 2-1 og § 6-15",
        app_path="/kontantstrom/",
    ),
    # --- Stiftelse, kompetanse, kontingenter og gebyrer ---
    ScenarioEntry(
        id="stiftelseskostnader",
        title="Stiftelseskostnader og registreringsgebyr i Brønnøysund",
        keywords=(
            "stiftelse",
            "stiftelseskostnader",
            "brønnøysund",
            "brreg",
            "foretaksregisteret",
            "registreringsgebyr",
            "etablering",
        ),
        summary=(
            "Registreringsgebyr til Brønnøysundregistrene ved stiftelse av selskap er et "
            "offentlig gebyr uten mva. Før gebyret på 7790 Annen driftskostnad (eller 6700 "
            "hvis det gjelder advokat/revisor ved stiftelsen). Merk at et AS kan dekke "
            "stiftelseskostnader av aksjekapitalen når dette er oppgitt i stiftelsesdokumentet."
        ),
        recommended_account="7790",
        alternative_accounts=("6700", "2000"),
        vat_rule="Ingen merverdiavgift (kode 0) på gebyr til Brønnøysundregistrene.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Aksjeloven § 2-5, skatteloven § 6-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="kurs-konferanse",
        title="Kurs, konferanser og faglig oppdatering",
        keywords=(
            "kurs",
            "konferanse",
            "seminar",
            "webinar",
            "etterutdanning",
            "opplæring",
            "utdanning",
            "sertifisering",
        ),
        summary=(
            "Fagkurs, seminarer og oppdatering som holder kunnskapen ved like innen dagens "
            "virksomhet er fradragsberettiget og føres på 6860 Møte, kurs og oppdatering "
            "(eller 7790). Merk at grunnutdanning for å komme inn i et nytt yrke normalt ikke "
            "gir skattefradrag. Undervisning er ofte mva-unntatt, mens kommersielle "
            "konferanser ofte har 25 % mva."
        ),
        recommended_account="6860",
        alternative_accounts=("7790", "7140"),
        vat_rule=(
            "Følg fakturaen: kode 0 hvis undervisning/kurs er mva-unntatt, kode 1 (25 %) når "
            "norsk mva står på fakturaen (unntatt eventuell serveringsandel)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1, mval. § 3-5",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="faglitteratur-boker",
        title="Faglitteratur, bøker og aviser",
        keywords=(
            "bok",
            "bøker",
            "fagbok",
            "faglitteratur",
            "avis",
            "tidsskrift",
            "dn",
            "e24",
            "abonnement avis",
        ),
        summary=(
            "Fagbøker, oppslagsverk og bransjetidsskrifter som er relevante for driften føres "
            "på 6840 Aviser, tidsskrifter og faglitteratur (eller 6800). Trykte bøker, e-bøker "
            "og elektroniske nyhetstjenester er fritatt for mva (0 %)."
        ),
        recommended_account="6840",
        alternative_accounts=("6800",),
        vat_rule=(
            "0 % mva (kode 0) på bøker, aviser og digitale nyheter. 25 % (kode 1) på øvrige blader."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 6-1, § 6-3 og § 6-4",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="kontingenter-forening",
        title="Kontingenter til bransjeforening og fagorganisasjon",
        keywords=(
            "kontingent",
            "medlemskontingent",
            "bransjeforening",
            "nho",
            "virke",
            "bondelaget",
            "forening",
            "medlemskap",
        ),
        summary=(
            "Kontingent til arbeidsgiverforening eller landsomfattende yrkes- og "
            "næringsorganisasjon med fradragsrett føres på 7400 (innenfor skattelovens "
            "beløpsgrenser). Øvrige medlemskap og foreningskontingenter uten skattefradrag "
            "føres på 7410. Kontingenter er normalt unntatt mva."
        ),
        recommended_account="7400",
        alternative_accounts=("7410", "7790"),
        vat_rule="Ingen merverdiavgift (kode 0) på ordinære medlemskontingenter.",
        tax_deductible="delvis",
        applies_to="alle",
        legal_ref="Skatteloven § 6-19 og § 6-20, mval. § 3-13",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="boter-parkeringsbot",
        title="Bøter, parkeringsbot og fartsbot",
        keywords=(
            "bot",
            "bøter",
            "parkeringsbot",
            "parkeringsgebyr",
            "fartsbot",
            "kontrollsanksjon",
            "forelegg",
            "trafikkbot",
        ),
        summary=(
            "Bøter, fartsbøter, parkeringsgebyrer og kontrollsanksjoner gir IKKE skattefradrag "
            "(det samme gjelder tvangsmulkt og forsinkelsesgebyr til det offentlige). Før på "
            "7798 Annen kostnad, ikke fradragsberettiget slik at posten er enkel å skille ut "
            "ved skattemeldingen."
        ),
        recommended_account="7798",
        alternative_accounts=("7790",),
        vat_rule="Ingen merverdiavgift (kode 0).",
        tax_deductible="nei",
        applies_to="alle",
        legal_ref="Skatteloven § 6-1 (ikke-fradragsberettigede sanksjoner)",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="tvangsmulkt-og-forsinkelsesgebyr",
        title="Tvangsmulkt, forsinkelsesgebyr og tilleggsskatt",
        keywords=(
            "tvangsmulkt",
            "forsinkelsesgebyr",
            "tilleggsskatt",
            "rettsgebyr",
            "for sen levering",
            "sen levering",
            "for sent",
            "brønnøysund gebyr",
            "skatteetaten gebyr",
            "årsregnskap for sent",
            "a-melding for sent",
            "mva-melding for sent",
            "skattemelding for sent",
            "straffegebyr",
            "1345",
            "1380",
            "7798",
        ),
        summary=(
            "Tvangsmulkt fra Skatteetaten (ved for sen mva-melding, a-melding, "
            "aksjonærregisteroppgave eller skattemelding), forsinkelsesgebyr fra "
            "Brønnøysundregistrene (ved for sent årsregnskap) og tilleggsskatt gir IKKE "
            "skattefradrag (skatteloven § 6-1). Før beløpet på 7798 Annen kostnad, ikke "
            "fradragsberettiget med kode 0. Satsene beregnes i rettsgebyr (R), der "
            "1 R er 1 380 kr i 2027 (1 345 kr i 2026): tvangsmulkt hos Skatteetaten er "
            "normalt 0,5 R per dag (0,1 R per ansatt per dag for a-melding), mens "
            "forsinkelsesgebyr for årsregnskap er 1 R per uke (uke 1-8), 2 R per uke "
            "(uke 9-18) og 3 R per uke (uke 19-26). Følg alle lovpålagte frister på "
            "/frister/ for å unngå gebyrer."
        ),
        recommended_account="7798",
        alternative_accounts=("7790",),
        vat_rule="Ingen merverdiavgift (kode 0). Offentlige sanksjoner er utenfor mva-loven.",
        tax_deductible="nei",
        applies_to="alle",
        legal_ref=(
            "Skatteloven § 6-1, skatteforvaltningsloven § 14-1, regnskapsloven § 8-3, "
            "rettsgebyrloven § 1 (2027: 1 R = 1 380 kr; 2026: 1 345 kr)"
        ),
        app_path="/frister/",
    ),
    # --- Salg, fordringer, mva-oppgjør, lån og periodisering ---
    ScenarioEntry(
        id="salgsinntekt-faktura",
        title="Salgsinntekt (varer og tjenester, med eller uten mva)",
        keywords=(
            "salg",
            "salgsinntekt",
            "inntekt",
            "faktura",
            "konsulent",
            "eksport",
            "tjeneste",
            "3000",
            "3100",
            "3120",
            "3200",
        ),
        summary=(
            "Ordinært avgiftspliktig salg i Norge føres på 3000 (25 %, kode 3), 3010 (15 % mat, "
            "kode 31) eller 3020 (12 % persontransport/overnatting, kode 33). Avgiftsfritt salg "
            "(0 % mva, kode 5, f.eks. bøker) og vanlig salg før mva-registrering føres på 3100, "
            "mens omsetning unntatt fra mva-loven (f.eks. helse eller undervisning) føres på 3200 "
            "(kode 6, teller ikke mot 50 000 kr-grensen). Salg til kunder i utlandet (utførsel) "
            "føres på 3120 (kode 52). Opprett faktura på /faktura/ for automatisk nummerering, "
            "EHF og reskontro."
        ),
        recommended_account="3000",
        alternative_accounts=("3010", "3020", "3100", "3120", "3200"),
        vat_rule=(
            "Kode 3 (25 %), kode 31 (15 %), kode 33 (12 %), kode 5 (avgiftsfritt 0 %), "
            "kode 6 (utenfor mva) eller kode 52 (eksport 0 %)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Bokføringsforskriften § 5-1, mval. § 3-1, § 5-1 og § 6-21",
        app_path="/faktura/",
    ),
    ScenarioEntry(
        id="eksport-utland",
        title="Salg og fakturering til kunder i utlandet (eksport)",
        keywords=(
            "eksport",
            "utførsel",
            "utland",
            "utenlandsk kunde",
            "faktura utland",
            "engelsk faktura",
            "storbritannia",
            "uk",
            "gbp",
            "eur",
            "usd",
            "valuta",
            "valutafaktura",
            "iban",
            "swift",
            "bic",
            "kode 52",
            "3120",
        ),
        summary=(
            "Salg av varer og fjernleverbare tjenester til kunder utenfor Norge (for eksempel "
            "Storbritannia, EU eller USA) er normalt avgiftsfri utførsel på konto 3120 med "
            "mva-kode 52 (0 % mva). På /faktura/ kan du velge engelsk PDF og e-post, fakturere "
            "i GBP, EUR, USD eller annen valuta med automatisk kurs fra Norges Bank, og vise "
            "selskapets IBAN og BIC/SWIFT. Valutadifferanse ved innbetaling føres automatisk på "
            "8060 eller 8160, og årsavslutningens valutavurdering (§ 5-9) finnes på "
            "/leverandorfaktura/. Merk at Myntos fører regnskap for norske selskaper (NS 4102 "
            "og NOK), ikke utenlandskregistrerte selskaper."
        ),
        recommended_account="3120",
        alternative_accounts=("3000", "3100", "8060", "8160"),
        vat_rule=(
            "Avgiftsfri utførsel (0 % mva): bruk kode 52 (mval. § 6-21 / § 6-22). Faktura i "
            "utenlandsk valuta viser lovpålagt mva-omregning i NOK (§ 5-1-1 nr. 6)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftsloven § 6-21 og § 6-22, bokføringsforskriften § 5-1-1 nr. 6",
        app_path="/faktura/",
    ),
    ScenarioEntry(
        id="tap-pa-fordring",
        title="Tap på fordring (kunde som ikke betaler)",
        keywords=(
            "tap på fordring",
            "tap pa fordring",
            "tap på krav",
            "konkurs",
            "ubetalt faktura",
            "inkasso",
            "7830",
        ),
        summary=(
            "Når en kundefaktura er endelig konstatert tapt (for eksempel konkurs, avsluttet "
            "inkasso eller foreldet krav), føres tapet på 7830 Tap på fordringer mot 1500 "
            "Kundefordringer. Du kan også kreve tilbake utgående mva du tidligere innbetalte "
            "på salget. I Myntos gjør du dette direkte på fakturaen under /faktura/ («Tap på "
            "fordring»), eller som justering på /mva-justeringer/."
        ),
        recommended_account="7830",
        alternative_accounts=("1500", "2710"),
        vat_rule=(
            "Tilbakeføring av tidligere beregnet mva med spesifikasjon «tapPåKrav» i mva-meldingen."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-2 annet ledd, mval. § 4-7 første ledd",
        app_path="/faktura/",
    ),
    ScenarioEntry(
        id="purregebyr-forsinkelsesrente",
        title="Purregebyr og forsinkelsesrente til kunde",
        keywords=(
            "purring",
            "purregebyr",
            "inkasso",
            "inkassovarsel",
            "inkassosats",
            "standardkompensasjon",
            "forsinkelsesrente",
            "morarente",
            "38 kr",
            "3900",
            "8050",
        ),
        summary=(
            "Purregebyr og B2B standardkompensasjon føres på 3900 Annen driftsinntekt og "
            "forsinkelsesrente på 8050 Renteinntekt, begge uten mva. Maksimalt purregebyr "
            "er 38 kr (1/20 av inkassosatsen på 750 kr fra 2026, tidligst 14 dager etter "
            "forfall med minst 14 dagers ny frist, maks to gebyrbelagte varsler). Ved salg "
            "til næringsdrivende (B2B) kan du i stedet kreve standardkompensasjon på "
            "420 kr i 1. halvår 2027 (2026: 460 kr i 1. halvår og 430 kr i 2. halvår), "
            "som ikke kan kombineres med purregebyr på samme krav. Lovbestemt "
            "forsinkelsesrente er 12,50 % p.a. i 1. halvår 2027 (FOR-2026-12-17-2976; "
            "2026: 12,00 % i 1. halvår og 12,25 % i 2. halvår). Send purring og "
            "inkassovarsel direkte fra den forfalte fakturaen på /faktura/."
        ),
        recommended_account="3900",
        alternative_accounts=("8050", "1500"),
        vat_rule="Ingen merverdiavgift (kode 0). Purregebyr og forsinkelsesrente er unntatt mva.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref=(
            "Inkassoforskriften § 1-2 og § 1-3, forsinkelsesrenteloven § 3 og § 3a, "
            "FOR-2026-12-17-2976, mval. § 3-6"
        ),
        app_path="/faktura/",
    ),
    ScenarioEntry(
        id="mva-oppgjor",
        title="Mva-oppgjør (betale eller få tilbake mva fra Skatteetaten)",
        keywords=(
            "mva oppgjør",
            "mva-oppgjør",
            "betale mva",
            "mva til gode",
            "mva tilbake",
            "skatteetaten mva",
            "2740",
        ),
        summary=(
            "Når en mva-termin er levert på /mva/, samles skyldig eller tilgode mva på 2740 "
            "Oppgjørskonto merverdiavgift. Selve bankbetalingen til eller utbetalingen fra "
            "Skatteetaten føres mot 2740 med kode 0 («Oppgjør av mva-melding til Skatteetaten» "
            "eller «Utbetaling av mva-melding fra Skatteetaten»). Dette er oppgjør av balansepost "
            "og er aldri en ny kostnad eller inntekt."
        ),
        recommended_account="2740",
        alternative_accounts=("2700", "2710"),
        vat_rule="Ingen merverdiavgift (kode 0). Skal ikke inn i neste mva-melding.",
        tax_deductible="nei",
        applies_to="alle",
        legal_ref="Bokføringsloven, NS 4102 konto 2740",
        app_path="/mva/",
    ),
    ScenarioEntry(
        id="lan-avdrag-renter",
        title="Lån, nedbetaling (avdrag) og rentekostnader",
        keywords=(
            "lån",
            "lan",
            "lånet",
            "lånt",
            "låne",
            "låneopptak",
            "avdrag",
            "nedbetaling",
            "renter",
            "rentekostnad",
            "banklån",
            "pantelån",
            "kassekreditt",
            "terminbeløp",
            "2220",
            "2240",
            "2290",
            "2380",
            "2255",
            "8150",
        ),
        summary=(
            "Opptak av bank- eller utstyrslån føres på 2220 Gjeld til kredittinstitusjoner "
            "(eller 2240 Pantelån / 2290 Annen langsiktig gjeld / 2380 Kortsiktig gjeld), "
            "aldri på 2400 Leverandørgjeld og aldri som inntekt. I ENK føres private lån "
            "skutt inn i foretaket mot 2060 Privatkonto / 2050 Annen egenkapital. Ved "
            "terminbeløp deles betalingen i avdrag på 2220 (reduserer gjeld, ikke kostnad), "
            "renter på 8150 Rentekostnad (skattefradrag) og termingebyr på 7770 Bank- og "
            "kortgebyr. Bruk /laan/ eller /kontantstrom/."
        ),
        recommended_account="2220",
        alternative_accounts=("8150", "7770", "2240", "2290", "2380"),
        vat_rule="Ingen merverdiavgift (kode 0). Lån og renter er unntatt mva.",
        tax_deductible="delvis",
        applies_to="alle",
        legal_ref="Skatteloven § 6-40 (rentefradrag), mval. § 3-6",
        app_path="/laan/",
    ),
    ScenarioEntry(
        id="periodisering-forskudd",
        title="Periodisering av forskuddsbetalte kostnader og uopptjent inntekt",
        keywords=(
            "periodisering",
            "forskuddsbetalt",
            "årsabonnement",
            "uopptjent inntekt",
            "fordele kostnad",
            "1700",
            "2970",
            "2900",
        ),
        summary=(
            "Når du betaler for en tjeneste som gjelder flere måneder eller går over et "
            "årsskifte (for eksempel årsforsikring, årslisens eller husleie for neste år), "
            "skal kostnaden fordeles på periodene den gjelder. Mva føres på fakturadato, mens "
            "nettokostnaden mellomlagres på 1700 Forskuddsbetalte kostnader (eller 2970 "
            "Uopptjent inntekt for forskuddsfakturert salg) og resultatføres månedlig på "
            "/periodisering/."
        ),
        recommended_account="1700",
        alternative_accounts=("2970", "2900"),
        vat_rule=(
            "Mva fradragsføres eller innberettes i sin helhet på fakturadato "
            "(periodisering gjelder nettobeløpet)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref=(
            "Regnskapsloven § 4-1 (opptjenings- og sammenstillingsprinsippet), skatteloven § 14-2"
        ),
        app_path="/periodisering/",
    ),
    ScenarioEntry(
        id="valutagevinst-valutatap",
        title="Valutagevinst og valutatap (agio og disagio)",
        keywords=(
            "valuta",
            "valutagevinst",
            "valutatap",
            "agio",
            "disagio",
            "kursdifferanse",
            "valutakurs",
            "valutavurdering",
            "norges bank",
            "eur",
            "usd",
            "gbp",
            "sek",
            "8060",
            "8160",
        ),
        summary=(
            "Når en faktura i utenlandsk valuta (for eksempel EUR eller USD) betales til en "
            "annen kurs enn på fakturadato, oppstår en kursdifferanse. Kursgevinst føres på "
            "8060 Valutagevinst og kurstap på 8160 Valutatap. Begge er finansposter uten mva. "
            "Myntos beregner dette automatisk når du registrerer betaling på en valutafaktura."
        ),
        recommended_account="8160",
        alternative_accounts=("8060",),
        vat_rule="Ingen merverdiavgift (kode 0). Finanspost som ikke skal i mva-meldingen.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 14-5, regnskapsloven § 5-9",
        app_path="/faktura/",
    ),
    ScenarioEntry(
        id="renteinntekt-bank",
        title="Renteinntekt på bankkonto",
        keywords=(
            "renteinntekt",
            "bankrenter",
            "renter inn",
            "sparekonto",
            "innskuddsrente",
            "8050",
        ),
        summary=(
            "Renter som godskrives på bedriftens bankkonto ved årsslutt (eller månedlig) føres "
            "på 8050 Renteinntekt med kode 0. Husk å avstemme mot årsoppgaven fra banken før "
            "årsavslutning."
        ),
        recommended_account="8050",
        alternative_accounts=("1920",),
        vat_rule="Ingen merverdiavgift (kode 0). Finansinntekt er unntatt mva.",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 5-20, mval. § 3-6",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="kundeforskudd-overbetaling",
        title="Forskudd fra kunde eller overbetalt faktura",
        keywords=(
            "forskudd fra kunde",
            "forhåndsbetaling",
            "overbetaling",
            "betalt for mye",
            "depositum",
            "2900",
        ),
        summary=(
            "Penger en kunde betaler før du har levert varen eller tjenesten (eller når kunden "
            "betaler mer enn fakturabeløpet) er ikke inntekt ennå, men en kortsiktig gjeld til "
            "kunden på 2900 Forskudd fra kunder. Når du registrerer en overbetaling på "
            "/faktura/, bokfører Myntos overskytende beløp på 2900 automatisk."
        ),
        recommended_account="2900",
        alternative_accounts=("2970", "1500"),
        vat_rule="Ingen mva på rent forskudd før faktura utstedes (kode 0).",
        tax_deductible="nei",
        applies_to="alle",
        legal_ref="Bokføringsforskriften § 5-2-6, regnskapsloven § 4-1",
        app_path="/faktura/",
    ),
    ScenarioEntry(
        id="utlegg-ansatt-eier",
        title="Utlegg betalt privat av ansatt eller eier",
        keywords=(
            "utlegg",
            "betalt privat",
            "privat kort",
            "refusjon",
            "kvittering",
            "2910",
            "2060",
        ),
        summary=(
            "Har en ansatt (eller eier i AS) lagt ut privat for en bedriftskostnad, føres "
            "utlegget på /reise/ (som debiterer riktig kostnadskonto og krediterer 2910 Gjeld "
            "til ansatte, og deretter utbetales fra 1920). I et ENK kan kostnader betalt med "
            "privat kort føres mot 2060 Privatkonto."
        ),
        recommended_account="2910",
        alternative_accounts=("2060", "7790"),
        vat_rule=(
            "Mva følger den underliggende kvitteringen (husk at originalkvittering må vedlegges)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Bokføringsforskriften § 5-5 (dokumentasjon av utlegg)",
        app_path="/reise/",
    ),
    ScenarioEntry(
        id="aksjekapital-innskudd",
        title="Innbetaling av aksjekapital ved oppstart av AS",
        keywords=(
            "aksjekapital",
            "aksjonær",
            "aksjeeierbok",
            "starte as",
            "stiftelse",
            "innskudd as",
            "egenkapital",
            "2000",
            "30 000",
        ),
        summary=(
            "Når aksjonærene betaler inn aksjekapitalen (minimum 30 000 kr for AS) til "
            "selskapets bankkonto, er det innskutt egenkapital og ikke en inntekt. Føres ved "
            "debet 1920 Bankinnskudd og kredit 2000 Aksjekapital (via /inngaende-balanse/ "
            "eller /manuelt-bilag/). Registrer også aksjonærene i aksjeeierboken på /aksjonaer/."
        ),
        recommended_account="2000",
        alternative_accounts=("2050", "1920"),
        vat_rule="Ingen merverdiavgift (kode 0).",
        tax_deductible="nei",
        applies_to="AS",
        legal_ref="Aksjeloven § 3-1 og § 2-18",
        app_path="/inngaende-balanse/",
    ),
    ScenarioEntry(
        id="inngaende-balanse-oppstart",
        title="Inngående balanse (startverdier) ved oppstart med bankkontoer og egenkapital",
        keywords=(
            "inngående balanse",
            "startverdier",
            "startverdi",
            "startbalanse",
            "startsaldo",
            "åpningsbalanse",
            "forening",
            "stiftelse",
            "brukskonto",
            "sparekonto",
            "flere bankkontoer",
            "egenkapital",
            "annen egenkapital",
            "1920",
            "1921",
            "2050",
        ),
        summary=(
            "Startverdier (inngående balanse) ved oppstart i Myntos føres på /inngaende-balanse/, "
            "ikke som vanlig manuelt bilag. Før bankbeholdningen i debet på 1920 Bankinnskudd "
            "(brukskonto). Har foreningen eller bedriften også en sparekonto, opprett for eksempel "
            "1921 Sparekonto på /kontoplan/, klikk «Merk som bankkonto», registrer begge "
            "kontonumrene på /organisasjon/#selskap og koble dem under /betalinger/ -> "
            "Kontoavstemming. Før motposten i kredit på egenkapital: 2050 Annen egenkapital for "
            "forening og stiftelse (2000 Aksjekapital / 2050 for AS, 2050 / 2060 for ENK), samt "
            "eventuell gjeld på riktige 2xxx-kontoer. Bruk aldri 1500 Kundefordringer eller "
            "8xxx-kontoer som egenkapital."
        ),
        recommended_account="2050",
        alternative_accounts=("1920", "2000", "2060"),
        vat_rule=(
            "Ingen mva-kode på inngående balanse (ubetalt mva fra tidligere år føres på 2740, "
            "ikke 2700 eller 2710)."
        ),
        tax_deductible="nei",
        applies_to="alle",
        legal_ref="Bokføringsloven § 4, regnskapsloven § 6-2",
        app_path="/inngaende-balanse/",
    ),
    ScenarioEntry(
        id="salg-av-driftsmiddel",
        title="Salg eller utrangering av driftsmiddel (utstyr, bil, maskin)",
        keywords=(
            "salg av utstyr",
            "selge bil",
            "selge maskin",
            "avgang",
            "utrangering",
            "gevinst",
            "tap driftsmiddel",
            "3880",
            "7880",
        ),
        summary=(
            "Selger du utstyr som tidligere er aktivert på balansen (for eksempel på 1250 eller "
            "1280), er salgssummen ikke vanlig salgsinntekt på 3000. Registrer salget direkte "
            "på driftsmidlet under /anlegg/, så reduseres saldoen (og eventuell gevinst/tap "
            "håndteres på 3880/7880). Husk at salg av brukt driftsmiddel fra mva-pliktig "
            "virksomhet normalt har 25 % mva (unntatt personbil uten tidligere mva-fradrag)."
        ),
        recommended_account="1250",
        alternative_accounts=("3880", "7880", "1280"),
        vat_rule=(
            "25 % utgående mva (kode 3) på brukt utstyr. Kode 6 (unntatt) ved salg av personbil "
            "uten fradragsrett."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 14-44, mval. § 3-19",
        app_path="/anlegg/",
    ),
    ScenarioEntry(
        id="vedlikehold-utstyr-it",
        title="Reparasjon og vedlikehold av utstyr, maskiner og PC",
        keywords=(
            "reparasjon",
            "vedlikehold",
            "service",
            "knust skjerm",
            "reservedeler",
            "6620",
        ),
        summary=(
            "Reparasjon av PC, mobil, maskiner, verktøy eller inventar føres direkte som "
            "kostnad på 6620 Reparasjon og vedlikehold av utstyr (eller 6500 / 6810). Det "
            "krever ikke aktivering så lenge reparasjonen bare setter utstyret tilbake i vanlig "
            "stand."
        ),
        recommended_account="6620",
        alternative_accounts=("6500", "6810"),
        vat_rule="25 % inngående mva (kode 1).",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 6-11, mval. § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="landbruk-melk-slakt-tilskudd",
        title="Landbruk: melkeoppgjør, slakteoppgjør og produksjonstilskudd",
        keywords=(
            "landbruk",
            "gård",
            "bonde",
            "melk",
            "tine",
            "nortura",
            "slakt",
            "korn",
            "kraftfôr",
            "tilskudd",
            "produksjonstilskudd",
            "skogfond",
            "3071",
            "3410",
        ),
        summary=(
            "Slå på landbrukstillegg på /kontoplan/ for å få NIBIOs kontoer og riktige satser. "
            "Melk til meieri (3071), slaktedyr (3041) og korn (3001) har 25 % mva (ikke 15 %), "
            "fordi råvarene først blir næringsmidler etter foredling. Oppgjøret fra Tine eller "
            "Nortura er salgsdokumentet ditt, og trekk på oppgjøret føres som egne linjer. "
            "Produksjonstilskudd (3410-3490) er uten mva og inntektsføres i utbetalingsåret."
        ),
        recommended_account="3071",
        alternative_accounts=("3041", "3410", "4020"),
        vat_rule=(
            "25 % utgående mva (kode 3) på melk, slakt og korn. 15 % (kode 31) på poteter, "
            "grønnsaker og egg. Tilskudd: kode 0."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Merverdiavgiftshåndboken M-5-2.4, bokføringsforskriften § 5-2-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="inventar-mobler-under-30000",
        title="Kontormøbler, stol, skrivebord og innredning under 30 000 kr",
        keywords=(
            "møbler",
            "mobler",
            "kontorstol",
            "skrivebord",
            "pult",
            "hylle",
            "lampe",
            "ikea",
            "inventar",
            "6540",
        ),
        summary=(
            "Kontormøbler og innredning som koster under 30 000 kr per enhet (ekskl. mva ved "
            "fradragsrett) kostnadsføres direkte på 6540 Inventar (eller 6500 Verktøy og "
            "inventar). Koster et samlet møbel- eller innredningskjøp som hører sammen 30 000 "
            "kr eller mer med levetid minst 3 år, skal det aktiveres på 1250."
        ),
        recommended_account="6540",
        alternative_accounts=("6500", "1250"),
        vat_rule="25 % inngående mva (kode 1).",
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Skatteloven § 14-40, mval. § 8-1",
        app_path="/kontantstrom/",
    ),
    # --- Sammensatte bilag og retting / reversering av feil ---
    ScenarioEntry(
        id="sammensatt-bilag",
        title="Sammensatt bilag (dele opp én betaling på flere linjer eller mva-satser)",
        keywords=(
            "sammensatt bilag",
            "splitt",
            "splitte",
            "splitt betaling",
            "dele opp betaling",
            "flere linjer",
            "flere kontoer",
            "flere mva-satser",
            "blandet mva",
            "utleggsgebyr",
            "utlegg mva",
            "ups",
            "dhl",
            "fedex",
            "speditør",
            "avdrag og renter",
            "avregning",
        ),
        summary=(
            "Når én betaling eller kvittering gjelder to eller flere kostnadstyper eller ulike "
            "mva-satser, fører du et sammensatt bilag på /kontantstrom/ («Legg til linje») "
            "slik at hver del får riktig konto og mva-kode. Typiske eksempler er faktura fra "
            "UPS, DHL eller FedEx der «Utlegg MVA» føres på 2710 med kode 14 (25 % "
            "innførselsmva) og mva-fritt «Utleggsgebyr» føres på 4000 (eller 6100) med kode 0, "
            "kvittering med både 15 % mat og 25 % utstyr, hotellregning (rom 12 % kode 13, "
            "frokost kode 0), lånetrekk (avdrag på 2220 og renter på 8150) eller "
            "gårdsavregninger fra Tine og Nortura med trekk og tillegg."
        ),
        recommended_account="1920",
        alternative_accounts=("2710", "4000", "6800", "7140", "2220", "8150"),
        vat_rule=(
            "Velg riktig mva-kode på hver linje (for eksempel kode 14 på 2710 for utlegg mva "
            "og kode 0 på 4000 for utleggsgebyr, eller kode 11 for 15 % og kode 1 for 25 %)."
        ),
        tax_deductible="ja",
        applies_to="alle",
        legal_ref="Bokføringsloven § 7, bokføringsforskriften § 5-1, mval. § 8-1",
        app_path="/kontantstrom/",
    ),
    ScenarioEntry(
        id="reversere-rette-bilag",
        title="Rette feil eller reversere bokført bilag (kan ikke slettes)",
        keywords=(
            "slette bilag",
            "slett bilag",
            "slette",
            "feil",
            "feilføring",
            "feilforing",
            "rette bilag",
            "rette feil",
            "reversere",
            "reversering",
            "reversere bilag",
            "korrigere",
            "korrigering",
            "angre bilag",
            "angre",
            "motpostere",
            "motpostering",
            "omklassifisere",
            "feil konto",
            "feil mva",
            "feil beløp",
        ),
        summary=(
            "Etter bokføringsloven kan et bokført bilag aldri slettes eller endres i ettertid, "
            "fordi hele revisjonssporet må bevares i fem år. Gjorde du en feil (feil beløp, "
            "dato, konto eller mva-kode), reverserer du bilaget med et motbilag som nuller det "
            "ut, og fører deretter et nytt, riktig bilag med kryssreferanse. På /kontantstrom/ "
            "velger du «Rett opp / reverser» på betalingen, på /leverandorfaktura/ og "
            "/manuelt-bilag/ klikker du «Reverser», og en utstedt salgsfaktura på /faktura/ "
            "må alltid rettes med kreditnota."
        ),
        recommended_account="1920",
        alternative_accounts=("1500", "2400", "7790"),
        vat_rule=(
            "Reverseringen bruker samme mva-kode med motsatt fortegn slik at mva-meldingen "
            "korrigeres automatisk."
        ),
        tax_deductible="nei",
        applies_to="alle",
        legal_ref="Bokføringsloven § 9 og § 13, bokføringsforskriften § 5-1 og § 5-2-8",
        app_path="/bilag/",
    ),
)

SCENARIOS_BY_ID: dict[str, ScenarioEntry] = {entry.id: entry for entry in SCENARIOS}


GLOSSARY_TERMS: tuple[GlossaryTerm, ...] = (
    GlossaryTerm(
        id="debet-og-kredit",
        term="Debet og kredit",
        short_definition=(
            "De to sidene i dobbel bokføring. Hvert bilag må ha lik sum på debet og kredit. "
            "Eiendeler og kostnader øker på debet, mens inntekter, gjeld og egenkapital øker "
            "på kredit."
        ),
        example=(
            "Når du betaler 1 000 kr i husleie (uten mva) fra bankkontoen, føres 1 000 kr til "
            "debet på 6300 Leie av lokaler og 1 000 kr til kredit på 1920 Bankinnskudd."
        ),
        related_path="/manuelt-bilag/",
    ),
    GlossaryTerm(
        id="dobbel-bokforing",
        term="Dobbel bokføring",
        short_definition=(
            "Grunnprinsippet i alt norsk regnskap: hver økonomisk hendelse føres på minst to "
            "kontoer med lik sum i debet og kredit, slik at balansen alltid går opp."
        ),
        example=(
            "En utsendt faktura øker både salgsinntekten på 3000 (kredit) og det kunden "
            "skylder deg på 1500 Kundefordringer (debet)."
        ),
        related_path="/bilag/",
    ),
    GlossaryTerm(
        id="bilag",
        term="Bilag",
        short_definition=(
            "Dokumentasjonen som beviser en transaksjon i regnskapet, for eksempel en "
            "kvittering, faktura, bankutskrift eller lønnsslipp. Etter bokføringsloven må "
            "primærdokumentasjon oppbevares i fem år, og bokførte bilag kan ikke slettes, bare "
            "reverseres."
        ),
        example=(
            "PDF-fakturaen du laster opp på /kontantstrom/ eller mottar som EHF på "
            "/innkommende/ lagres fast sammen med bilagsnummeret."
        ),
        related_path="/bilag/",
    ),
    GlossaryTerm(
        id="hovedbok",
        term="Hovedbok",
        short_definition=(
            "En samlet oversikt over alle bokførte bilagslinjer sortert per regnskapskonto, "
            "med inngående balanse, bevegelser og utgående saldo."
        ),
        example=(
            "Vil du se alt som er ført på 6810 Datakostnad i år, åpner du hovedboken på "
            "/regnskap/ eller filtrerer på kontoen under /bilag/."
        ),
        related_path="/regnskap/",
    ),
    GlossaryTerm(
        id="saldobalanse",
        term="Saldobalanse",
        short_definition=(
            "En tabell som viser alle kontoer i regnskapet med inngående saldo, endring i "
            "perioden og utgående saldo. Brukes ofte til kontroll og ved bytte av "
            "regnskapsprogram."
        ),
        example=(
            "På /regnskap/ kan du eksportere saldobalansen til PDF eller Excel CSV, og på "
            "/inngaende-balanse/ kan du importere en saldobalanse fra forrige program."
        ),
        related_path="/regnskap/",
    ),
    GlossaryTerm(
        id="resultatregnskap",
        term="Resultatregnskap",
        short_definition=(
            "Oversikten over alle inntekter (kontoklasse 3 og 8) minus alle kostnader "
            "(kontoklasse 4 til 8) i en periode. Viser om bedriften går med overskudd eller "
            "underskudd."
        ),
        example=(
            "Har du 800 000 kr i inntekter og 550 000 kr i kostnader, viser resultatregnskapet "
            "et resultat før skatt på 250 000 kr."
        ),
        related_path="/regnskap/",
    ),
    GlossaryTerm(
        id="balanse",
        term="Balanse",
        short_definition=(
            "Et øyeblikksbilde på en bestemt dato av hva bedriften eier (eiendeler, klasse 1) "
            "og hvordan det er finansiert (egenkapital og gjeld, klasse 2). Summen av eiendeler "
            "er alltid lik egenkapital pluss gjeld."
        ),
        example=(
            "Per 31. desember viser balansen bankinnskudd, utestående kundefordringer, utstyr, "
            "leverandørgjeld, skyldig mva og opptjent egenkapital."
        ),
        related_path="/regnskap/",
    ),
    GlossaryTerm(
        id="egenkapital",
        term="Egenkapital",
        short_definition=(
            "Verdien som tilhører eierne etter at all gjeld er trukket fra eiendelene. Består "
            "typisk av innskutt kapital (aksjekapital 2000) og opptjent egenkapital (2050)."
        ),
        example=(
            "Starter du et AS med 30 000 kr i aksjekapital og får 100 000 kr i overskudd etter "
            "skatt uten utbytte, øker egenkapitalen til 130 000 kr."
        ),
        related_path="/arsavslutning/",
    ),
    GlossaryTerm(
        id="eiendeler",
        term="Eiendeler (aktiva)",
        short_definition=(
            "Alt av verdi bedriften eier eller har til gode (kontoklasse 1): penger i banken, "
            "kundefordringer, varelager, maskiner og bygninger."
        ),
        example=(
            "Konto 1920 Bankinnskudd, 1500 Kundefordringer og 1250 Inventar og utstyr er alle "
            "eiendeler."
        ),
        related_path="/regnskap/",
    ),
    GlossaryTerm(
        id="gjeld",
        term="Gjeld (passiva)",
        short_definition=(
            "Alt bedriften skylder andre (kontoklasse 2 fra 2100 til 2999): banklån, ubetalte "
            "leverandørfakturaer, skyldig mva, forskuddstrekk og feriepenger."
        ),
        example=(
            "Konto 2400 Leverandørgjeld og 2740 Oppgjørskonto merverdiavgift viser hva som "
            "forfaller til leverandører og Skatteetaten."
        ),
        related_path="/regnskap/",
    ),
    GlossaryTerm(
        id="omlops-og-anleggsmidler",
        term="Omløpsmidler og anleggsmidler",
        short_definition=(
            "Anleggsmidler er varige eiendeler til bruk i driften (maskiner, biler, bygg). "
            "Omløpsmidler er eiendeler som omsettes raskt, som bankinnskudd, kundefordringer "
            "og varelager."
        ),
        example=(
            "En varebil som skal brukes i fem år er et anleggsmiddel på 1230, mens pengene på "
            "driftskonto 1920 er et omløpsmiddel."
        ),
        related_path="/anlegg/",
    ),
    GlossaryTerm(
        id="mva",
        term="Merverdiavgift (MVA)",
        short_definition=(
            "En statlig forbruksavgift på de fleste varer og tjenester (25 % alminnelig sats, "
            "15 % næringsmidler, 12 % persontransport og overnatting). Bedrifter må registrere "
            "seg i Merverdiavgiftsregisteret når avgiftspliktig omsetning passerer 50 000 kr "
            "i løpet av 12 måneder."
        ),
        example=(
            "En konsulent fakturerer 10 000 kr + 25 % mva (2 500 kr) = 12 500 kr totalt. De "
            "2 500 kr er statens penger, ikke bedriftens inntekt."
        ),
        related_path="/mva/",
    ),
    GlossaryTerm(
        id="mva-grense",
        term="MVA-grense og mva-registrering (50 000 kr)",
        short_definition=(
            "Ordinær registreringsgrense i Merverdiavgiftsregisteret er 50 000 kr i "
            "avgiftspliktig omsetning (eks. mva) i løpet av en rullerende 12-månedersperiode "
            "(140 000 kr for veldedige og allmennyttige organisasjoner). Beløpsgrensen på "
            "250 000 kr (inkl. mva) gjelder kun forhåndsregistrering ved betydelige anskaffelser "
            "før 50 000 kr er nådd, ikke den ordinære mva-grensen."
        ),
        example=(
            "Når omsetningen passerer 50 000 kr innen 12 måneder, registrerer du virksomheten "
            "hos Skatteetaten, etterfakturerer mva på fakturaen som krysset grensen og setter "
            "«Mva-registrert fra» på /mva/."
        ),
        related_path="/mva/",
    ),
    GlossaryTerm(
        id="utgaende-mva",
        term="Utgående mva",
        short_definition=(
            "Merverdiavgiften du legger på når du selger varer og tjenester til kundene dine. "
            "Alle avgiftssatser (25 %, 15 %, 12 %, 11,11 %) bokføres samlet på konto 2700 med "
            "eksakt SAF-T mva-kode på hver linje (ikke egne underkontoer per sats) fram til "
            "mva-oppgjøret på 2740."
        ),
        example=(
            "Utsteder du en faktura på 12 500 kr inkl. 25 % mva, bokføres 10 000 kr som "
            "salgsinntekt (3000) og 2 500 kr som utgående mva (2700)."
        ),
        related_path="/mva/",
    ),
    GlossaryTerm(
        id="inngaende-mva",
        term="Inngående mva",
        short_definition=(
            "Merverdiavgiften du betaler når du kjøper varer og tjenester til avgiftspliktig "
            "drift. Alle satser bokføres samlet på konto 2710 med eksakt SAF-T mva-kode på "
            "hver linje (ikke egne underkontoer som 2713/2714) og trekkes fra utgående mva "
            "i mva-meldingen."
        ),
        example=(
            "Kjøper du kontorrekvisita for 1 250 kr inkl. mva, er 1 000 kr kostnad (6800) og "
            "250 kr inngående mva (2710) som du får fradrag for."
        ),
        related_path="/mva/",
    ),
    GlossaryTerm(
        id="omvendt-avgiftsplikt",
        term="Omvendt avgiftsplikt (snudd avregning)",
        short_definition=(
            "Ordning der det er kjøperen, ikke selgeren, som beregner og rapporterer mva. "
            "Brukes ved kjøp av tjenester fra utlandet (kode 86/87) og ved import av varer "
            "(kode 81/83)."
        ),
        example=(
            "En faktura fra Google Ads på 4 000 kr uten mva føres med kode 86: Myntos beregner "
            "1 000 kr i både utgående (2700) og inngående (2710) mva slik at det går i null."
        ),
        related_path="/mva/",
    ),
    GlossaryTerm(
        id="mva-melding",
        term="Mva-melding",
        short_definition=(
            "Oppgaven du sender til Skatteetaten hver termin (normalt annenhver måned) som "
            "viser utgående mva minus inngående mva. Differansen betales inn eller utbetales "
            "til gode."
        ),
        example=(
            "På /mva/ ser du tallene for hver termin, kontrollerer meldingen hos Skatteetaten "
            "og sender den inn med ID-porten."
        ),
        related_path="/mva/",
    ),
    GlossaryTerm(
        id="kontoplan-ns4102",
        term="Kontoplan og NS 4102",
        short_definition=(
            "Den norske standarden for firesifrede regnskapskontoer. Første siffer angir "
            "kontoklasse: 1 eiendeler, 2 egenkapital og gjeld, 3 inntekter, 4 varekostnad, "
            "5 lønn, 6-7 andre driftskostnader og 8 finans/skatt."
        ),
        example=(
            "På /kontoplan/ kan du se alle kontoene i bedriften din, legge til nye og velge "
            "hvilken post i næringsspesifikasjonen hver konto hører til."
        ),
        related_path="/kontoplan/",
    ),
    GlossaryTerm(
        id="reskontro",
        term="Reskontro (kunde- og leverandørspesifikasjon)",
        short_definition=(
            "Underregnskap som viser saldo og åpne poster per enkelt kunde (mot 1500) eller "
            "leverandør (mot 2400). Påkrevd etter bokføringsloven når du selger eller kjøper "
            "på kreditt."
        ),
        example=(
            "På /regnskap/ finner du aldersfordelt kunde- og leverandørspesifikasjon som viser "
            "hvilke fakturaer som har forfalt med 30, 60 eller 90 dager."
        ),
        related_path="/regnskap/",
    ),
    GlossaryTerm(
        id="kundefordringer",
        term="Kundefordringer",
        short_definition=(
            "Penger kunder skylder deg for utstedte fakturaer som ennå ikke er betalt. Føres "
            "på konto 1500 og går ned når kunden betaler."
        ),
        example=(
            "Når du utsteder en faktura på /faktura/, øker 1500 Kundefordringer til betalingen "
            "registreres eller matches i bankavstemmingen."
        ),
        related_path="/faktura/",
    ),
    GlossaryTerm(
        id="leverandorgjeld",
        term="Leverandørgjeld",
        short_definition=(
            "Penger bedriften skylder leverandører for mottatte fakturaer som ennå ikke er "
            "betalt. Føres på konto 2400 fram til forfall og betaling."
        ),
        example=(
            "En mottatt EHF-faktura på /innkommende/ eller en registrert regning på "
            "/leverandorfaktura/ legger seg på 2400 til du betaler den."
        ),
        related_path="/leverandorfaktura/",
    ),
    GlossaryTerm(
        id="kreditnota",
        term="Kreditnota",
        short_definition=(
            "En negativ faktura som helt eller delvis opphever en allerede utstedt faktura. "
            "Etter bokføringsforskriften kan en utstedt faktura aldri endres eller slettes; "
            "feil må alltid rettes med kreditnota."
        ),
        example=(
            "Skrev du feil beløp på faktura 1042, lager du en kreditnota fra fakturaen på "
            "/faktura/ og utsteder deretter en ny, riktig faktura."
        ),
        related_path="/faktura/",
    ),
    GlossaryTerm(
        id="ehf-og-peppol",
        term="EHF og Peppol",
        short_definition=(
            "Elektronisk handelsformat (EHF) er den norske standarden for maskinlesbare "
            "fakturaer sendt over Peppol-nettverket, rett fra ett regnskapsprogram til et "
            "annet uten PDF og manuell punching."
        ),
        example=(
            "Slår du på e-faktura på /organisasjon/, mottar du leverandørfakturaer rett i "
            "/innkommende/ og kan sende EHF med ett klikk fra /faktura/."
        ),
        related_path="/innkommende/",
    ),
    GlossaryTerm(
        id="periodisering",
        term="Periodisering",
        short_definition=(
            "Å fordele en inntekt eller kostnad over de månedene den faktisk gjelder, i stedet "
            "for at hele beløpet belaster måneden fakturaen ble betalt."
        ),
        example=(
            "Betaler du 24 000 kr i årsforsikring 1. oktober, fordeler /periodisering/ 2 000 kr "
            "per måned slik at 6 000 kr tilhører i år og 18 000 kr forskyves til neste år."
        ),
        related_path="/periodisering/",
    ),
    GlossaryTerm(
        id="aktivering",
        term="Aktivering",
        short_definition=(
            "Å føre et større innkjøp som en eiendel i balansen i stedet for å kostnadsføre "
            "hele beløpet i kjøpsåret. Påkrevd skattemessig for varige driftsmidler fra "
            "30 000 kr med levetid på minst tre år."
        ),
        example=(
            "En ny maskin til 60 000 kr aktiveres på konto 1250 og registreres i /anlegg/ for "
            "årlig avskrivning."
        ),
        related_path="/anlegg/",
    ),
    GlossaryTerm(
        id="avskrivning",
        term="Avskrivning og saldoavskrivning",
        short_definition=(
            "Den årlige verdireduksjonen på aktiverte driftsmidler, som føres som kostnad i "
            "resultatregnskapet. Skattemessig beregnes avskrivningen som en fast prosent av "
            "gjenstående saldo i hver saldogruppe (for eksempel 30 % i gruppe a, 20 % i d)."
        ),
        example=(
            "En datamaskin til 40 000 kr i saldogruppe a (30 %) avskrives med 12 000 kr år 1, "
            "slik at 28 000 kr står igjen på balansen til år 2."
        ),
        related_path="/anlegg/",
    ),
    GlossaryTerm(
        id="inngaende-balanse",
        term="Inngående balanse (IB)",
        short_definition=(
            "Startverdiene på balansekontoene (klasse 1 og 2) den første dagen i regnskapsåret. "
            "Skal alltid være identisk med utgående balanse (UB) fra forrige år."
        ),
        example=(
            "Bytter du fra et annet regnskapsprogram, legger du inn IB på /inngaende-balanse/ "
            "eller laster opp SAF-T-filene på /tidligere-program/."
        ),
        related_path="/inngaende-balanse/",
    ),
    GlossaryTerm(
        id="arsavslutning",
        term="Årsavslutning",
        short_definition=(
            "Prosessen der du avslutter et regnskapsår: beregner skatt (AS), disponerer "
            "årsresultatet mot egenkapitalen og låser året slik at tallene blir klare for "
            "skattemelding og årsregnskap."
        ),
        example=(
            "På /arsavslutning/ ser du foreløpig resultat, legger inn skatt og avslutter året "
            "med ett lukkebilag."
        ),
        related_path="/arsavslutning/",
    ),
    GlossaryTerm(
        id="skattemelding-naeringsspesifikasjon",
        term="Skattemelding og næringsspesifikasjon",
        short_definition=(
            "Årlig innrapportering til Skatteetaten innen 31. mai. Næringsspesifikasjonen "
            "oversetter kontoplanen din til Skatteetatens standardposter for resultat, balanse "
            "og skatteberegning."
        ),
        example=(
            "Når året er lukket på /arsavslutning/, bygger /skattemelding/ hele meldingen for "
            "både AS og ENK og sender den direkte via Altinn."
        ),
        related_path="/skattemelding/",
    ),
    GlossaryTerm(
        id="arsregnskap",
        term="Årsregnskap (RR-0002)",
        short_definition=(
            "Offentlig regnskap som alle aksjeselskaper (AS) må sende inn til "
            "Regnskapsregisteret i Brønnøysund innen 31. juli. Inneholder resultatregnskap, "
            "balanse og obligatoriske noter."
        ),
        example=(
            "På /aarsregnskap/ genererer Myntos noter for små foretak, styre- og "
            "generalforsamlingsprotokoll og sender RR-0002 via Altinn 3."
        ),
        related_path="/aarsregnskap/",
    ),
    GlossaryTerm(
        id="aksjonaerregisteroppgaven",
        term="Aksjonærregisteroppgaven (RF-1086)",
        short_definition=(
            "Årlig oppgave alle norske AS må levere til Skatteetaten innen 31. januar. Viser "
            "hvem som eier aksjene, eventuelle kjøp/salg og utbetalt utbytte i løpet av året."
        ),
        example=(
            "Oppdater aksjeeierboken på /aksjonaer/ og send inn RF-1086 direkte fra Myntos "
            "via Altinn 3 systembruker."
        ),
        related_path="/aksjonaer/",
    ),
    GlossaryTerm(
        id="saft",
        term="SAF-T Financial",
        short_definition=(
            "Standard Audit File for Tax: lovpålagt XML-format for eksport av regnskapsdata "
            "i Norge. Brukes både ved kontroll fra Skatteetaten og når du flytter regnskapet "
            "mellom programmer."
        ),
        example=(
            "På /saft/ kan du kontrollere og eksportere gyldig SAF-T v1.30 eller v1.40 når "
            "som helst."
        ),
        related_path="/saft/",
    ),
    GlossaryTerm(
        id="bankavstemming",
        term="Bankavstemming",
        short_definition=(
            "Kontrollen som sikrer at hver eneste transaksjon på bankutskriften stemmer overens "
            "med det som er bokført på bankkonto 1920 i regnskapet, krone for krone."
        ),
        example=(
            "Last opp en camt.053-fil fra nettbanken på /bank/ for å koble banklinjer til "
            "bilag, fakturaer og regler."
        ),
        related_path="/bank/",
    ),
    GlossaryTerm(
        id="a-melding",
        term="A-melding",
        short_definition=(
            "Månedlig rapport til Skatteetaten, NAV og SSB med opplysninger om lønn, "
            "arbeidsforhold, forskuddstrekk og arbeidsgiveravgift. Fristen er den 5. i "
            "måneden etter lønnsutbetalingen."
        ),
        example=(
            "Etter lønnskjøring på /lonn/ sender du a-melding (A02) direkte på /amelding/ og "
            "får tilbakebetaling/KID i A03."
        ),
        related_path="/amelding/",
    ),
    GlossaryTerm(
        id="arbeidsgiveravgift",
        term="Arbeidsgiveravgift (AGA)",
        short_definition=(
            "Avgift arbeidsgiver betaler til folketrygden på lønn, feriepenger og pensjon. "
            "Satsen avhenger av hvilken sone kommunen bedriften ligger i (fra 0 % i sone 5 "
            "til 14,1 % i sone 1)."
        ),
        example=(
            "Med 50 000 kr i bruttolønn i sone 1 (14,1 %) beregner Myntos 7 050 kr i "
            "arbeidsgiveravgift på 5400 / 2770."
        ),
        related_path="/lonn/",
    ),
    GlossaryTerm(
        id="forskuddstrekk",
        term="Forskuddstrekk",
        short_definition=(
            "Skatten arbeidsgiver trekker fra den ansattes bruttolønn etter skattekortet og "
            "betaler videre til Skatteetaten. Fra 1. januar 2026 er skattetrekkskonto (1950) "
            "avskaffet: trekket betales direkte til Skatteetaten senest første virkedag etter "
            "lønnsutbetaling."
        ),
        example=(
            "Trukket skatt bokføres som kortsiktig gjeld på 2600 Forskuddstrekk fram til den "
            "betales til Skatteetatens konto 7694 05 24802."
        ),
        related_path="/lonn/",
    ),
    GlossaryTerm(
        id="feriepenger",
        term="Feriepenger",
        short_definition=(
            "Lovpålagt oppsparing til ferie på minst 10,2 % (eller 12 % ved fem ukers ferie) "
            "av feriepengegrunnlaget fra året før. Kostnadsføres og avsettes løpende på 5020 "
            "/ 2940 ved hver lønnskjøring."
        ),
        example=(
            "En ansatt som tjener 500 000 kr i år opptjener 51 000 kr (10,2 %) eller 60 000 kr "
            "(12 %) i feriepenger til neste år."
        ),
        related_path="/lonn/",
    ),
    GlossaryTerm(
        id="otp",
        term="Obligatorisk tjenestepensjon (OTP)",
        short_definition=(
            "Lovpålagt pensjonssparing arbeidsgiver betaler for ansatte (minst 2 % av lønn "
            "fra første krone for foretak som omfattes av OTP-loven). Bokføres på 5940."
        ),
        example=(
            "Har bedriften ansatte som utløser OTP-plikt, settes prosentsatsen på /lonn/ slik "
            "at pensjon og AGA på pensjon føres automatisk."
        ),
        related_path="/lonn/",
    ),
    GlossaryTerm(
        id="representasjon",
        term="Representasjon",
        short_definition=(
            "Tiltak som retter seg utad mot personer som ikke er knyttet til bedriften "
            "(kunder, leverandører, forretningsforbindelser), typisk mat og drikke på "
            "restaurant. Som hovedregel uten skattefradrag (unntatt beskjeden bevertning uten "
            f"brennevin, inntil {_MEAL_PER_PERSON}) og alltid uten mva-fradrag."
        ),
        example=(
            "En kundemiddag på 2 400 kr med vin føres på 7360 med mva-kode 0 og deltakerliste "
            "med navn, bedrift og formål på bilaget."
        ),
        related_path="/kontantstrom/",
    ),
    GlossaryTerm(
        id="periodelas",
        term="Periodelås",
        short_definition=(
            "En lås du setter på en avsluttet måned (for eksempel etter bankavstemming eller "
            "mva-termin) slik at ingen ved et uhell kan bokføre eller endre bilag bakover i "
            "tid."
        ),
        example=(
            "På /perioder/ kan administrator, regnskapsfører eller eier låse avstemte måneder og "
            "inspisere den kronologiske hendelsesloggen."
        ),
        related_path="/perioder/",
    ),
    GlossaryTerm(
        id="likviditet",
        term="Likviditet og kontantstrøm",
        short_definition=(
            "Bedriftens evne til å betale regninger etter hvert som de forfaller. Godt "
            "overskudd i resultatregnskapet betyr ikke automatisk penger på konto hvis kundene "
            "betaler sent eller du har mye bundet i varelager."
        ),
        example=(
            "På oversikten (/) og /analyse/ ser du både kontantstrøm (inn og ut av banken) og "
            "driftsresultat side ved side."
        ),
        related_path="/analyse/",
    ),
)

GLOSSARY_BY_ID: dict[str, GlossaryTerm] = {term.id: term for term in GLOSSARY_TERMS}


ROUTE_HELP_SPECS: tuple[RouteHelpSpec, ...] = (
    RouteHelpSpec(
        route="/",
        page_title="Oversikt",
        summary=(
            "Startpunktet for regnskapet: nøkkeltall for året, bankbeholdning, neste frister "
            "hos Skatteetaten og Brønnøysund, og snarveier til alle sider som ikke står i "
            "toppmenyen."
        ),
        scenario_ids=("salgsinntekt-faktura", "mva-oppgjor", "programvare-utland"),
        glossary_ids=("likviditet", "resultatregnskap", "balanse"),
        help_articles=(
            HelpArticleRef("overview/read-the-overview", "Les oversikten"),
            HelpArticleRef(
                "overview/find-the-pages-not-in-the-menu", "Finn sidene som ikke er i toppmenyen"
            ),
            HelpArticleRef("overview/see-your-deadlines", "Se fristene dine"),
            HelpArticleRef("overview/switch-company", "Bytt selskap"),
            HelpArticleRef(
                "overview/use-kontohjelp-and-context-help", "Bruk Kontohjelp og sidehjelp"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/kontantstrom/",
        page_title="Bokfør (kontantstrøm)",
        summary=(
            "Her fører du inn- og utbetalinger med bilag («Inn og ut»). Last opp kvittering "
            "eller PDF for å få forslag til konto og mva, del opp en betaling på flere linjer, "
            "eller last ned importmal (.xlsx) for å masseimportere betalinger fra Excel."
        ),
        scenario_ids=(
            "programvare-utland",
            "sammensatt-bilag",
            "reversere-rette-bilag",
            "representasjon-kundemiddag",
            "pc-mobil-under-30000",
            "telefon-mobil",
            "bankgebyr-kortgebyr",
            "mva-oppgjor",
        ),
        glossary_ids=("bilag", "mva", "omvendt-avgiftsplikt", "dobbel-bokforing"),
        help_articles=(
            HelpArticleRef(
                "payments/record-a-payment-from-a-receipt", "Før en betaling fra kvittering"
            ),
            HelpArticleRef(
                "payments/import-payments-from-excel", "Importer betalinger fra Excel (importmal)"
            ),
            HelpArticleRef("payments/choose-what-a-payment-was-for", "Velg hva betalingen gjaldt"),
            HelpArticleRef(
                "payments/split-a-payment-into-lines", "Del opp en betaling på flere linjer"
            ),
            HelpArticleRef("payments/correct-a-payment", "Rett opp eller reverser en betaling"),
            HelpArticleRef(
                "payments/record-a-payment-in-a-foreign-currency",
                "Før en betaling i utenlandsk valuta",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/faktura/",
        page_title="Faktura",
        summary=(
            "Lag, kontroller og utsted salgsfakturaer og kreditnotaer etter "
            "bokføringsforskriften § 5-1, send som EHF over Peppol, registrer innbetalinger, "
            "send purring og bokfør tap på fordring."
        ),
        scenario_ids=(
            "salgsinntekt-faktura",
            "eksport-utland",
            "purregebyr-forsinkelsesrente",
            "tap-pa-fordring",
            "valutagevinst-valutatap",
            "kundeforskudd-overbetaling",
        ),
        glossary_ids=("kundefordringer", "kreditnota", "ehf-og-peppol", "utgaende-mva"),
        help_articles=(
            HelpArticleRef("invoices/issue-an-invoice", "Utsted en faktura"),
            HelpArticleRef(
                "invoices/handle-cross-border-suppliers-and-customers",
                "Handel med utlandet: utenlandske leverandører og kunder",
            ),
            HelpArticleRef("invoices/invoice-in-foreign-currency", "Fakturer i utenlandsk valuta"),
            HelpArticleRef("invoices/issue-an-invoice-in-english", "Lag faktura på engelsk"),
            HelpArticleRef("invoices/use-a-kid-on-an-invoice", "Bruk KID på faktura"),
            HelpArticleRef(
                "bank/set-up-ocr-and-kid-with-your-bank",
                "Sett opp OCR-avtale (KID) i banken",
            ),
            HelpArticleRef("invoices/send-an-invoice-to-the-customer", "Send faktura (EHF og PDF)"),
            HelpArticleRef(
                "invoices/attach-files-to-an-invoice", "Legg ved vedlegg på faktura (EHF)"
            ),
            HelpArticleRef(
                "invoices/register-a-payment-on-an-invoice", "Registrer innbetaling på faktura"
            ),
            HelpArticleRef("invoices/credit-an-invoice", "Lag kreditnota"),
            HelpArticleRef("invoices/send-a-payment-reminder", "Send purring eller inkassovarsel"),
            HelpArticleRef("invoices/write-off-an-unpaid-invoice", "Før tap på fordring (7830)"),
        ),
    ),
    RouteHelpSpec(
        route="/tilbud/",
        page_title="Tilbud og ordre",
        summary=(
            "Lag pristilbud og ordrebekreftelser med produktvelger, rabatt og firmalogo, følg "
            "status og gjør godkjente tilbud om til fakturautkast med ett klikk."
        ),
        scenario_ids=("salgsinntekt-faktura", "kundeforskudd-overbetaling"),
        glossary_ids=("kundefordringer", "utgaende-mva"),
        help_articles=(
            HelpArticleRef(
                "invoices/create-and-send-a-quote", "Lag og send tilbud eller ordrebekreftelse"
            ),
            HelpArticleRef(
                "invoices/convert-a-quote-to-an-invoice", "Gjør et tilbud om til faktura"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/produkter/",
        page_title="Produktregister",
        summary=(
            "Samle faste varer og tjenester med nettopris, enhet, mva-kode og salgskonto slik "
            "at de fylles inn automatisk på tilbud og fakturaer."
        ),
        scenario_ids=("salgsinntekt-faktura", "varekjop-innenlands"),
        glossary_ids=("utgaende-mva", "kontoplan-ns4102"),
        help_articles=(
            HelpArticleRef("invoices/manage-products", "Administrer produkter og tjenester"),
        ),
    ),
    RouteHelpSpec(
        route="/timer/",
        page_title="Timer og prosjekter",
        summary=(
            "Registrer timer per prosjekt og aktivitet, følg timebudsjett, legg inn utlegg "
            "med påslag og samle ufakturerte timer til et fakturautkast."
        ),
        scenario_ids=("salgsinntekt-faktura", "utlegg-ansatt-eier"),
        glossary_ids=("kundefordringer", "utgaende-mva"),
        help_articles=(
            HelpArticleRef(
                "invoices/track-time-and-bill-projects", "Før timer, prosjekter og fakturer"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/leverandorfaktura/",
        page_title="Leverandørfakturaer",
        summary=(
            "Hold oversikt over ubetalte leverandørfakturaer og leverandørkreditnotaer på "
            "konto 2400, forfallsdatoer og del- eller fullbetalinger."
        ),
        scenario_ids=(
            "varekjop-innenlands",
            "konsulent-utland",
            "vareimport-utland",
            "husleie-med-mva",
            "programvare-utland",
            "regnskapsforer-revisor",
        ),
        glossary_ids=("leverandorgjeld", "omvendt-avgiftsplikt", "reskontro", "inngaende-mva"),
        help_articles=(
            HelpArticleRef(
                "invoices/register-a-supplier-invoice", "Registrer en leverandørfaktura"
            ),
            HelpArticleRef(
                "invoices/handle-cross-border-suppliers-and-customers",
                "Handel med utlandet: utenlandske leverandører og kunder",
            ),
            HelpArticleRef(
                "invoices/book-foreign-currency-supplier-invoice",
                "Bokfør leverandørfaktura i utenlandsk valuta",
            ),
            HelpArticleRef("invoices/pay-a-supplier-invoice", "Betal en leverandørfaktura"),
            HelpArticleRef("invoices/reverse-a-supplier-invoice", "Reverser en leverandørfaktura"),
        ),
    ),
    RouteHelpSpec(
        route="/innkommende/",
        page_title="Innboks (EHF og e-post)",
        summary=(
            "Innboksen for leverandørfakturaer og kvitteringer som kommer inn som EHF over Peppol, "
            "direkte filopplasting («Last opp bilag»), eller på selskapets @myntos.no-adresse "
            "(PDF/bilde og e-postkvitteringer uten vedlegg som konverteres automatisk til PDF). "
            "Ubekreftede e-poster uten vedlegg legges i Søppelpost (maks 300 aktive, slettes "
            "automatisk etter 30 dager), doble videresendinger merkes som «Mulig duplikat» uten å "
            "slettes, og timegrensen på 500 e-poster/time kan slås av midlertidig ved masseimport."
        ),
        scenario_ids=(
            "varekjop-innenlands",
            "programvare-norsk",
            "husleie-med-mva",
            "strom-oppvarming",
        ),
        glossary_ids=("ehf-og-peppol", "leverandorgjeld", "bilag"),
        help_articles=(
            HelpArticleRef(
                "invoices/receive-and-book-an-e-invoice", "Motta og bokfør e-faktura (EHF)"
            ),
            HelpArticleRef("invoices/receive-invoices-by-email", "Motta fakturaer på e-post"),
            HelpArticleRef(
                "invoices/configure-email-inbox-sender-security",
                "Sikkerhet, søppelpost og godkjente avsendere",
            ),
            HelpArticleRef("ai/choose-a-ki-level", "Velg KI-nivå for bilagstolkning"),
        ),
    ),
    RouteHelpSpec(
        route="/bank/",
        page_title="Bankavstemming",
        summary=(
            "Last opp kontoutskrift (camt.053 eller CSV) eller hent direkte fra en tilkoblet bank, "
            "koble banklinjer mot bilag og fakturaer, sett opp bankregler for faste kostnader og "
            "splitt sammensatte innbetalinger."
        ),
        scenario_ids=(
            "bankgebyr-kortgebyr",
            "sammensatt-bilag",
            "renteinntekt-bank",
            "lan-avdrag-renter",
            "mva-oppgjor",
        ),
        glossary_ids=("bankavstemming", "bilag", "likviditet"),
        help_articles=(
            HelpArticleRef("bank/understand-the-bank-reconciliation", "Forstå bankavstemmingen"),
            HelpArticleRef(
                "bank/import-a-bank-statement", "Importer kontoutskrift (camt.053 eller CSV)"
            ),
            HelpArticleRef("bank/match-a-bank-line-to-a-voucher", "Koble banklinje til bilag"),
            HelpArticleRef("bank/set-up-bank-rules", "Sett opp bankregler"),
            HelpArticleRef("bank/split-a-bank-line-into-composite-entry", "Del opp en banklinje"),
        ),
    ),
    RouteHelpSpec(
        route="/reise/",
        page_title="Reise, utlegg og kjørebok",
        summary=(
            "Registrer reiseregninger med 2026-satser for diett og kilometergodtgjørelse, "
            "ansattes utlegg mot 2910 og ENK-kjørebok (inntil 6 000 km mot 7080/2060)."
        ),
        scenario_ids=(
            "reise-fly-tog-taxi",
            "hotell-overnatting",
            "diett-reisegodtgjorelse",
            "km-godtgjorelse-ansatt",
            "privat-bil-enk",
            "parkering-bompenger-ferge",
            "utlegg-ansatt-eier",
        ),
        glossary_ids=("bilag", "inngaende-mva"),
        help_articles=(
            HelpArticleRef("travel/record-travel-and-expenses", "Registrer reiseregning og utlegg"),
            HelpArticleRef("travel/keep-a-kjorebok-for-enk", "Før kjørebok for ENK"),
        ),
    ),
    RouteHelpSpec(
        route="/lonn/",
        page_title="Lønn",
        summary=(
            "Sett opp ansatte, arbeidsforhold, skattekort, AGA-sone og OTP, kjør fastlønn "
            "med automatisk LONN-bilag og last ned lønnsslipper. Forskuddstrekk betales "
            "direkte til Skatteetaten (uten 1950 skattetrekkskonto fra 2026)."
        ),
        scenario_ids=(
            "lonn-feriepenger-aga-otp",
            "sykepenger-arbeidsgiverperiode",
            "gaver-til-ansatte",
            "overtidsmat",
            "yrkesskadeforsikring",
        ),
        glossary_ids=("arbeidsgiveravgift", "forskuddstrekk", "feriepenger", "otp"),
        help_articles=(
            HelpArticleRef(
                "payroll/set-up-payroll-and-employees", "Sett opp lønn, ansatte og skattekort"
            ),
            HelpArticleRef(
                "payroll/run-monthly-payroll", "Kjør månedlig lønn og last ned lønnsslipp"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/amelding/",
        page_title="A-melding",
        summary=(
            "Forhåndsvis og send månedlig a-melding (A02) direkte til Skatteetaten, se "
            "tilbakemelding og betalings-KID (A03), avstem A07 mot hovedboken og lag årlig "
            "sammenstillingsoppgave."
        ),
        scenario_ids=(
            "lonn-feriepenger-aga-otp",
            "diett-reisegodtgjorelse",
            "km-godtgjorelse-ansatt",
        ),
        glossary_ids=("a-melding", "forskuddstrekk", "arbeidsgiveravgift"),
        help_articles=(
            HelpArticleRef(
                "payroll/submit-a-melding-and-reconcile", "Send a-melding, sjekk A03 og avstem A07"
            ),
            HelpArticleRef(
                "payroll/download-annual-summary", "Last ned årlig sammenstillingsoppgave"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/mva/",
        page_title="Mva-melding",
        summary=(
            "Kontroller mva-grunnlaget per termin, sjekk avvik mot omsetning og kontoer, "
            "valider mot Skatteetaten og send inn mva-meldingen med ID-porten."
        ),
        scenario_ids=(
            "mva-oppgjor",
            "programvare-utland",
            "markedsforing-utland",
            "vareimport-utland",
            "salgsinntekt-faktura",
        ),
        glossary_ids=(
            "mva",
            "mva-grense",
            "mva-melding",
            "utgaende-mva",
            "inngaende-mva",
            "omvendt-avgiftsplikt",
        ),
        help_articles=(
            HelpArticleRef("vat/see-what-is-owed-for-a-termin", "Se hva som skyldes for en termin"),
            HelpArticleRef(
                "vat/check-vat-reconciliation-and-deviations", "Sjekk mva-avstemming og avvik"
            ),
            HelpArticleRef("vat/send-the-vat-return", "Send mva-meldingen"),
            HelpArticleRef(
                "vat/record-the-vat-payment-or-refund", "Før betaling eller utbetaling av mva"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/mva-justeringer/",
        page_title="Mva-justeringer",
        summary=(
            "Registrer mva-spesifikasjoner som tilbakeføring ved tap på krav, uttak til privat "
            "bruk og justering av fradrag på kapitalvarer."
        ),
        scenario_ids=("tap-pa-fordring", "salg-av-driftsmiddel", "mva-oppgjor"),
        glossary_ids=("mva", "mva-melding", "inngaende-mva"),
        help_articles=(
            HelpArticleRef(
                "vat/claim-back-vat-on-a-customer-who-never-paid",
                "Krev tilbake mva ved tap på krav",
            ),
            HelpArticleRef("vat/record-private-use-uttak", "Før mva ved privat uttak"),
            HelpArticleRef(
                "vat/adjust-the-deduction-on-a-capital-good", "Juster mva på kapitalvare"
            ),
            HelpArticleRef(
                "vat/repay-the-deduction-on-a-car-or-property",
                "Tilbakefør mva på bil eller eiendom",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/regnskap/",
        page_title="Regnskap og rapporter",
        summary=(
            "Resultatregnskap, balanse, saldobalanse, hovedbok, aldersfordelt kunde- og "
            "leverandørspesifikasjon og mva-spesifikasjon, klare til eksport som PDF og Excel CSV."
        ),
        scenario_ids=("periodisering-forskudd", "driftsmiddel-over-30000", "salgsinntekt-faktura"),
        glossary_ids=("resultatregnskap", "balanse", "saldobalanse", "hovedbok", "reskontro"),
        help_articles=(
            HelpArticleRef("reports/see-the-accounts-for-every-year", "Se regnskapet år for år"),
            HelpArticleRef(
                "reports/export-trial-balance-and-general-ledger",
                "Eksporter saldobalanse og hovedbok",
            ),
            HelpArticleRef(
                "reports/check-customer-and-supplier-open-items",
                "Sjekk kunde- og leverandørreskontro",
            ),
            HelpArticleRef("reports/export-vat-specification", "Eksporter mva-spesifikasjon"),
        ),
    ),
    RouteHelpSpec(
        route="/budsjett/",
        page_title="Budsjett",
        summary=(
            "Lag års- og månedsbudsjetter per konto eller NS 4102-gruppe, hent utgangspunkt "
            "fra fjoråret og følg løpende avvik mot faktiske regnskapstall."
        ),
        scenario_ids=("salgsinntekt-faktura", "husleie-med-mva", "lonn-feriepenger-aga-otp"),
        glossary_ids=("resultatregnskap", "likviditet", "kontoplan-ns4102"),
        help_articles=(
            HelpArticleRef("reports/create-and-compare-a-budget", "Lag og sammenlign budsjett"),
        ),
    ),
    RouteHelpSpec(
        route="/analyse/",
        page_title="Analyse og KI-revisor",
        summary=(
            "Spør regnskapet hva dere har kjøpt og solgt, se inntekter og kostnader mot "
            "året før, og start dyp analyse eller KI-revisor."
        ),
        scenario_ids=(
            "representasjon-kundemiddag",
            "programvare-utland",
            "driftsmiddel-over-30000",
        ),
        glossary_ids=("resultatregnskap", "likviditet"),
        help_articles=(
            HelpArticleRef(
                "analysis/see-income-and-costs", "Se inntekter og kostnader, og spør regnskapet"
            ),
            HelpArticleRef("analysis/run-a-deep-ki-analysis", "Kjør dyp analyse"),
            HelpArticleRef("analysis/run-the-ki-revisor", "Kjør KI-revisor"),
            HelpArticleRef("analysis/dismiss-a-finding", "Si at et funn er riktig"),
        ),
    ),
    RouteHelpSpec(
        route="/periodisering/",
        page_title="Periodisering",
        summary=(
            "Fordel forskuddsbetalte kostnader (1700) og uopptjente inntekter (2970) over "
            "måneder slik at resultatet viser riktige tall i hver periode."
        ),
        scenario_ids=(
            "periodisering-forskudd",
            "forsikring-bedrift",
            "programvare-norsk",
            "husleie-med-mva",
        ),
        glossary_ids=("periodisering", "resultatregnskap", "balanse"),
        help_articles=(
            HelpArticleRef(
                "opening-balance-and-year-end/spread-a-cost-or-income-over-months",
                "Fordel kostnad eller inntekt over måneder",
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/post-cancel-or-reverse-an-accrual",
                "Bokfør, avbryt eller reverser en periodisering",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/perioder/",
        page_title="Periodelås og hendelseslogg",
        summary=(
            "Lås avsluttede måneder mot utilsiktede endringer og se den kronologiske "
            "hendelsesloggen for hvem som gjorde hva i regnskapet."
        ),
        scenario_ids=("mva-oppgjor", "periodisering-forskudd"),
        glossary_ids=("periodelas", "bilag"),
        help_articles=(
            HelpArticleRef(
                "opening-balance-and-year-end/lock-and-unlock-a-month",
                "Lås og åpne en måned (periodelås)",
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/view-the-event-log", "Se og eksporter hendelsesloggen"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/anlegg/",
        page_title="Anlegg og avskrivning",
        summary=(
            "Hold oversikt over varige driftsmidler fra 30 000 kr, beregn skattemessig "
            "saldoavskrivning per saldogruppe og før salg eller utrangering."
        ),
        scenario_ids=("driftsmiddel-over-30000", "pc-mobil-under-30000", "salg-av-driftsmiddel"),
        glossary_ids=("aktivering", "avskrivning", "omlops-og-anleggsmidler"),
        help_articles=(
            HelpArticleRef(
                "opening-balance-and-year-end/register-a-fixed-asset", "Registrer et driftsmiddel"
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/post-the-years-depreciation", "Før årets avskrivning"
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/record-the-sale-of-a-fixed-asset",
                "Registrer salg eller utrangering",
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/enter-the-opening-saldi",
                "Legg inn inngående saldi fra forrige program",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/arsavslutning/",
        page_title="Årsavslutning",
        summary=(
            "Avslutt regnskapsåret når alle bilag, avskrivninger og periodiseringer er på "
            "plass. For AS føres skattekostnad og resultatdisponering mot egenkapitalen."
        ),
        scenario_ids=(
            "forskuddsskatt-as",
            "utbytte-as",
            "privatuttak-enk",
            "periodisering-forskudd",
        ),
        glossary_ids=("arsavslutning", "egenkapital", "resultatregnskap", "balanse"),
        help_articles=(
            HelpArticleRef(
                "opening-balance-and-year-end/close-a-financial-year", "Avslutt et regnskapsår"
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/enter-the-tax-when-closing-a-year",
                "Legg inn skatt ved årsavslutning",
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/what-closing-a-year-locks",
                "Hva årsavslutningen låser",
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/reopen-a-financial-year", "Gjenåpne et regnskapsår"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/skattemelding/",
        page_title="Skattemelding",
        summary=(
            "Lag næringsspesifikasjon og skattemelding for AS eller ENK fra et avsluttet "
            "regnskapsår, kontroller mot Skatteetaten og lever direkte via Altinn."
        ),
        scenario_ids=(
            "forskuddsskatt-as",
            "forskuddsskatt-enk",
            "hjemmekontor-enk",
            "representasjon-kundemiddag",
        ),
        glossary_ids=("skattemelding-naeringsspesifikasjon", "arsavslutning", "kontoplan-ns4102"),
        help_articles=(
            HelpArticleRef("tax-return/see-the-tax-return", "Se hva skattemeldingen vil inneholde"),
            HelpArticleRef(
                "tax-return/check-the-tax-return-with-skatteetaten",
                "Kontroller skattemeldingen hos Skatteetaten",
            ),
            HelpArticleRef("tax-return/send-the-tax-return", "Send skattemeldingen"),
            HelpArticleRef(
                "tax-return/what-the-tax-return-leaves-out", "Hva skattemeldingen ikke tar med"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/aksjonaer/",
        page_title="Aksjonærregister (RF-1086)",
        summary=(
            "Før selskapets aksjeeierbok med aksjeklasser, eierskifter, kapitalendringer og "
            "utbytte, hent forhåndsutfylte tall og lever RF-1086 til Skatteetaten innen 31. januar."
        ),
        scenario_ids=("utbytte-as", "aksjekapital-innskudd"),
        glossary_ids=("aksjonaerregisteroppgaven", "egenkapital"),
        help_articles=(
            HelpArticleRef("shareholders/keep-the-shareholder-register", "Før aksjeeierboken"),
            HelpArticleRef(
                "shareholders/file-the-shareholder-register-statement",
                "Lever aksjonærregisteroppgaven (RF-1086)",
            ),
            HelpArticleRef(
                "shareholders/set-up-altinn-system-user", "Sett opp Altinn-systembruker"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/aarsregnskap/",
        page_title="Årsregnskap (RR-0002)",
        summary=(
            "Utarbeid lovpålagt årsregnskap for små aksjeselskaper med sammenligningstall, "
            "noter og protokoller, og send inn til Regnskapsregisteret via Altinn 3."
        ),
        scenario_ids=("utbytte-as", "forskuddsskatt-as", "aksjekapital-innskudd"),
        glossary_ids=("arsregnskap", "resultatregnskap", "balanse", "egenkapital"),
        help_articles=(
            HelpArticleRef(
                "annual-accounts/prepare-and-file-annual-accounts",
                "Utarbeid og send årsregnskap (RR-0002)",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/kontoplan/",
        page_title="Kontoplan",
        summary=(
            "Se bedriftens kontoer etter NS 4102, legg til nye kontoer (for eksempel 1921 "
            "Sparekonto), merk ekstra bankkontoer med «Merk som bankkonto», deaktiver ubrukte "
            "kontoer og velg riktig post i næringsspesifikasjonen for hvert år."
        ),
        scenario_ids=(
            "inngaende-balanse-oppstart",
            "representasjon-kundemiddag",
            "utbytte-as",
            "driftsmiddel-over-30000",
            "landbruk-melk-slakt-tilskudd",
        ),
        glossary_ids=("kontoplan-ns4102", "skattemelding-naeringsspesifikasjon", "saft"),
        help_articles=(
            HelpArticleRef(
                "chart-of-accounts/understand-the-chart-of-accounts", "Forstå kontoplanen"
            ),
            HelpArticleRef("chart-of-accounts/add-an-account", "Legg til en ny konto"),
            HelpArticleRef(
                "chart-of-accounts/mark-an-account-as-a-bank-account",
                "Merk en konto som bankkonto",
            ),
            HelpArticleRef(
                "chart-of-accounts/change-an-accounts-post", "Endre post i næringsspesifikasjonen"
            ),
            HelpArticleRef(
                "chart-of-accounts/deactivate-an-account", "Deaktiver eller aktiver en konto"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/avdelinger/",
        page_title="Avdelinger og prosjekter",
        summary=(
            "Opprett avdelinger, prosjekter eller NIBIO-driftsgrener for å merke bilagslinjer "
            "og følge resultatet for hver enkelt del av virksomheten."
        ),
        scenario_ids=("landbruk-melk-slakt-tilskudd", "salgsinntekt-faktura"),
        glossary_ids=("resultatregnskap", "kontoplan-ns4102"),
        help_articles=(
            HelpArticleRef(
                "departments/set-up-departments-and-projects", "Sett opp avdelinger og prosjekter"
            ),
            HelpArticleRef(
                "departments/see-the-result-per-department", "Se resultatet per avdeling"
            ),
            HelpArticleRef(
                "departments/switch-off-or-delete-an-avdeling", "Slå av eller slett en avdeling"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/parter/",
        page_title="Kunder og leverandører",
        summary=(
            "Administrer kunde- og leverandørregisteret med organisasjonsnummer, adresser og "
            "reskontrokobling for fakturaer, EHF og SAF-T."
        ),
        scenario_ids=("salgsinntekt-faktura", "varekjop-innenlands"),
        glossary_ids=("reskontro", "kundefordringer", "leverandorgjeld"),
        help_articles=(
            HelpArticleRef(
                "customers-and-suppliers/see-your-customers-and-suppliers",
                "Se kunder og leverandører",
            ),
            HelpArticleRef("customers-and-suppliers/add-a-customer", "Legg til en kunde"),
            HelpArticleRef("customers-and-suppliers/add-a-supplier", "Legg til en leverandør"),
            HelpArticleRef(
                "customers-and-suppliers/correct-an-orgnr-or-address",
                "Rett opp orgnr eller adresse",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/frister/",
        page_title="Frister",
        summary=(
            "Alle lovpålagte frister for mva, a-melding, forskuddsskatt, RF-1086, "
            "skattemelding og årsregnskap for ditt selskap, med kalenderabonnement (.ics)."
        ),
        scenario_ids=(
            "mva-oppgjor",
            "tvangsmulkt-og-forsinkelsesgebyr",
            "forskuddsskatt-as",
            "lonn-feriepenger-aga-otp",
        ),
        glossary_ids=(
            "mva-melding",
            "a-melding",
            "skattemelding-naeringsspesifikasjon",
            "arsregnskap",
        ),
        help_articles=(
            HelpArticleRef("overview/see-your-deadlines", "Se fristene dine"),
            HelpArticleRef(
                "overview/subscribe-to-deadlines-calendar", "Abonner på frister i kalenderen (.ics)"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/meldinger/",
        page_title="Meldinger og krav",
        summary=(
            "Les korrespondanse, kvitteringer og skatteoppgjør fra Altinn Dialogporten og "
            "se åpne krav, innbetalinger og tilgodebeløp hos Skatteetaten."
        ),
        scenario_ids=("mva-oppgjor", "forskuddsskatt-as", "forskuddsskatt-enk"),
        glossary_ids=("mva-melding", "skattemelding-naeringsspesifikasjon"),
        help_articles=(
            HelpArticleRef(
                "overview/read-altinn-messages", "Les meldinger og kvitteringer fra Altinn"
            ),
            HelpArticleRef(
                "overview/check-skatteetaten-claims-and-payments",
                "Sjekk krav og innbetalinger hos Skatteetaten",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/saft/",
        page_title="SAF-T og dataeksport",
        summary=(
            "Kontroller og eksporter lovpålagt SAF-T Financial (v1.30 / v1.40), last ned "
            "komplett ZIP-eksport med alle bilag og lag § 7-5-melding om EØS-oppbevaring."
        ),
        scenario_ids=("stiftelseskostnader",),
        glossary_ids=("saft", "bilag", "kontoplan-ns4102"),
        help_articles=(
            HelpArticleRef("saf-t/export-a-saf-t-file", "Eksporter en SAF-T-fil"),
            HelpArticleRef("saf-t/check-a-saf-t-file", "Kontroller en SAF-T-fil"),
            HelpArticleRef("saf-t/download-complete-export", "Last ned komplett eksport (ZIP)"),
            HelpArticleRef(
                "saf-t/notify-skatteetaten-eea-storage", "Meld fra om EØS-oppbevaring (§ 7-5)"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/klienter/",
        page_title="Klientoversikt",
        summary=(
            "Regnskapsføreroversikt over alle selskaper du har tilgang til, med status på "
            "frister, bank og oppgaver, og import av klienter fra Altinn."
        ),
        scenario_ids=("regnskapsforer-revisor",),
        glossary_ids=("saft", "mva-melding"),
        help_articles=(
            HelpArticleRef(
                "company-and-access/see-all-clients-in-one-view", "Se alle klienter samlet"
            ),
            HelpArticleRef(
                "company-and-access/import-clients-from-altinn", "Hent klienter fra Altinn"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/webhooks/",
        page_title="Utgående webhooks",
        summary=(
            "Send sanntidsvarsler (signert med HMAC-SHA256) til egne servere når fakturaer "
            "utstedes, betalinger registreres eller bilag bokføres."
        ),
        scenario_ids=("programvare-norsk",),
        glossary_ids=("ehf-og-peppol",),
        help_articles=(
            HelpArticleRef("ai/configure-outbound-webhooks", "Sett opp utgående webhooks"),
        ),
    ),
    RouteHelpSpec(
        route="/organisasjon/",
        page_title="Innstillinger for selskapet",
        summary=(
            "Oppdater bankkontonumre, første regnskapsår, mva-registrering, "
            "e-faktura (EHF/Peppol), Altinn-systembruker, medlemmer, revisor, "
            "KI-innstillinger og API-/integrasjonsnøkler."
        ),
        scenario_ids=("stiftelseskostnader", "mva-oppgjor"),
        glossary_ids=("mva", "ehf-og-peppol"),
        help_articles=(
            HelpArticleRef("company-and-access/edit-company-details", "Endre selskapsopplysninger"),
            HelpArticleRef(
                "company-and-access/change-first-financial-year", "Endre første regnskapsår"
            ),
            HelpArticleRef("company-and-access/add-a-bank-account", "Legg til bankkonto"),
            HelpArticleRef(
                "bank/set-up-ocr-and-kid-with-your-bank",
                "Sett opp OCR-avtale (KID) i banken",
            ),
            HelpArticleRef("company-and-access/set-vat-registration", "Sett mva-registrering"),
            HelpArticleRef(
                "company-and-access/register-for-e-invoicing", "Registrer for e-faktura (EHF)"
            ),
            HelpArticleRef("company-and-access/invite-a-colleague", "Inviter en kollega"),
            HelpArticleRef("ai/invite-an-ai", "Inviter en KI-assistent"),
        ),
    ),
    RouteHelpSpec(
        route="/bilag/",
        page_title="Bilag",
        summary=(
            "Alle bokførte bilag fra samtlige journaler på ett sted, med mulighet til å "
            "filtrere per konto og se alle vedlegg."
        ),
        scenario_ids=("reversere-rette-bilag", "periodisering-forskudd", "mva-oppgjor"),
        glossary_ids=("bilag", "hovedbok", "dobbel-bokforing"),
        help_articles=(
            HelpArticleRef("vouchers/see-every-voucher", "Se alle bilag i regnskapet"),
            HelpArticleRef(
                "vouchers/see-what-went-in-and-out-of-the-bank", "Se bevegelser inn og ut av banken"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/inngaende-balanse/",
        page_title="Inngående balanse",
        summary=(
            "Legg inn startverdier og startbalanse fra forrige regnskapsår eller forrige "
            "program (inkludert brukskonto, sparekonto og egenkapital), enten manuelt, fra "
            "saldobalanse eller fra en SAF-T-fil."
        ),
        scenario_ids=("inngaende-balanse-oppstart", "aksjekapital-innskudd", "lan-avdrag-renter"),
        glossary_ids=("inngaende-balanse", "balanse", "saldobalanse"),
        help_articles=(
            HelpArticleRef(
                "opening-balance-and-year-end/decide-whether-you-need-an-opening-balance",
                "Trenger du inngående balanse?",
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/enter-an-opening-balance",
                "Legg inn inngående balanse",
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/import-a-saf-t-file",
                "Importer inngående balanse fra SAF-T",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/tidligere-program/",
        page_title="Hent fra tidligere program",
        summary=(
            "Last opp komplett Fiken-eksport (ZIP med inntil 100 SAF-T-filer, Fra og med år og "
            "kontokobling for 1920:01/02), eller SAF-T/CSV/Excel fra Tripletex, PowerOffice Go "
            "eller Conta for å ta med kontoplan, parter og bilag over i Myntos."
        ),
        scenario_ids=("aksjekapital-innskudd",),
        glossary_ids=("saft", "inngaende-balanse"),
        help_articles=(
            HelpArticleRef(
                "opening-balance-and-year-end/bring-your-books-over-from-saf-t-files",
                "Ta med regnskapet fra SAF-T-filer",
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/compare-myntos-with-the-previous-program",
                "Sammenlign med forrige program",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/manuelt-bilag/",
        page_title="Manuelt bilag",
        summary=(
            "Før frie debet- og kreditposteringer med skriftlig begrunnelse, for eksempel "
            "årsoppgjørsjusteringer, hjemmekontor i ENK, utbytteavsetning og omklassifisering."
        ),
        scenario_ids=(
            "hjemmekontor-enk",
            "reversere-rette-bilag",
            "forskuddsskatt-as",
            "utbytte-as",
            "aksjekapital-innskudd",
        ),
        glossary_ids=("debet-og-kredit", "dobbel-bokforing", "bilag"),
        help_articles=(
            HelpArticleRef(
                "opening-balance-and-year-end/post-a-manual-voucher", "Før et manuelt bilag"
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/make-year-end-adjustments",
                "Gjør årsoppgjørsjusteringer",
            ),
            HelpArticleRef(
                "opening-balance-and-year-end/reverse-a-manual-voucher", "Reverser et manuelt bilag"
            ),
        ),
    ),
    RouteHelpSpec(
        route="/godkjenning/",
        page_title="Godkjenning",
        summary=(
            "Kontroller og godkjenn eller avvis handlinger som en tilkoblet KI-agent har "
            "forberedt før de bokføres, sendes ut av Myntos, leser PSD2-bankdata eller "
            "mottatte e-poster i Innboks og Søppelpost første gang (med valg for «Godkjenn "
            "og tillat fremover»), eller endrer sikkerhetsinnstillinger som godkjente "
            "e-postavsendere og midlertidig masseimport."
        ),
        scenario_ids=("programvare-utland", "salgsinntekt-faktura"),
        glossary_ids=("bilag", "mva-melding"),
        help_articles=(
            HelpArticleRef("ai/approve-what-an-ai-asks", "Godkjenn det en KI ber om"),
            HelpArticleRef("ai/decline-what-an-ai-asks", "Avvis en forespørsel fra KI"),
            HelpArticleRef("ai/file-what-an-ai-asks-you-to-file", "Send inn det KI-en forberedte"),
        ),
    ),
    RouteHelpSpec(
        route="/ki/",
        page_title="KI-samtale med regnskapet",
        summary=(
            "Still spørsmål om egne tall, kostnader, frister, bokførte bilag samt mottatte "
            "e-poster og Søppelpost i Innboks direkte uten egen godkjenning først. "
            "Kjører hos Løynd innenfor EØS uten lagring eller trening."
        ),
        scenario_ids=(
            "representasjon-kundemiddag",
            "programvare-utland",
            "driftsmiddel-over-30000",
        ),
        glossary_ids=("resultatregnskap", "balanse", "likviditet"),
        help_articles=(
            HelpArticleRef("ai/ask-ki-about-your-books", "Spør Myntos KI om regnskapet"),
            HelpArticleRef("ai/choose-a-ki-level", "Velg KI-nivå"),
        ),
    ),
    RouteHelpSpec(
        route="/buskap/",
        page_title="Buskap, varelager og skattekort (landbruk)",
        summary=(
            "Tell husdyr, fôr og varelager ved årsslutt etter takseringsreglene og før "
            "jordbrukskonto, tømmerkonto og jordbruksfradrag."
        ),
        scenario_ids=("landbruk-melk-slakt-tilskudd",),
        glossary_ids=("arsavslutning", "skattemelding-naeringsspesifikasjon"),
        help_articles=(
            HelpArticleRef(
                "farming/count-livestock-and-stock", "Tell buskap og varelager ved årsslutt"
            ),
            HelpArticleRef(
                "farming/set-up-jordbrukskonto-and-tommerkonto",
                "Sett opp jordbrukskonto, tømmerkonto og jordbruksfradrag",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/private-uttak/",
        page_title="Private uttak (landbruk)",
        summary=(
            "Registrer privat uttak av gårdens egne produkter etter Skattedirektoratets "
            "normsatser ved årsslutt."
        ),
        scenario_ids=("landbruk-melk-slakt-tilskudd", "privatuttak-enk"),
        glossary_ids=("arsavslutning", "mva"),
        help_articles=(
            HelpArticleRef("farming/record-private-withdrawals", "Før private uttak fra gården"),
        ),
    ),
    RouteHelpSpec(
        route="/kontohjelp/",
        page_title="Kontohjelp og regnskapsordbok",
        summary=(
            "Søk i «Hvilken konto?» for vanlige norske bilag, slå opp i NS 4102-kontoplanen, "
            "les regnskapsordboken og søk i alle hjelpeartiklene i Myntos."
        ),
        scenario_ids=(
            "programvare-utland",
            "konsulent-utland",
            "eksport-utland",
            "representasjon-kundemiddag",
            "pc-mobil-under-30000",
            "driftsmiddel-over-30000",
            "telefon-mobil",
            "hjemmekontor-enk",
        ),
        glossary_ids=("debet-og-kredit", "mva", "omvendt-avgiftsplikt", "kontoplan-ns4102"),
        help_articles=(
            HelpArticleRef(
                "overview/use-kontohjelp-and-context-help", "Slik bruker du Kontohjelp og sidehjelp"
            ),
            HelpArticleRef(
                "invoices/handle-cross-border-suppliers-and-customers",
                "Handel med utlandet: utenlandske leverandører og kunder",
            ),
            HelpArticleRef(
                "chart-of-accounts/understand-the-chart-of-accounts", "Forstå kontoplanen"
            ),
            HelpArticleRef("payments/choose-what-a-payment-was-for", "Velg hva betalingen gjaldt"),
        ),
    ),
    RouteHelpSpec(
        route="/likviditet/",
        page_title="Likviditetsprognose",
        summary=(
            "Se forventet kontantstrøm og banksaldo de neste 30 til 180 dagene basert på "
            "åpne kunde- og leverandørfakturaer, faste fakturaer, mva og lønn."
        ),
        scenario_ids=("salgsinntekt-faktura", "mva-oppgjor", "forskuddsskatt-as"),
        glossary_ids=("kundefordringer", "leverandorgjeld", "mva-melding"),
        help_articles=(HelpArticleRef("reports/cash-flow-forecast", "Bruk likviditetsprognosen"),),
    ),
    RouteHelpSpec(
        route="/oppgjor/",
        page_title="Betalingsoppgjør og dagsoppgjør",
        summary=(
            "Importer betalingsoppgjør fra Vipps, Stripe eller Klarna med gebyr- og "
            "mva-splitt, eller bokfør dagsoppgjør (Z-rapport) med kontroll av kassedifferanse."
        ),
        scenario_ids=("salgsinntekt-faktura", "bankgebyr-kortgebyr"),
        glossary_ids=("mva", "bilag", "bankavstemming"),
        help_articles=(
            HelpArticleRef(
                "payments/import-payment-settlement",
                "Importer betalingsoppgjør fra Vipps, Stripe eller Klarna",
            ),
            HelpArticleRef("payments/book-daily-cash-z-report", "Bokfør dagsoppgjør (Z-rapport)"),
        ),
    ),
    RouteHelpSpec(
        route="/laan/",
        page_title="Lån og utbytte",
        summary=(
            "Registrer banklån og eierlån med annuitets- eller serielånsplan, bokfør "
            "utbetaling og terminer, og håndter avsatt og utbetalt utbytte for AS (8920/2800)."
        ),
        scenario_ids=("lan-avdrag-renter", "utbytte-as", "bankgebyr-kortgebyr"),
        glossary_ids=("balanse", "resultatregnskap"),
        help_articles=(
            HelpArticleRef(
                "opening-balance-and-year-end/manage-loans-and-dividends",
                "Registrer lån, nedbetalingsplan og utbytte",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/attestering/",
        page_title="Attestering",
        summary=(
            "Sett opp beløps-, leverandør- og avdelingsregler med valgfri to-trinns "
            "godkjenning og betalingsblokkering for leverandørfakturaer og reiseregninger."
        ),
        scenario_ids=("varekjop-innenlands",),
        glossary_ids=("leverandorgjeld", "bilag"),
        help_articles=(
            HelpArticleRef("invoices/set-up-approval-flow", "Sett opp attesteringsflyt"),
        ),
    ),
    RouteHelpSpec(
        route="/avstemming/",
        page_title="Avstemming og skatteoppgjør",
        summary=(
            "Kontroller bank, kunde- og leverandørreskontro, mva, lønn og skatt på ett sted, "
            "last ned komplett avstemmingspakke (ZIP) og bokfør forskuddsskatt og skatteoppgjør."
        ),
        scenario_ids=("forskuddsskatt-as", "forskuddsskatt-enk", "mva-oppgjor"),
        glossary_ids=("bankavstemming", "kundefordringer", "leverandorgjeld", "forskuddstrekk"),
        help_articles=(
            HelpArticleRef(
                "opening-balance-and-year-end/reconcile-accounts-and-tax-settlement",
                "Avstem regnskapet og bokfør forskuddsskatt og skatteoppgjør",
            ),
        ),
    ),
    RouteHelpSpec(
        route="/konto/",
        page_title="Din konto",
        summary=(
            "Endre navn, e-post, passord, tofaktorautentisering (2FA), BankID-tilkobling "
            "og aktive innlogginger på din personlige Myntos-konto."
        ),
        scenario_ids=(),
        glossary_ids=(),
        help_articles=(
            HelpArticleRef(
                "your-account/turn-on-two-factor-authentication",
                "Slå på tofaktorautentisering (2FA)",
            ),
            HelpArticleRef("your-account/sign-out-other-devices", "Logg ut andre enheter"),
            HelpArticleRef("your-account/change-or-set-your-password", "Endre eller lag passord"),
        ),
    ),
)

ROUTE_HELP_BY_PATH: dict[str, RouteHelpSpec] = {spec.route: spec for spec in ROUTE_HELP_SPECS}
