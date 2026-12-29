"""Payment, bank account, and KID compliance checks for sales documents."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from myntos.core.brand import brand_name
from myntos.core.i18n import is_english
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.faktura import kid
from myntos.domain.faktura.models import SalesDocument

if TYPE_CHECKING:
    from . import Violation


def _check_payment(
    document: SalesDocument,
    *,
    today: date,
    seller_bank_account_ocr_enabled: bool | None = None,
    seller_bank_account_kid_config: kid.KidConfig | None = None,
) -> list[Violation]:
    """§ 5-1-1 nr. 5: vederlag og forfallsdato.

    A kreditnota is exempt from the due date: it does not fall due, it reverses
    something that did.
    """
    from . import Severity, Violation

    if document.is_credit_note:
        return []
    en = is_english()
    found: list[Violation] = []
    if document.due_date is None:
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 5",
                field="due_date",
                message="due date is missing" if en else "forfallsdato mangler",
            )
        )
    found += _check_payment_account(document)
    found += _check_payment_reference(
        document,
        seller_bank_account_ocr_enabled=seller_bank_account_ocr_enabled,
        seller_bank_account_kid_config=seller_bank_account_kid_config,
    )
    if document.due_date is not None and document.due_date < today:
        # Lawful (§ 5-1-1 nr. 5 asks for a forfallsdato, not for a future one)
        # and the ordinary consequence of invoicing late with terms counted from
        # delivery. Worth saying out loud, because an invoice that arrives
        # already overdue is as often a mistyped date as a deliberate one.
        found.append(
            Violation(
                rule="bokføringsforskriften § 5-1-1 nr. 5",
                field="due_date",
                message=(
                    (
                        f"the due date {document.due_date.isoformat()} has already passed; "
                        "the invoice will be overdue as soon as it is sent"
                    )
                    if en
                    else (
                        f"forfallsdatoen {document.due_date.isoformat()} har allerede vært; "
                        "fakturaen forfaller i det den sendes"
                    )
                ),
                severity=Severity.ADVARSEL,
            )
        )
    return found


def _check_payment_account(document: SalesDocument) -> list[Violation]:
    """No kontonummer, and therefore nowhere to pay the invoice.

    Blocking, and deliberately so: see the package docstring for why a finding
    that cites no paragraph is allowed to stop an issue. What the buyer receives
    without it is a demand for money with no account on it, in print, and an EHF
    file whose ``cac:PaymentMeans`` is omitted entirely rather than left empty
    (:mod:`myntos.domain.faktura.ehf` cannot emit a partial one without failing
    BR-49), so the KID disappears with it.

    A kreditnota is exempt: it pays nothing out, it reverses something that was
    charged, and it is filtered out by the caller before this runs.

    The number is snapshotted from one of the company's accounts at issue and
    never typed per invoice: what an invoice may choose is *which* account
    (``SalesDocument.bank_account_id``), and a company with none to choose from
    is the case this finding is about. So the fix is always the same one place,
    which is what the message says.
    """
    from . import Severity, Violation

    en = is_english()
    if not strip_illegal_xml_chars(document.seller_bank_account or "").strip():
        return [
            Violation(
                rule="Betalingsinformasjon",
                field="seller_bank_account",
                message=(
                    (
                        "the company has no bank account number, so the invoice would be sent "
                        "without payment details. Add a bank account under Settings -> Company"
                    )
                    if en
                    else (
                        "selskapet har ikke noe kontonummer, så fakturaen ville blitt sendt uten "
                        "å si hvor den skal betales. Legg inn en konto under "
                        "Organisasjon → Selskapet"
                    )
                ),
            )
        ]
    if (
        document.currency_code != "NOK"
        and not strip_illegal_xml_chars(getattr(document, "seller_iban", None) or "").strip()
    ):
        return [
            Violation(
                rule="Internasjonal betaling",
                field="seller_iban",
                message=(
                    (
                        f"the invoice is in {document.currency_code}, but the selected bank "
                        "account has no IBAN. Add IBAN and BIC/SWIFT to the bank account so "
                        "international customers can pay the invoice"
                    )
                    if en
                    else (
                        f"fakturaen er i {document.currency_code}, men valgt bankkonto mangler "
                        "IBAN. Legg inn IBAN og BIC/SWIFT på bankkontoen slik at utenlandske "
                        "kunder kan betale fakturaen"
                    )
                ),
                severity=Severity.ADVARSEL,
            )
        ]
    return []


def _check_payment_reference(
    document: SalesDocument,
    *,
    seller_bank_account_ocr_enabled: bool | None = None,
    seller_bank_account_kid_config: kid.KidConfig | None = None,
) -> list[Violation]:
    """Check KID validity and warn when KID disagrees with the account's OCR agreement.

    Not a legal requirement at all (a KID is a banking convenience, and nothing
    in § 5-1 asks for one), so these can only ever be warnings. They are worth
    making because the consequence is invisible until the buyer tries to pay:
    Norwegian banks reject any KID sent to an account without an active Nets OCR
    agreement (``INVALID_OCR``), or reject a hand-typed KID whose length or
    check digit does not match the account's OCR settings.
    """
    from . import Severity, Violation

    en = is_english()
    found: list[Violation] = []
    cleaned = strip_illegal_xml_chars(document.payment_reference or "").strip()
    uses_kid = bool(document.payment_reference_auto or cleaned)
    seller_country = (getattr(document, "seller_country", None) or "NO").strip().upper()
    buyer_country = (getattr(document, "buyer_country", None) or "NO").strip().upper()
    currency = (getattr(document, "currency_code", None) or "NOK").strip().upper()
    seller_acct = strip_illegal_xml_chars(document.seller_bank_account or "").strip()
    has_non_norwegian_account = bool(seller_acct) and not (
        len(seller_acct) == 11 and seller_acct.isascii() and seller_acct.isdigit()
    )
    if uses_kid and (
        currency != "NOK"
        or buyer_country != "NO"
        or seller_country != "NO"
        or has_non_norwegian_account
    ):
        found.append(
            Violation(
                rule="Betalingsinformasjon",
                field="payment_reference",
                message=(
                    (
                        "Norwegian KID only works for domestic NOK payments to a Norwegian "
                        "bank account and is not compatible with IBAN or international "
                        "payments. Turn off KID on this invoice if the customer pays in "
                        "another currency or from abroad"
                    )
                    if en
                    else (
                        "KID fungerer bare ved innenlandske NOK-betalinger til norsk "
                        "kontonummer, og er ikke kompatibelt med IBAN eller "
                        "utenlandsbetaling. Skru av KID på denne fakturaen hvis kunden "
                        "betaler i annen valuta eller fra utlandet"
                    )
                ),
                severity=Severity.ADVARSEL,
            )
        )
    if uses_kid and seller_bank_account_ocr_enabled is False:
        found.append(
            Violation(
                rule="KID-avtale med banken",
                field="payment_reference",
                message=(
                    (
                        "KID on an invoice requires an active OCR agreement on the receiving "
                        "bank account. Without one, the buyer's bank will reject KID payments. "
                        "Enable OCR agreement (KID) on the account under Company settings if "
                        "you have one, or turn off KID on this invoice"
                    )
                    if en
                    else (
                        "KID på faktura krever en aktiv OCR-avtale på mottakerkontoen i banken. "
                        "Uten OCR-avtale avviser kundens bank betaling med KID. Slå på "
                        "OCR-avtale (KID) på kontoen under Innstillinger for selskapet hvis "
                        "kontoen har avtale, eller skru av KID på fakturaen"
                    )
                ),
                severity=Severity.ADVARSEL,
            )
        )
    if document.payment_reference_auto or not cleaned:
        return found
    if not kid.is_valid(cleaned):
        found.append(
            Violation(
                rule="KID-avtale med banken",
                field="payment_reference",
                message=(
                    (
                        f"the check digit in KID {cleaned} fails both MOD10 "
                        "and MOD11 validation. The buyer's bank will likely reject it. Check the "
                        f"number or let {brand_name()} generate it"
                    )
                    if en
                    else (
                        f"kontrollsifferet i KID-en {cleaned} går ikke opp, "
                        "verken etter mod10 eller mod11. Nettbanken til kjøperen vil trolig "
                        f"avvise den. Kontroller nummeret, eller la {brand_name()} sette det"
                    )
                ),
                severity=Severity.ADVARSEL,
            )
        )
        return found
    if seller_bank_account_ocr_enabled and seller_bank_account_kid_config is not None:
        cfg = seller_bank_account_kid_config
        expected_length = cfg.effective_length
        if expected_length is not None and len(cleaned) != expected_length:
            found.append(
                Violation(
                    rule="KID-avtale med banken",
                    field="payment_reference",
                    message=(
                        (
                            f"KID {cleaned} has {len(cleaned)} digits, but the receiving bank "
                            f"account is configured for {expected_length} digits. The buyer's bank "
                            "may reject it if your OCR agreement only allows fixed lengths"
                        )
                        if en
                        else (
                            f"KID-en {cleaned} har {len(cleaned)} siffer, men mottakerkontoen er "
                            f"satt opp med fast KID-lengde på {expected_length} siffer. Kundens "
                            "bank kan avvise betalingen hvis OCR-avtalen krever fast lengde"
                        )
                    ),
                    severity=Severity.ADVARSEL,
                )
            )
        if not kid.is_valid_for_modulus(cleaned, cfg.modulus):
            mod_label = "MOD11" if cfg.modulus == "mod11" else "MOD10"
            found.append(
                Violation(
                    rule="KID-avtale med banken",
                    field="payment_reference",
                    message=(
                        (
                            f"the check digit in KID {cleaned} does not match {mod_label}, "
                            "which is configured on the receiving bank account"
                        )
                        if en
                        else (
                            f"kontrollsifferet i KID-en {cleaned} stemmer ikke med {mod_label}, "
                            "som er valgt for OCR-avtalen på mottakerkontoen"
                        )
                    ),
                    severity=Severity.ADVARSEL,
                )
            )
    return found
