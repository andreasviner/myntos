"""What the XSD does not check, checked before the file leaves.

Altinn validates an RF-1363 attachment against the schema and nothing else. The
schema says an ``AccountID`` on a line is a string of at most 70 characters; it
does not say the account exists in ``MasterFiles``. It says a
``GroupingCategory`` is a string; it does not say the category is in
Skatteetaten's list for the year. A file that is wrong in those ways is
accepted, and the error surfaces at the bokettersyn, which is the one moment
the file exists for.

So this module reads the same :class:`~myntos.saft.export.AuditFile` the file is
written from and lists what is wrong with it, in Norwegian, because the person
who has to fix it is the one reading.

Two severities. A **feil** stops the download: a file that would fail at the
auditor is worse than no file, because it looks like compliance. A **merknad**
is something a person should look at and may well be right, like a year whose
grouping list Skatteetaten has not published yet.
"""

from __future__ import annotations

import enum
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import pairwise

from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
)
from myntos.saft import codes
from myntos.saft.export import (
    ZERO,
    Address,
    AuditFile,
    PartyKind,
    TaxRatePeriod,
    normalize_bank_account,
    split_contact_name,
)

# Maximum lengths the schema gives the identifiers and texts Myntos stores in
# wider columns. Truncating would be worse than refusing: two vouchers whose ids
# differ only past the limit would become one id in the file.
_LIMITS: dict[str, int] = {
    "JournalID": 18,  # SAFshorttextType
    "JournalDescription": 256,  # SAFlongtextType
    "Journal/Type": 9,  # SAFcodeType
    "RecordID": 18,  # SAFshorttextType
    "TransactionID": 70,  # SAFmiddle2textType
    "AccountID": 70,  # SAFmiddle2textType
    "AccountDescription": 256,  # SAFlongtextType
    "GroupingCategory": 256,  # SAFlongtextType
    "GroupingCode": 35,  # SAFmiddle1textType
    "CustomerID/SupplierID": 35,  # SAFmiddle1textType
    "SourceDocumentID": 35,  # SAFmiddle1textType
    "SourceID": 35,  # SAFmiddle1textType
    "SystemID": 18,  # SAFshorttextType
    "VoucherType": 70,  # SAFmiddle2textType
    "Description": 256,  # SAFlongtextType
    "TaxCode": 70,  # SAFmiddle2textType
    "TaxCodeDescription": 256,  # SAFlongtextType
    "AnalysisType": 9,  # SAFcodeType
    "AnalysisID": 35,  # SAFmiddle1textType
    "AnalysisDescription": 256,  # SAFlongtextType
    "OwnerID": 35,  # SAFmiddle1textType
    "RegistrationNumber": 35,  # SAFmiddle1textType
    "Name": 256,  # SAFlongtextType
    "FirstName": 35,  # SAFmiddle1textType
    "LastName": 70,  # SAFmiddle2textType
    "SoftwareVersion": 18,  # SAFshorttextType
    "Telephone": 18,  # SAFshorttextType
    "Email": 70,  # SAFmiddle2textType
    "HeaderComment": 256,  # SAFlongtextType
    "UserID": 256,  # SAFlongtextType
    "BankAccountNumber": 35,  # SAFmiddle1textType
    "BankAccountName": 70,  # SAFmiddle2textType
    "IBANNumber": 35,  # SAFmiddle1textType
    "BIC": 18,  # SAFshorttextType
    "StreetName": 256,  # SAFlongtextType
    "City": 256,  # SAFlongtextType
    "PostalCode": 70,  # SAFmiddle2textType
}

# The two standard codes whose TaxInformation legitimately sits on the VAT
# account line itself: border VAT on a tollpass, where the bill *is* the tax.
_TAX_ON_VAT_LINE = frozenset({"14", "15"})
_ANALYSIS_STATUSES = frozenset({"Active", "Closed", "Observation", "Passive"})
_CENT = Decimal("0.01")
_IBAN_RE = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$")
_PERSONAL_ID_RE = re.compile(r"^\d{11}$", re.ASCII)


def _xml_clean(value: str | None) -> str:
    """Match ``saft.export``'s XML 1.0 sanitization so control-only keys are caught as empty."""
    if value is None:
        return ""
    return strip_illegal_xml_chars(value).strip()


class Severity(enum.StrEnum):
    FEIL = "feil"
    MERKNAD = "merknad"


@dataclass(frozen=True)
class Finding:
    severity: Severity
    # Stable and machine-readable, for the frontend and for tests; the message
    # is for people and may be reworded.
    code: str
    message: str


def _too_long(kind: str, value: str | None) -> bool:
    return value is not None and len(_xml_clean(value)) > _LIMITS[kind]


def _has_excess_decimals(amount: Decimal) -> bool:
    if not amount.is_finite():
        return True
    try:
        return amount != amount.quantize(_CENT)
    except InvalidOperation:
        return True


def _valid_iban(iban: str) -> bool:
    cleaned = "".join(iban.split()).upper()
    if not _IBAN_RE.match(cleaned):
        return False
    rearranged = cleaned[4:] + cleaned[:4]
    expanded = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    return int(expanded) % 97 == 1


def check(audit: AuditFile) -> list[Finding]:
    findings: list[Finding] = []

    def feil(code: str, message: str) -> None:
        findings.append(Finding(Severity.FEIL, code, message))

    def merknad(code: str, message: str) -> None:
        findings.append(Finding(Severity.MERKNAD, code, message))

    def check_address(address: Address, owner_label: str) -> None:
        if address.is_empty:
            return
        if (
            _too_long("StreetName", address.street)
            or _too_long("City", address.city)
            or _too_long("PostalCode", address.postal_code)
        ):
            feil("for_lang_adresse", f"Adressen til {owner_label} er for lang for SAF-T.")
        if address.country is not None and address.country.strip():
            country = address.country.strip().upper()
            if country not in codes.ISO_COUNTRY_CODES:
                feil(
                    "ugyldig_landkode",
                    f"Landkoden «{address.country}» på {owner_label} er ikke en gyldig "
                    "toboks-landkode (ISO 3166-1).",
                )

    # --- Header & selection criteria -----------------------------------------
    if audit.start > audit.end:
        feil(
            "ugyldig_periode",
            f"Startdato ({audit.start:%d.%m.%Y}) er etter sluttdato ({audit.end:%d.%m.%Y}).",
        )
    elif (audit.end - audit.start).days > 366:
        feil(
            "for_lang_periode",
            "SAF-T tillater maksimalt ett regnskapsår per fil "
            f"({audit.start:%d.%m.%Y} til {audit.end:%d.%m.%Y}).",
        )

    if not _xml_clean(audit.company.orgnr):
        feil(
            "ugyldig_orgnr",
            "SAF-T Financial XML krever et 9-sifret organisasjonsnummer. "
            "Bruk portabel regnskapsdump (ZIP) eller Excel-eksport (.xlsx) i stedet.",
        )
    elif _too_long("RegistrationNumber", audit.company.orgnr):
        feil(
            "ugyldig_orgnr",
            "Selskapets organisasjonsnummer er for langt for SAF-T.",
        )
    if not _xml_clean(audit.company.name) or _too_long("Name", audit.company.name):
        feil(
            "for_langt_selskapsnavn",
            "Selskapsnavnet mangler eller er lengre enn 256 tegn.",
        )
    first_name, last_name = split_contact_name(audit.company.contact_name)
    if _too_long("FirstName", first_name) or _too_long("LastName", last_name):
        feil(
            "for_langt_kontaktnavn",
            "Navnet på kontaktpersonen i Header/Contact er for langt for SAF-T (maks 70 tegn).",
        )
    if _too_long("SoftwareVersion", audit.software_version):
        feil("for_lang_programversjon", "Programversjonen er lengre enn 18 tegn.")
    if _too_long("Telephone", audit.company.telephone):
        feil(
            "for_langt_telefonnummer",
            f"Selskapets telefonnummer ({audit.company.telephone}) er lengre enn 18 tegn.",
        )
    if _too_long("Email", audit.company.email):
        feil(
            "for_lang_epost",
            f"Selskapets e-postadresse ({audit.company.email}) er lengre enn 70 tegn.",
        )
    if _too_long("HeaderComment", audit.header_comment):
        feil("for_lang_kommentar", "Filkommentaren i HeaderComment er lengre enn 256 tegn.")
    if _too_long("UserID", audit.user_id):
        feil("for_lang_brukerid", "Bruker-ID i Header/UserID er lengre enn 256 tegn.")
    check_address(audit.company.address, audit.company.name or "selskapet")

    # --- Master data ----------------------------------------------------------
    account_counts = Counter(_xml_clean(account.account_id) for account in audit.accounts)
    for account_id, count in account_counts.items():
        if not account_id:
            feil("tom_konto", "En konto i kontoplanen mangler kontonummer.")
        elif count > 1:
            feil(
                "dobbel_konto",
                f"Konto {account_id} finnes {count} ganger i kontoplanen.",
            )
    account_by_id = {_xml_clean(account.account_id): account for account in audit.accounts}
    account_ids = {aid for aid in account_by_id if aid}

    for raw_bank in audit.company.bank_accounts:
        bank = normalize_bank_account(raw_bank)
        number = _xml_clean(bank.account_number)
        iban = "".join(_xml_clean(bank.iban).split()).upper()
        bic = "".join(_xml_clean(bank.bic).split()).upper() if bank.bic is not None else None
        if _too_long("BankAccountNumber", number) or _too_long("BankAccountName", bank.name):
            feil(
                "for_lang_bankkonto",
                f"Bankkontoen {number or iban} har nummer eller navn som er for langt for SAF-T.",
            )
        if not number and iban and (_too_long("IBANNumber", iban) or not _valid_iban(iban)):
            feil("ugyldig_iban", f"IBAN-nummeret {iban} er ugyldig.")
        if _too_long("BIC", bic):
            feil("for_lang_bankkonto", f"BIC-koden {bic} er lengre enn 18 tegn.")
        bank_currency = _xml_clean(bank.currency_code).upper()
        if bank_currency and bank_currency not in codes.ISO_CURRENCY_CODES:
            feil(
                "ugyldig_valutakode",
                f"Valutakoden «{bank.currency_code}» på bankkontoen er ugyldig (ISO 4217).",
            )
        bank_gl = _xml_clean(bank.gl_account_id)
        if bank_gl and bank_gl not in account_ids:
            feil(
                "ukjent_bankkonto_gl",
                f"Bankkontoen peker til hovedbokskonto {bank.gl_account_id}, "
                "som ikke er i kontoplanen.",
            )

    published = codes.grouping_pairs(audit.year) is not None
    if not published:
        merknad(
            "grupperingsliste_mangler",
            f"Skatteetaten har ikke publisert en grupperingsliste for {audit.year} som Myntos "
            "kjenner til, så kontoenes næringsspesifikasjonskoder er ikke kontrollert mot den.",
        )
    for account in audit.accounts:
        if _has_excess_decimals(account.opening.net) or _has_excess_decimals(account.closing.net):
            feil(
                "ugyldig_desimalpresisjon",
                f"Konto {account.account_id} har saldo med mer enn to desimaler.",
            )
        if _too_long("AccountID", account.account_id):
            feil("for_lang_konto", f"Kontonummeret {account.account_id} er for langt for SAF-T.")
        if _too_long("AccountDescription", account.description):
            feil(
                "for_lang_kontobeskrivelse",
                f"Kontonavnet på konto {account.account_id} er lengre enn 256 tegn.",
            )
        if account.grouping_category is None or account.grouping_code is None:
            feil(
                "gruppering_mangler",
                f"Konto {account.account_id} har ingen næringsspesifikasjonskode for {audit.year}.",
            )
            continue
        if _too_long("GroupingCategory", account.grouping_category) or _too_long(
            "GroupingCode", account.grouping_code
        ):
            feil(
                "for_lang_gruppering",
                f"Grupperingen på konto {account.account_id} er for lang for SAF-T.",
            )
        valid = codes.is_valid_grouping(
            audit.year, account.grouping_category, account.grouping_code
        )
        if valid is False:
            feil(
                "ukjent_gruppering",
                f"Konto {account.account_id} er knyttet til {account.grouping_category} "
                f"{account.grouping_code}, som ikke finnes i Skatteetatens liste for "
                f"{audit.year}.",
            )
        if account.grouping_code == "2050" and account.closing.net > ZERO:
            # Positive equity (2050) with a debit closing balance is negative
            # equity, which the list puts on 2080. A static mapping cannot know.
            merknad(
                "negativ_egenkapital",
                f"Konto {account.account_id} er ført som positiv egenkapital, men har "
                "debetsaldo ved årets slutt. Negativ egenkapital skal grupperes som 2080.",
            )

    party_ids: dict[PartyKind, set[str]] = {PartyKind.CUSTOMER: set(), PartyKind.SUPPLIER: set()}
    party_counts: Counter[tuple[PartyKind, str]] = Counter(
        (party.kind, _xml_clean(party.party_id)) for party in audit.parties
    )
    for (kind, pid), count in party_counts.items():
        label = "Kunde" if kind is PartyKind.CUSTOMER else "Leverandør"
        if not pid:
            feil("tom_partsid", f"{label} mangler kunde- eller leverandørnummer.")
        elif count > 1:
            feil("dobbel_partsid", f"{label} {pid} finnes {count} ganger i registeret.")

    party_balance_accounts: dict[tuple[PartyKind, str], set[str]] = {}
    for party in audit.parties:
        pid = _xml_clean(party.party_id)
        if pid:
            party_ids[party.kind].add(pid)
        if _too_long("CustomerID/SupplierID", pid):
            feil(
                "for_lang_partsid",
                f"Kunde- eller leverandørnummeret {pid} er lengre enn 35 tegn.",
            )
        if _too_long("Name", party.name):
            feil("for_langt_navn", f"Navnet på {pid} er lengre enn 256 tegn.")
        if _too_long("RegistrationNumber", party.orgnr):
            feil(
                "ugyldig_orgnr",
                f"Organisasjonsnummeret på {party.name} er lengre enn 35 tegn.",
            )
        check_address(party.address, party.name or pid)

        seen_bal_accounts: set[str] = set()
        for bal in party.all_balance_accounts:
            bal_id = _xml_clean(bal.account_id)
            if _has_excess_decimals(bal.opening.net) or _has_excess_decimals(bal.closing.net):
                feil(
                    "ugyldig_desimalpresisjon",
                    f"{party.name} ({pid}) på konto {bal_id} har saldo med mer enn to desimaler.",
                )
            if bal_id in seen_bal_accounts:
                feil(
                    "dobbel_reskontrokonto",
                    f"{party.name} har reskontrokonto {bal_id} oppført flere ganger.",
                )
            seen_bal_accounts.add(bal_id)
            if bal_id not in account_ids:
                feil(
                    "ukjent_reskontrokonto",
                    f"{party.name} avregnes mot konto {bal_id}, som ikke er i kontoplanen.",
                )
        party_balance_accounts[(party.kind, pid)] = seen_bal_accounts

    standard = codes.standard_tax_codes()
    tax_codes = {_xml_clean(rate.code) for rate in audit.tax_rates if _xml_clean(rate.code)}
    rates_by_code: dict[str, list[TaxRatePeriod]] = defaultdict(list)
    for rate in audit.tax_rates:
        tcode = _xml_clean(rate.code)
        std_code = _xml_clean(rate.standard_tax_code)
        if not tcode:
            feil("tom_mvakode", "En rad i mva-tabellen mangler mva-kode.")
            continue
        if _too_long("TaxCode", tcode):
            feil("for_lang_mvakode", f"Mva-koden {tcode} er lengre enn 70 tegn.")
        if _too_long("TaxCodeDescription", rate.description):
            feil(
                "for_lang_mvabeskrivelse",
                f"Beskrivelsen på mva-kode {tcode} er lengre enn 256 tegn.",
            )
        if rate.rate < ZERO:
            feil("negativt_belop", f"Mva-kode {tcode} har negativ sats ({rate.rate}).")
        if rate.valid_to is not None and rate.valid_to <= rate.valid_from:
            feil(
                "ugyldig_mvaperiode",
                f"Mva-kode {tcode} har utløpsdato før eller lik startdato.",
            )
        rates_by_code[tcode].append(rate)
        if std_code not in standard:
            feil(
                "ukjent_standardkode",
                f"Mva-kode {tcode} er knyttet til standardkode {std_code}, "
                "som ikke er i Skatteetatens liste.",
            )
    for code, code_rates in rates_by_code.items():
        if len(code_rates) <= 1:
            continue
        ordered = sorted(code_rates, key=lambda r: r.valid_from)
        out_of_year = any(
            r.valid_from > audit.end or (r.valid_to is not None and r.valid_to <= audit.start)
            for r in ordered
        )
        overlaps = any(
            prev.valid_to is None or prev.valid_to > nxt.valid_from
            for prev, nxt in pairwise(ordered)
        )
        if out_of_year or overlaps:
            feil(
                "dobbel_mvakode",
                f"Mva-kode {code} finnes flere ganger i mva-tabellen med overlappende eller "
                f"utløpte perioder for {audit.year}.",
            )

    analysis_counts = Counter(
        (_xml_clean(v.analysis_type), _xml_clean(v.analysis_id)) for v in audit.analysis_values
    )
    for (atype, aid), count in analysis_counts.items():
        if not atype or not aid:
            feil("tom_dimensjon", "En dimensjon i dimensjonstabellen mangler type eller verdi.")
        elif count > 1:
            feil(
                "dobbel_dimensjon",
                f"Dimensjonen {atype}/{aid} finnes {count} ganger i dimensjonstabellen.",
            )
    analysis_pairs = {pair for pair in analysis_counts if pair[0] and pair[1]}
    for value in audit.analysis_values:
        if _too_long("AnalysisType", value.analysis_type) or _too_long(
            "AnalysisID", value.analysis_id
        ):
            feil(
                "for_lang_dimensjon",
                f"Dimensjonen {value.analysis_type}/{value.analysis_id} er for lang for SAF-T.",
            )
        if _too_long("AnalysisDescription", value.type_description) or _too_long(
            "AnalysisDescription", value.id_description
        ):
            feil(
                "for_lang_dimensjonsbeskrivelse",
                f"Beskrivelsen på dimensjon {value.analysis_type}/{value.analysis_id} er "
                "lengre enn 256 tegn.",
            )
        if value.status is not None and value.status.strip() not in _ANALYSIS_STATUSES:
            feil(
                "ugyldig_dimensjonsstatus",
                f"Dimensjonen {value.analysis_type}/{value.analysis_id} har ugyldig status "
                f"«{value.status}».",
            )

    owner_counts = Counter(_xml_clean(owner.owner_id) for owner in audit.owners)
    for owner_id, count in owner_counts.items():
        if not owner_id:
            feil("tom_eierid", "En eier i eieroversikten mangler Eier-ID (OwnerID).")
        elif count > 1:
            feil("dobbel_eierid", f"Eier-ID {owner_id} finnes {count} ganger i eieroversikten.")
    for owner in audit.owners:
        oid = _xml_clean(owner.owner_id)
        if _too_long("OwnerID", oid):
            feil(
                "for_lang_eierid",
                f"Eier-ID {oid} er lengre enn 35 tegn.",
            )
        if _too_long("Name", owner.name):
            feil("for_langt_navn", f"Navnet på eier {oid} er lengre enn 256 tegn.")
        if _too_long("RegistrationNumber", owner.registration_number):
            feil(
                "ugyldig_orgnr",
                f"Organisasjonsnummeret på eier {owner.name} er lengre enn 35 tegn.",
            )
        if owner.registration_number is not None and _PERSONAL_ID_RE.match(
            "".join(owner.registration_number.split())
        ):
            feil(
                "personnummer_i_eier",
                f"Eier {oid} inneholder et 11-sifret fødselsnummer, som ikke skal eksporteres.",
            )
        check_address(owner.address, owner.name or oid)
        if owner.account_id is not None and owner.account_id.strip() not in account_ids:
            feil(
                "ukjent_eierkonto",
                f"Eier {owner.name} peker til konto {owner.account_id}, som ikke er i kontoplanen.",
            )

    # --- Entries ---------------------------------------------------------------
    journal_counts = Counter(_xml_clean(journal.journal_id) for journal in audit.journals)
    for journal_id, count in journal_counts.items():
        if not journal_id:
            feil("tom_journal", "En journal mangler JournalID.")
        elif count > 1:
            feil("dobbel_journal", f"Journalen {journal_id} finnes {count} ganger i filen.")

    # XSD KeyTransactionReference requires TransactionID to be unique across ALL
    # journals in the file, not only within a single journal.
    global_tx_counts = Counter(_xml_clean(entry.transaction_id) for entry in audit.entries)
    for transaction_id, count in global_tx_counts.items():
        if not transaction_id:
            feil("tomt_bilagsnummer", "Et bilag mangler TransactionID.")
        elif count > 1:
            feil(
                "dobbelt_bilagsnummer",
                f"Bilagsnummer {transaction_id} finnes {count} ganger i filen. "
                "TransactionID må være unikt på tvers av alle journaler i SAF-T.",
            )

    gl_movements: dict[str, Decimal] = defaultdict(lambda: ZERO)
    party_movements: dict[tuple[PartyKind, str, str], Decimal] = defaultdict(lambda: ZERO)
    start_ym = (audit.start.year, audit.start.month)
    end_ym = (audit.end.year, audit.end.month)

    for journal in audit.journals:
        if not journal.journal_type.strip():
            feil("tom_journal", f"Journalen {journal.journal_id} mangler journaltype.")
        if _too_long("JournalID", journal.journal_id) or _too_long(
            "Journal/Type", journal.journal_type
        ):
            feil(
                "for_lang_journal",
                f"Journalen {journal.journal_id} har en id eller type som er for lang for SAF-T.",
            )
        if _too_long("JournalDescription", journal.description):
            feil(
                "for_lang_beskrivelse",
                f"Journalen {journal.journal_id}: beskrivelsen er lengre enn 256 tegn.",
            )

        for entry in journal.entries:
            name = f"Bilag {entry.transaction_id}"
            if _too_long("TransactionID", entry.transaction_id) or _too_long(
                "VoucherType", entry.voucher_type
            ):
                feil("for_langt_bilag", f"{name} har en id eller type som er for lang for SAF-T.")
            if _too_long("SourceID", entry.source_id):
                feil("for_lang_kildeid", f"{name}: SourceID er lengre enn 35 tegn.")
            if _too_long("SystemID", entry.system_id):
                feil("for_lang_systemid", f"{name}: SystemID er lengre enn 18 tegn.")
            if _too_long("Description", entry.description):
                feil("for_lang_beskrivelse", f"{name}: beskrivelsen er lengre enn 256 tegn.")
            if not 1 <= entry.period <= 12:
                feil(
                    "ugyldig_periode",
                    f"{name} har ugyldig periode {entry.period} (må være 1 til 12).",
                )
            if not audit.start <= entry.transaction_date <= audit.end:
                feil(
                    "bilag_utenfor_aaret",
                    f"{name} er datert {entry.transaction_date:%d.%m.%Y}, utenfor "
                    f"regnskapsåret {audit.year}.",
                )
            elif not start_ym <= (entry.year, entry.period) <= end_ym:
                feil(
                    "bilag_utenfor_aaret",
                    f"{name} har periode {entry.year}-{entry.period:02d}, utenfor "
                    f"utvalgsperioden for {audit.year}.",
                )
            if entry.period != entry.transaction_date.month:
                merknad(
                    "periode_avviker",
                    f"{name} er ført i periode {entry.period}, men datert "
                    f"{entry.transaction_date:%d.%m.%Y}.",
                )
            if not entry.lines:
                feil("tomt_bilag", f"{name} har ingen bilagslinjer.")
            debit = sum((line.debit for line in entry.lines), ZERO)
            credit = sum((line.credit for line in entry.lines), ZERO)
            if debit != credit:
                feil(
                    "bilag_i_ubalanse",
                    f"{name} går ikke i null: debet {debit} mot kredit {credit}.",
                )
            records = Counter(_xml_clean(line.record_id) for line in entry.lines)
            if "" in records:
                feil("tom_linjeid", f"{name} har en linje uten linjenummer (RecordID).")
            if any(count > 1 for rid, count in records.items() if rid):
                feil("dobbel_linje", f"{name} har to linjer med samme linjenummer.")

            for line in entry.lines:
                rid = _xml_clean(line.record_id)
                acc_id = _xml_clean(line.account_id)
                where = f"{name}, linje {rid}"
                if _too_long("RecordID", rid):
                    feil("for_lang_linje", f"{where}: linjenummeret er for langt for SAF-T.")
                if _too_long("Description", line.description):
                    feil("for_lang_beskrivelse", f"{where}: beskrivelsen er lengre enn 256 tegn.")
                if line.debit < ZERO or line.credit < ZERO:
                    feil(
                        "negativt_belop",
                        f"{where} har negativt beløp. Beløp i SAF-T skal være uten fortegn.",
                    )
                if line.debit > ZERO and line.credit > ZERO:
                    feil(
                        "debet_og_kredit_paa_samme_linje",
                        f"{where} har både debet- og kreditbeløp på samme linje.",
                    )
                if _has_excess_decimals(line.debit) or _has_excess_decimals(line.credit):
                    feil(
                        "ugyldig_desimalpresisjon",
                        f"{where} har beløp med mer enn to desimaler.",
                    )
                if line.currency_amount is not None and _has_excess_decimals(line.currency_amount):
                    feil(
                        "ugyldig_desimalpresisjon",
                        f"{where} har valutabeløp med mer enn to desimaler.",
                    )
                if line.currency_code and (
                    line.currency_code.strip().upper() not in codes.ISO_CURRENCY_CODES
                ):
                    feil(
                        "ugyldig_valutakode",
                        f"{where} har ugyldig valutakode «{line.currency_code}».",
                    )
                if line.exchange_rate is not None and line.exchange_rate <= ZERO:
                    feil(
                        "ugyldig_valutakurs",
                        f"{where} har ugyldig valutakurs ({line.exchange_rate}). "
                        "Valutakurs må være større enn null.",
                    )
                if acc_id not in account_ids:
                    feil(
                        "ukjent_konto",
                        f"{where} er ført på konto {acc_id}, som ikke er i kontoplanen.",
                    )
                cid = _xml_clean(line.customer_id) or None
                sid = _xml_clean(line.supplier_id) or None
                if cid is not None and sid is not None:
                    feil(
                        "baade_kunde_og_leverandor",
                        f"{where} oppgir både CustomerID og SupplierID på samme linje.",
                    )
                if cid is not None:
                    if cid not in party_ids[PartyKind.CUSTOMER]:
                        feil(
                            "ukjent_kunde",
                            f"{where} viser til en kunde som ikke er i kunderegisteret.",
                        )
                    elif acc_id not in party_balance_accounts.get((PartyKind.CUSTOMER, cid), set()):
                        feil(
                            "reskontropart_paa_feil_konto",
                            f"{where} har CustomerID {cid} på konto "
                            f"{acc_id}, som ikke er en reskontrokonto for kunden.",
                        )
                    else:
                        party_movements[(PartyKind.CUSTOMER, cid, acc_id)] += (
                            line.debit - line.credit
                        )
                if sid is not None:
                    if sid not in party_ids[PartyKind.SUPPLIER]:
                        feil(
                            "ukjent_leverandor",
                            f"{where} viser til en leverandør som ikke er i leverandørregisteret.",
                        )
                    elif acc_id not in party_balance_accounts.get((PartyKind.SUPPLIER, sid), set()):
                        feil(
                            "reskontropart_paa_feil_konto",
                            f"{where} har SupplierID {sid} på konto "
                            f"{acc_id}, som ikke er en reskontrokonto for leverandøren.",
                        )
                    else:
                        party_movements[(PartyKind.SUPPLIER, sid, acc_id)] += (
                            line.debit - line.credit
                        )
                if _too_long("SourceDocumentID", line.source_document_id):
                    feil(
                        "for_lang_dokumentreferanse",
                        f"{where}: dokumentreferansen er lengre enn 35 tegn.",
                    )

                gl_movements[acc_id] += line.debit - line.credit

                analysis_totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
                line_amount = max(line.debit, line.credit)
                for allocation in line.analysis:
                    an_type = _xml_clean(allocation.analysis_type)
                    an_id = _xml_clean(allocation.analysis_id)
                    if (an_type, an_id) not in analysis_pairs:
                        feil(
                            "ukjent_dimensjon",
                            f"{where} er fordelt på en dimensjon som ikke er i dimensjonstabellen.",
                        )
                    if allocation.amount < ZERO:
                        feil(
                            "negativt_belop",
                            f"{where} har negativt dimensjonsbeløp.",
                        )
                    elif _has_excess_decimals(allocation.amount):
                        feil(
                            "ugyldig_desimalpresisjon",
                            f"{where} har dimensjonsbeløp med mer enn to desimaler.",
                        )
                    analysis_totals[an_type] += allocation.amount
                for atype, total_alloc in analysis_totals.items():
                    if total_alloc > line_amount:
                        feil(
                            "dimensjon_overstiger_linjebelop",
                            f"{where}: fordeling på dimensjon {atype} ({total_alloc}) "
                            f"overstiger linjebeløpet ({line_amount}).",
                        )

                if line.tax is None:
                    continue
                if line.tax.rate is not None and line.tax.rate < ZERO:
                    feil(
                        "negativt_belop",
                        f"{where} har negativ mva-sats ({line.tax.rate}).",
                    )
                if line.tax.base is not None:
                    if line.tax.base < ZERO:
                        feil(
                            "negativt_belop",
                            f"{where} har negativt mva-grunnlag. "
                            "Beløp i SAF-T skal være uten fortegn.",
                        )
                    elif _has_excess_decimals(line.tax.base):
                        feil(
                            "ugyldig_desimalpresisjon",
                            f"{where} har mva-grunnlag med mer enn to desimaler.",
                        )
                if line.tax.debit_tax < ZERO or line.tax.credit_tax < ZERO:
                    feil(
                        "negativt_belop",
                        f"{where} har negativt mva-beløp. Beløp i SAF-T skal være uten fortegn.",
                    )
                if line.tax.debit_tax > ZERO and line.tax.credit_tax > ZERO:
                    feil(
                        "debet_og_kredit_paa_samme_linje",
                        f"{where} har både debet- og kredit-mva i samme TaxInformation.",
                    )
                if _has_excess_decimals(line.tax.debit_tax) or _has_excess_decimals(
                    line.tax.credit_tax
                ):
                    feil(
                        "ugyldig_desimalpresisjon",
                        f"{where} har mva-beløp med mer enn to desimaler.",
                    )
                tax_code_clean = _xml_clean(line.tax.code)
                if tax_code_clean not in tax_codes:
                    feil(
                        "ukjent_mvakode",
                        f"{where} bruker mva-kode {tax_code_clean}, som ikke er i mva-tabellen.",
                    )
                if (
                    acc_id in {OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT}
                    and tax_code_clean not in _TAX_ON_VAT_LINE
                ):
                    # The classic exporter bug, caught on the data: TaxInformation
                    # belongs on the line that carries the basis, not on the line
                    # that carries the VAT.
                    merknad(
                        "mva_paa_mvalinje",
                        f"{where} har mva-informasjon på selve mva-kontoen. Den hører hjemme "
                        "på linjen med grunnlaget.",
                    )

    # --- Totals & reconciliations ---------------------------------------------
    if audit.total_debit != audit.total_credit:
        feil(
            "hovedbok_i_ubalanse",
            f"Hovedboken går ikke i null for {audit.year}: debet {audit.total_debit} mot "
            f"kredit {audit.total_credit}.",
        )
    opening = sum((account.opening.net for account in audit.accounts), ZERO)
    if opening != ZERO:
        feil(
            "inngaaende_balanse_i_ubalanse",
            f"Inngående balanse for {audit.year} går ikke i null (differanse {opening}).",
        )
    closing = sum((account.closing.net for account in audit.accounts), ZERO)
    if closing != ZERO:
        feil(
            "utgaaende_balanse_i_ubalanse",
            f"Utgående saldobalanse for {audit.year} går ikke i null (differanse {closing}).",
        )
    for account in audit.accounts:
        acc_id = _xml_clean(account.account_id)
        expected_closing = account.opening.net + gl_movements.get(acc_id, ZERO)
        if expected_closing != account.closing.net:
            feil(
                "kontosaldo_avvik",
                f"Konto {acc_id}: inngående saldo pluss årets bevegelser "
                f"({expected_closing}) stemmer ikke med utgående saldo ({account.closing.net}).",
            )

    subledger_closing_by_account: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for party in audit.parties:
        pid = _xml_clean(party.party_id)
        for bal in party.all_balance_accounts:
            bal_id = _xml_clean(bal.account_id)
            expected_party_closing = bal.opening.net + party_movements.get(
                (party.kind, pid, bal_id), ZERO
            )
            if expected_party_closing != bal.closing.net:
                feil(
                    "reskontrosaldo_avvik",
                    f"{party.name} ({pid}) på konto {bal_id}: inngående saldo "
                    f"pluss bevegelser ({expected_party_closing}) stemmer ikke med utgående saldo "
                    f"({bal.closing.net}).",
                )
            subledger_closing_by_account[bal_id] += bal.closing.net

    for acc_id, subledger_net in sorted(subledger_closing_by_account.items()):
        gl_account = account_by_id.get(acc_id)
        if gl_account is not None and subledger_net != gl_account.closing.net:
            merknad(
                "reskontro_avviker_fra_hovedbok",
                f"Sum reskontrosaldo på konto {acc_id} ({subledger_net}) avviker fra "
                f"hovedbokssaldoen ({gl_account.closing.net}).",
            )

    return findings
