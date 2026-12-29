"""English texts for what the customs declaration routes refuse, and why."""

from __future__ import annotations

import re

# The amounts on a declaration are all checked by one function, so each check has one
# sentence per amount.
_AMOUNTS: tuple[tuple[str, str], ...] = (
    ("tollverdi", "The customs value"),
    ("frakt og toll", "Freight and duty"),
    ("toll og andre avgifter", "Duty and other charges"),
    ("frakt", "Freight"),
    ("mva-grunnlaget", "The VAT basis"),
)
_AMOUNT_CHECKS: tuple[tuple[str, str], ...] = (
    ("må være et gyldig tall", "must be a valid number."),
    ("kan ha maks to desimaler (øre)", "can have at most two decimals."),
    ("kan ikke være negativ", "cannot be negative."),
    ("må være større enn null", "must be more than zero."),
)

TOLL_EXACT_EN: dict[str, str] = {
    **{
        f"{amount} {check}": f"{amount_en} {check_en}"
        for amount, amount_en in _AMOUNTS
        for check, check_en in _AMOUNT_CHECKS
    },
    "er mva-grunnlaget null, er det ingen innførselsmva å føre": (
        "If the VAT basis is zero, there is no import VAT to post."
    ),
    "toll og andre avgifter og frakt må til sammen være lik frakt og toll": (
        "Duty and other charges plus freight must add up to the freight and duty amount."
    ),
    "toll og andre avgifter kan ikke være mer enn frakt og toll til sammen": (
        "Duty and other charges cannot be more than the freight and duty amount."
    ),
    "oppgi toll og andre avgifter, mva-grunnlag eller mva-kode": (
        "Enter duty and other charges, a VAT basis or a VAT code."
    ),
    "konto 2400 er leverandørgjeld, så oppgi hvem som skal ha betalt (supplier_party_id). Vet "
    "du det ikke ennå, utelat motkontoen, så føres beløpet på konto 2990": (
        "Account 2400 is what is owed to suppliers, so say who is owed (supplier_party_id). If "
        "you do not know yet, leave out the contra account, and the amount is posted to account "
        "2990."
    ),
    "konto 1500 er kundefordringer og kan ikke være motkonto for toll og frakt": (
        "Account 1500 is what customers owe and cannot be the contra account for duty and freight."
    ),
    "tolldeklarasjonsbilag reverseres under Toll, spesial-mva og fiskeri, ikke i "
    "betalingsregisteret": (
        "Vouchers for customs declarations are reversed under Customs, special VAT & "
        "fisheries, not in the payment register."
    ),
    "deklarasjonsnummeret finnes allerede": ("This customs declaration number already exists."),
}

TOLL_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"^oppgi hvor mye av (.+?) kr i frakt og toll som er toll og andre avgifter\. "
            r"De skal med i mva-grunnlaget, og frakt skal ikke$"
        ),
        r"Enter how much of the NOK \1 in freight and duty is duty and other charges. "
        r"They belong in the VAT basis, and freight does not.",
    ),
    (
        re.compile(
            r"^tolldeklarasjon (.+?) er bokført, så mva-grunnlaget kan ikke endres\. "
            r"Reverser bilaget først$"
        ),
        r"Customs declaration \1 is posted, so its VAT basis cannot be changed. Reverse the "
        r"voucher first.",
    ),
    (
        re.compile(
            r"^tolldeklarasjon (.+?) er allerede bokført\. Reverser bilaget først hvis den skal "
            r"bokføres på nytt$"
        ),
        r"Customs declaration \1 is already posted. Reverse the voucher first if it is to be "
        r"posted again.",
    ),
    (
        re.compile(r"^tolldeklarasjon (.+?) er ikke bokført, så det er ikke noe å reversere$"),
        r"Customs declaration \1 is not posted, so there is nothing to reverse.",
    ),
    (
        re.compile(
            r"^det som skyldes en leverandør, føres på konto 2400, ikke (.+?)\. Utelat enten "
            r"motkontoen eller leverandøren$"
        ),
        r"What is owed to a supplier is posted to account 2400, not \1. Leave out either the "
        r"contra account or the supplier.",
    ),
    (
        re.compile(
            r"^[Kk]onto (\S+) er en mva-konto og kan ikke være motkonto for toll og frakt\.?$"
        ),
        r"Account \1 is a VAT account and cannot be the contra account for duty and freight.",
    ),
    (
        re.compile(r"^[Kk]onto (\S+) kan ikke brukes som kostnadskonto for tolldeklarasjon\.?$"),
        r"Account \1 cannot be used as an expense account for a customs declaration.",
    ),
)

TOLL_BY_CODE_EN: dict[str, str] = {
    "customs_supplier_required": (
        "Say which supplier is owed, or leave out the contra account to use account 2990."
    ),
    "customs_basis_unclear": (
        "The VAT basis is unknown until you say how much of the freight and duty amount is duty."
    ),
}
