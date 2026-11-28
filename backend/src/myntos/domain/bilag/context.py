"""What the model is told about the company, and what the user typed.

Two questions are put to Løynd about an uploaded bilag — which category it
belongs to (:mod:`~myntos.domain.bilag.classification`) and what the document
says (:mod:`~myntos.domain.bilag.extraction`) — and until now both were asked in
a vacuum. The model saw a receipt and a menu of twenty-six categories, and
nothing at all about whose books it was filing them in.

That vacuum is expensive, and the expense is one-directional. A receipt for a
graphics card is *varekjøp* at a company that builds computers, *datakostnad* at
one that writes software, and a *privatuttak* at a hairdresser's; the document is
identical in all three cases and says nothing that would separate them. The
model was being asked a question it could not answer from the evidence it had,
and answering anyway is what a language model does.

So three things are put in front of it, all of them already known:

**Vedtektsfestet formål and aktivitet.** Enhetsregisteret holds both, Myntos
already fetches and stores them (see
:class:`~myntos.domain.ledger.models.CompanyRegisterSnapshot`), and between them
they are a description of what this business legitimately buys, written by the
business itself and filed with the state. Nothing else available to us describes
a company's costs so directly.

**Whether it is registered in Merverdiavgiftsregisteret.** Decides whether input
VAT is deductible at all, and therefore whether a proposed VAT code means
anything. A company outside the register that gets handed code 1 on a purchase
is being told it may reclaim VAT it may not.

**What the user typed.** The sentence in the entry form's description field,
sent with the upload as ``forklaring``, and the only one of the three the model
could not have got any other way. It exists because some bilag
are genuinely undecidable from the paper: a bank transfer of 3 000 kroner from a
private account into the company's is an owner's deposit, a loan repayment or a
sale, and only the person who made it knows which. A sentence resolves it.

Three rules govern all of it:

**It is context, never an answer.** Within this module the note is only shown
to the model: nothing here stores it, and it cannot set a field. Everything that
comes back is checked against the document exactly as before —
:func:`myntos.domain.bilag.extraction.parse_answer` still discards a date the
document does not contain, and the note is not part of the document. That is the
difference between helping the model read and letting the user dictate the
reading. The same sentence *is* stored and posted, but by another route: it is
the description field, so registering the payment files it as the bilagstekst,
which is what /ki and the personvernerklæring say.

**It is bounded.** Each part is truncated, because this text is prepended to a
document excerpt that already has a ceiling, and a formål paragraph long enough
to push the invoice out of the model's window would make the feature actively
harmful.

**It is optional, in every combination.** A company with no register snapshot, a
user with nothing to add, and a deployment with the model switched off all
produce an empty context and the behaviour Myntos had before this module
existed.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Ceilings per part. Small on purpose: this text competes with the bilag for
#: room in the model's window, and the bilag is the thing being read.
MAX_COMPANY_NAME_CHARS = 120
MAX_PURPOSE_CHARS = 300
MAX_ACTIVITY_CHARS = 250
MAX_NOTE_CHARS = 500
MAX_FILENAMES_CHARS = 180

#: Longest the whole rendered block may be. A second ceiling rather than a sum
#: of the parts above, so adding another field later cannot quietly widen the
#: total that :func:`myntos.domain.bilag.classification.excerpt` has to share a
#: window with.
MAX_CONTEXT_CHARS = 1400


def _clip(value: str | None, limit: int) -> str | None:
    """One field, whitespace collapsed and cut to ``limit``. ``None`` if empty."""
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned[:limit] or None


def _joined(lines: tuple[str, ...] | list[str] | None, limit: int) -> str | None:
    """Register free-text, which arrives as a list of lines, as one sentence."""
    if not lines:
        return None
    return _clip(" ".join(str(line) for line in lines if line), limit)


@dataclass(frozen=True)
class BilagContext:
    """Everything the model is told that is not the document itself.

    Built by the API layer from the company row, its register snapshot and the
    upload form. The domain never reads a database or a request, so this arrives
    already assembled — the same arrangement as
    :class:`~myntos.domain.bilag.interpretation.PartyHint`.
    """

    #: Name and organisasjonsnummer of the company whose books this bilag goes
    #: into. Shown to the model so it knows which party on a two-party invoice
    #: is the client itself (e.g. Lindeman Technologies AS on a foreign B2B
    #: invoice from Ademico Software) and which is the counterparty.
    company_name: str | None = None
    company_orgnr: str | None = None
    #: Vedtektsfestet formål, as filed with Enhetsregisteret.
    purpose: str | None = None
    #: Registered aktivitet. Often more concrete than the formål, which tends to
    #: be drafted broadly enough to cover anything the company might ever do.
    activity: str | None = None
    #: Næringskode with its description, e.g. "62.010 Programmeringstjenester".
    industry: str | None = None
    #: Registered in Merverdiavgiftsregisteret. ``None`` means we do not know,
    #: which is said as "ukjent" rather than guessed at — an unregistered
    #: company and one we have no answer for want different proposals.
    vat_registered: bool | None = None
    #: What the user typed on the upload form.
    note: str | None = None
    #: Which way the money went, when the user said so by clicking it (for
    #: example «Registrer betaling» / «Penger ut» or «Registrer inntekt» /
    #: «Penger inn»). Told to the model as the user's intent, next to their
    #: note, because it is the same kind of statement: about this payment, by
    #: the person registering it.
    direction: str | None = None
    #: Sanitised names of the uploaded files, so the model sees what files make
    #: up the bilag even for a single-file upload.
    filenames: tuple[str, ...] = ()
    #: Whether the books have the farming add-on. Told to the model as a fact
    #: about the company, because the one thing it most needs to know about a
    #: farm's paperwork is the thing no single document says: that a settlement
    #: with Tine's name at the top is the farm's own sale.
    farm: bool = False

    @classmethod
    def build(
        cls,
        *,
        company_name: str | None = None,
        company_orgnr: str | None = None,
        purpose: tuple[str, ...] | list[str] | None = None,
        activity: tuple[str, ...] | list[str] | None = None,
        industry_code: str | None = None,
        industry_description: str | None = None,
        vat_registered: bool | None = None,
        note: str | None = None,
        direction: str | None = None,
        filenames: tuple[str, ...] | list[str] | None = None,
        farm: bool = False,
    ) -> BilagContext:
        """Assemble one, clipping every part on the way in.

        A constructor rather than raw field assignment so the ceilings cannot be
        skipped by a caller that builds the dataclass directly — every path that
        matters goes through here.
        """
        industry = " ".join(part for part in (industry_code, industry_description) if part)
        cleaned_files: list[str] = []
        used_chars = 0
        for raw_name in filenames or ():
            cleaned = _clip(str(raw_name), 80)
            if not cleaned:
                continue
            extra = len(cleaned) + (2 if cleaned_files else 0)
            if used_chars + extra > MAX_FILENAMES_CHARS:
                break
            cleaned_files.append(cleaned)
            used_chars += extra
        return cls(
            company_name=_clip(company_name, MAX_COMPANY_NAME_CHARS),
            company_orgnr=_clip(company_orgnr, 32),
            purpose=_joined(purpose, MAX_PURPOSE_CHARS),
            activity=_joined(activity, MAX_ACTIVITY_CHARS),
            industry=_clip(industry or None, 120),
            vat_registered=vat_registered,
            note=_clip(note, MAX_NOTE_CHARS),
            direction=direction if direction in _DIRECTION_SAID else None,
            filenames=tuple(cleaned_files),
            farm=farm,
        )

    @property
    def is_empty(self) -> bool:
        """Nothing to say. The prompt then reads exactly as it did before."""
        return not self.render()

    def render(self) -> str:
        """The block that goes above the document, in plain Norwegian.

        Written as short, clear statements — who the client's company is, what
        it does, what the user wants to register, their own description, and
        which files were uploaded — while keeping Enhetsregisteret facts and the
        user's own text under distinct labels so the model can weigh them apart.
        """
        lines: list[str] = []
        if self.company_name is not None and self.company_orgnr is not None:
            lines.append(
                f"Klienten er fra selskapet {self.company_name} (org.nr. {self.company_orgnr})."
            )
        elif self.company_name is not None:
            lines.append(f"Klienten er fra selskapet {self.company_name}.")
        elif self.company_orgnr is not None:
            lines.append(f"Klienten er fra selskapet med org.nr. {self.company_orgnr}.")
        if self.purpose is not None:
            lines.append(f"Vedtektsfestet formål: {self.purpose}")
        if self.activity is not None:
            lines.append(f"Registrert aktivitet: {self.activity}")
        if self.industry is not None:
            lines.append(f"Næringskode: {self.industry}")
        if self.vat_registered is not None:
            lines.append(
                "Mva-registrert: "
                + ("ja" if self.vat_registered else "nei, ikke i Merverdiavgiftsregisteret")
            )
        if self.direction is not None:
            lines.append(f"Klienten vil registrere: {_DIRECTION_SAID[self.direction]}.")
        if self.note is not None:
            lines.append(f"Brukerens egen forklaring på bilaget: {self.note}")
        if self.filenames:
            lines.append(f"Filer i bilaget: {', '.join(self.filenames)}")
        # The farm line is fixed text and sits outside the ceiling: it is the
        # same few hundred characters on every bilag, so it cannot grow the way
        # a formål or a note can, and clipping it would cut the one sentence
        # the add-on is there to say. Last, beside the note, as a statement
        # about this company rather than about the register's data.
        if not lines and not self.farm:
            return ""
        block = "\n".join(lines)[:MAX_CONTEXT_CHARS]
        if self.farm:
            block = f"{block}\n{_FARM_SAID}" if block else _FARM_SAID
        return block


#: The two answers to "which way did the money go", as the model is told them.
#: Keyed by the API's own values, and anything else is dropped rather than
#: passed through, so this line can only ever say one of two fixed sentences.
_DIRECTION_SAID = {
    "ut": "en betaling (penger ut — kjøp eller annen utbetaling fra selskapet)",
    "inn": "en inntekt eller innbetaling (penger inn — salg eller annen innbetaling til selskapet)",
}


#: What a farm's model is told. Fixed text, never assembled from anything a user
#: typed. Two facts the paperwork of a farm turns on: a settlement from the
#: buyer is a sale, and milk, slaughter animals and grain are sold at 25 %.
_FARM_SAID = (
    "Landbruk: selskapet driver jord- eller skogbruk. Oppgjør og avregninger fra Tine, "
    "Nortura, Felleskjøpet, mølla, slakteriet eller tømmerkjøperen er salg kjøperen har "
    "skrevet ut for selskapet, altså penger inn. Melk til meieri, slaktedyr og korn har "
    "25 % mva."
)


#: The empty context. Passing this is exactly equivalent to passing nothing, and
#: having a named value for it keeps callers from having to spell `or
#: BilagContext()` at four call sites.
NO_CONTEXT = BilagContext()
