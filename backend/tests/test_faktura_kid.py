"""The payment reference, and the check digit that makes it worth having.

A KID is only useful if a mistyped one is rejected rather than reconciled
against the wrong invoice, so most of what is worth testing here is the check
digit: both schemes, because which one a seller's bank agreed is not something
this system is told.
"""

from datetime import date

import pytest

from myntos.domain.faktura import kid

ISSUE_DATE = date(2026, 11, 25)
DATO_FAKTURA = kid.KidConfig(kid_format="dato_faktura", kid_length=None, modulus="mod10")

# --- Check digits -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("base", "check"),
    [
        ("000001", "8"),
        ("000002", "6"),
        ("000010", "9"),
        ("7992739871", "3"),  # the textbook Luhn example
    ],
)
def test_the_mod10_check_digit_is_luhn(base: str, check: str) -> None:
    assert kid.mod10_check_digit(base) == check


def test_a_mod11_base_that_cannot_carry_a_check_digit_says_so() -> None:
    """A remainder of one would need a check digit of ten, which is not a digit."""
    impossible = next(
        base
        for base in (str(n).rjust(6, "0") for n in range(1, 2000))
        if _mod11_remainder(base) == 1
    )
    assert kid.mod11_check_digit(impossible) is None


def _mod11_remainder(base: str) -> int:
    return sum(int(c) * (i % 6 + 2) for i, c in enumerate(reversed(base))) % 11


def test_every_generated_kid_validates() -> None:
    for number in [*range(1, 500), 9999, 100000, 999999, 1234567]:
        generated = kid.preview_for_next(number, issue_date=ISSUE_DATE)
        assert kid.is_valid(generated), generated


def test_a_wrong_check_digit_is_caught() -> None:
    """The point of the whole exercise: 0000018 is right, so 0000011 is not."""
    assert kid.is_valid("0000018")
    assert not kid.is_valid("0000011")


def test_a_kid_from_a_mod11_bank_is_accepted_too() -> None:
    """We generate MOD10, but refusing MOD11 would reject half of Norway's banks."""
    base = "123456"
    check = kid.mod11_check_digit(base)
    assert check is not None
    assert kid.is_valid(base + check)
    # And it really is the other scheme, or this test proves nothing.
    assert check != kid.mod10_check_digit(base)


@pytest.mark.parametrize("bad", ["", "1", "abcdefg", "00000 18", "12,34", "1" * 26])
def test_what_is_not_a_kid_at_all(bad: str) -> None:
    assert not kid.is_valid(bad)


# --- Building -----------------------------------------------------------------------


def test_the_kid_is_the_issue_date_invoice_number_and_check_digit() -> None:
    built = kid.for_document_number("137", issue_date=ISSUE_DATE, config=DATO_FAKTURA)

    assert built == "202611251374"
    assert built[: kid.DATE_LENGTH] == "20261125"
    assert built[kid.DATE_LENGTH : -1] == "137"
    assert built[-1] == kid.mod10_check_digit("20261125137")


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("1", "2026112512"),
        ("18", "20261125189"),
        ("42", "20261125429"),
        ("1042", "2026112510428"),
        ("100000", "202611251000006"),
    ],
)
def test_the_kid_starts_with_the_issue_date_and_has_no_leading_zeros(
    number: str, expected: str
) -> None:
    """At least ten digits, never starting with zeros that are hard to count and type."""
    built = kid.for_document_number(number, issue_date=ISSUE_DATE, config=DATO_FAKTURA)

    assert built == expected
    assert len(built) >= kid.MIN_LENGTH
    assert not built.startswith("0")
    assert kid.is_valid(built)


def test_the_buyer_does_not_change_the_kid() -> None:
    """The invoice number already names the buyer, so the preview is the same for anyone."""
    assert kid.preview_for_next(
        7, issue_date=ISSUE_DATE, config=DATO_FAKTURA
    ) == kid.for_document_number("7", issue_date=ISSUE_DATE, config=DATO_FAKTURA)


def test_a_number_from_another_system_keeps_its_digits() -> None:
    """A series brought over may read "F-01042"; the digits are still the invoice."""
    built = kid.for_document_number("F-01042", issue_date=ISSUE_DATE, config=DATO_FAKTURA)

    assert built == kid.for_document_number("1042", issue_date=ISSUE_DATE, config=DATO_FAKTURA)
    assert kid.is_valid(built)


def test_the_shortest_generated_kid_is_ten_digits_and_banks_still_accept_shorter_ones() -> None:
    """Generated KIDs start at ten digits; validation still accepts 2-25 digits for older KIDs."""
    generated = kid.for_document_number("1", issue_date=ISSUE_DATE, config=DATO_FAKTURA)
    assert len(generated) == kid.MIN_LENGTH
    assert kid.is_valid(generated)
    assert kid.is_valid("18")
    assert kid.is_valid("000000000018")


def test_a_kid_never_outgrows_the_field() -> None:
    built = kid.for_document_number("9" * 40, issue_date=ISSUE_DATE, config=DATO_FAKTURA)
    assert len(built) == kid.MAX_LENGTH
    assert built.startswith("20261125")
    assert kid.is_valid(built)


def test_consecutive_invoices_on_the_same_day_stay_distinct() -> None:
    """High-volume companies issuing many invoices in a single day never collide."""
    built = {
        kid.for_document_number(str(n), issue_date=ISSUE_DATE, config=DATO_FAKTURA)
        for n in range(1, 20000)
    }
    assert len(built) == 19999


def test_different_issue_dates_change_the_prefix_without_colliding() -> None:
    first = kid.for_document_number("12", issue_date=date(2026, 1, 2), config=DATO_FAKTURA)
    second = kid.for_document_number("2", issue_date=date(2026, 1, 21), config=DATO_FAKTURA)
    assert first != second
    assert first.startswith("20260102")
    assert second.startswith("20260121")


def test_fixed_length_dato_faktura_pads_invoice_number_for_mod10_and_mod11() -> None:
    cfg12 = kid.KidConfig(kid_format="dato_faktura", kid_length=12, modulus="mod10")
    k5 = kid.for_document_number("5", issue_date=ISSUE_DATE, config=cfg12)
    assert len(k5) == 12
    assert k5.startswith("20261125005")
    assert kid.is_valid_for_modulus(k5, "mod10")

    cfg15_mod11 = kid.KidConfig(kid_format="dato_faktura", kid_length=15, modulus="mod11")
    seen: set[str] = set()
    for n in range(1, 300):
        generated = kid.for_document_number(str(n), issue_date=ISSUE_DATE, config=cfg15_mod11)
        assert len(generated) == 15
        assert generated.startswith("20261125")
        assert kid.is_valid_for_modulus(generated, "mod11"), generated
        seen.add(generated)
    assert len(seen) == 299


def test_faktura_only_format_supports_fixed_and_variable_lengths_for_mod10_and_mod11() -> None:
    var_cfg = kid.KidConfig(kid_format="faktura", kid_length=None, modulus="mod10")
    short = kid.for_document_number("5", issue_date=ISSUE_DATE, config=var_cfg)
    assert len(short) == 4  # minimum Nets length (005 + check)
    assert short.startswith("005")
    assert kid.is_valid_for_modulus(short, "mod10")

    longer = kid.for_document_number("2026-0042", issue_date=ISSUE_DATE, config=var_cfg)
    assert longer.startswith("20260042")
    assert kid.is_valid_for_modulus(longer, "mod10")

    fixed10_mod10 = kid.KidConfig(kid_format="faktura", kid_length=10, modulus="mod10")
    f5 = kid.for_document_number("5", issue_date=ISSUE_DATE, config=fixed10_mod10)
    assert len(f5) == 10
    assert f5.startswith("000000005")
    assert kid.is_valid_for_modulus(f5, "mod10")

    fixed10_mod11 = kid.KidConfig(kid_format="faktura", kid_length=10, modulus="mod11")
    seen: set[str] = set()
    for n in range(1, 300):
        generated = kid.for_document_number(str(n), issue_date=ISSUE_DATE, config=fixed10_mod11)
        assert len(generated) == 10
        assert kid.is_valid_for_modulus(generated, "mod11"), generated
        seen.add(generated)
    assert len(seen) == 299


def test_aar_faktura_format_supports_fixed_and_variable_lengths() -> None:
    cfg10 = kid.KidConfig(kid_format="aar_faktura", kid_length=10, modulus="mod10")
    k5 = kid.for_document_number("5", issue_date=ISSUE_DATE, config=cfg10)
    assert len(k5) == 10
    assert k5.startswith("202600005")
    assert kid.is_valid_for_modulus(k5, "mod10")

    # Yearly invoice format "2026-0042" avoids duplicating the year prefix.
    k_yearly = kid.for_document_number("2026-0042", issue_date=ISSUE_DATE, config=cfg10)
    assert len(k_yearly) == 10
    assert k_yearly.startswith("202600042")
    assert kid.is_valid_for_modulus(k_yearly, "mod10")

    var_cfg = kid.KidConfig(kid_format="aar_faktura", kid_length=None, modulus="mod10")
    k_var = kid.for_document_number("42", issue_date=ISSUE_DATE, config=var_cfg)
    assert len(k_var) == 7
    assert k_var.startswith("202642")
    assert kid.is_valid_for_modulus(k_var, "mod10")

    cfg10_mod11 = kid.KidConfig(kid_format="aar_faktura", kid_length=10, modulus="mod11")
    seen: set[str] = set()
    for n in range(1, 300):
        generated = kid.for_document_number(str(n), issue_date=ISSUE_DATE, config=cfg10_mod11)
        assert len(generated) == 10
        assert generated.startswith("2026")
        assert kid.is_valid_for_modulus(generated, "mod11"), generated
        seen.add(generated)
    assert len(seen) == 299


def test_variable_length_mod11_handles_remainder_one_without_collisions() -> None:
    for fmt in ("dato_faktura", "aar_faktura", "faktura"):
        cfg = kid.KidConfig(kid_format=fmt, kid_length=None, modulus="mod11")  # type: ignore[arg-type]
        seen: set[str] = set()
        for n in range(1, 250):
            generated = kid.for_document_number(str(n), issue_date=ISSUE_DATE, config=cfg)
            assert kid.is_valid_for_modulus(generated, "mod11"), generated
            assert len(generated) <= kid.MAX_LENGTH
            seen.add(generated)
        assert len(seen) == 249


def test_unik_opaque_kid_generates_valid_non_pattern_fixed_lengths() -> None:
    implicit_default = kid.KidConfig()
    assert implicit_default.kid_format == "unik"
    assert implicit_default.effective_length == kid.DEFAULT_OPAQUE_LENGTH == 10
    assert implicit_default.modulus == "mod10"

    default_cfg = kid.KidConfig(kid_format="unik", kid_length=None, modulus="mod10")
    assert default_cfg.effective_length == kid.DEFAULT_OPAQUE_LENGTH == 10

    seen_mod10: set[str] = set()
    for n in range(1, 80):
        generated = kid.for_document_number(str(n), issue_date=ISSUE_DATE, config=default_cfg)
        assert len(generated) == 10
        assert not generated.startswith("0")
        assert not generated.startswith("20261125")
        assert kid.is_valid_for_modulus(generated, "mod10"), generated
        seen_mod10.add(generated)
    assert len(seen_mod10) == 79

    # Issuing twice with the same inputs draws fresh opaque KIDs rather than a predictable sequence.
    a = kid.for_document_number("42", issue_date=ISSUE_DATE)
    b = kid.for_document_number("42", issue_date=ISSUE_DATE)
    assert len(a) == 10 and len(b) == 10
    assert a != b

    # MOD11 and custom fixed lengths (8, 12, 15, 25) all validate strictly and never start with 0.
    for length in (8, 12, 15, 25):
        cfg_m11 = kid.KidConfig(kid_format="unik", kid_length=length, modulus="mod11")
        for _ in range(30):
            generated = kid.for_document_number("7", issue_date=ISSUE_DATE, config=cfg_m11)
            assert len(generated) == length
            assert not generated.startswith("0")
            assert kid.is_valid_for_modulus(generated, "mod11"), generated


def test_unik_preview_is_deterministic_and_non_pattern() -> None:
    p1 = kid.preview_for_next("5", issue_date=ISSUE_DATE)
    p2 = kid.preview_for_next("5", issue_date=ISSUE_DATE)
    p42 = kid.preview_for_next("42", issue_date=ISSUE_DATE)
    assert p1 == p2 == "5200546959"
    assert p42 == "3405400197"
    assert p1 != p42
    assert len(p1) == 10
    assert not p1.startswith("0")
    assert kid.is_valid_for_modulus(p1, "mod10")

    cfg12 = kid.KidConfig(kid_format="unik", kid_length=12, modulus="mod10")
    assert kid.preview_for_next("5", issue_date=ISSUE_DATE, config=cfg12) == "911889004956"

    cfg_m11 = kid.KidConfig(kid_format="unik", kid_length=10, modulus="mod11")
    pm11 = kid.preview_for_next("42", issue_date=ISSUE_DATE, config=cfg_m11)
    assert len(pm11) == 10
    assert not pm11.startswith("0")
    assert kid.is_valid_for_modulus(pm11, "mod11")


@pytest.mark.parametrize(
    ("fmt", "length", "modulus"),
    [
        ("ukjent", None, "mod10"),
        ("dato_faktura", None, "mod97"),
        ("dato_faktura", 9, "mod10"),
        ("aar_faktura", 5, "mod10"),
        ("unik", 7, "mod10"),
        ("faktura", 3, "mod10"),
        ("faktura", 26, "mod10"),
    ],
)
def test_validate_config_rejects_invalid_combinations(
    fmt: str, length: int | None, modulus: str
) -> None:
    with pytest.raises(ValueError):
        kid.validate_config(kid_format=fmt, kid_length=length, modulus=modulus)
