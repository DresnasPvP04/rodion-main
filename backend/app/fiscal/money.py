"""Decimal parsing and the single place where rounding is defined."""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
HUNDRED = Decimal(100)
ROUNDING_LABEL = "2 décimales, arrondi au plus proche, demi-centime vers le haut (ROUND_HALF_UP)"


def round_money(value: Decimal) -> Decimal:
    """Two decimals, half up. Assumption to confirm with the professor (docs/HUMAN_TODO.md)."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def to_decimal(value: object) -> Decimal:
    """Convert a tool argument. Raises ValueError for anything that is not a finite number."""
    if isinstance(value, bool) or value is None:
        raise ValueError("not a number")
    try:
        result = Decimal(str(value).strip())
    except InvalidOperation:
        raise ValueError("not a number") from None
    if not result.is_finite():
        raise ValueError("not a finite number")
    return result


# Printed numbers beyond these bounds are misreadings, and arithmetic on them would overflow.
_PLAIN = re.compile(r"-?\d{1,12}(\.\d{1,6})?")


def parse_printed_number(text: str) -> Decimal | None:
    """Parse a number as printed on an invoice. None when it is unreadable, ambiguous, or has
    more than 12 digits before the decimal separator or 6 after it.

    "1 234,50" and "1234.50" are accepted. "1.234" and "1,234" could mean a thousand or a
    fraction, so they are refused rather than guessed, except "1.234,50" / "1,234.50" where the
    last separator settles it.
    """
    cleaned = re.sub(r"[\s  ]", "", text)
    if len(cleaned) > 40:
        return None
    cleaned = re.sub(r"(?i)(dhs?|mad|%)\.?$", "", cleaned)
    if "," in cleaned and "." in cleaned:
        decimal_sep = "," if cleaned.rfind(",") > cleaned.rfind(".") else "."
        thousands = "." if decimal_sep == "," else ","
        if not re.fullmatch(rf"-?\d{{1,3}}(\{thousands}\d{{3}})+\{decimal_sep}\d+", cleaned):
            return None
        cleaned = cleaned.replace(thousands, "").replace(decimal_sep, ".")
    else:
        if re.fullmatch(r"-?[1-9]\d{0,2}[.,]\d{3}", cleaned):
            return None
        cleaned = cleaned.replace(",", ".")
    return Decimal(cleaned) if _PLAIN.fullmatch(cleaned) else None


def format_decimal(value: Decimal) -> str:
    """Plain notation without exponent; trailing zeros of a rate are dropped."""
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text
