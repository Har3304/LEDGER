"""Exact money handling: integers in minor units, Decimal only at the edges."""
from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

EXPONENT = {"INR": 2, "USD": 2, "EUR": 2, "GBP": 2, "AED": 2, "SGD": 2, "AUD": 2, "CAD": 2, "CHF": 2,
            "JPY": 0, "KRW": 0, "KWD": 3, "BHD": 3, "OMR": 3}
SYMBOL = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥"}


class MoneyError(ValueError):
    pass


def exponent(currency: str) -> int:
    if currency not in EXPONENT:
        raise MoneyError(f"unsupported currency {currency!r}")
    return EXPONENT[currency]


def to_minor(text: str | int | float | Decimal, currency: str) -> int:
    """Parse a decimal amount into minor units. Rejects values finer than the currency allows (no silent rounding)."""
    if isinstance(text, float):
        raise MoneyError("binary floats are not accepted for money")
    s = str(text).strip().replace(",", "").replace("\u20b9", "").replace("$", "")
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1]
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError) as e:
        raise MoneyError(f"unparsable amount {text!r}") from e
    if not d.is_finite():
        raise MoneyError("amount must be finite")
    scaled = d.scaleb(exponent(currency))
    if scaled != scaled.to_integral_value():
        raise MoneyError(f"amount {text!r} is finer than {currency} minor units")
    if abs(scaled) > Decimal(10) ** 15:
        raise MoneyError("amount out of range")
    return int(-scaled if neg else scaled)


def qty_times_price(qty: Decimal, price_minor: int) -> int:
    """Quantity x unit price, rounded half-even to minor units (documented domain rule for line extensions)."""
    return int((qty * Decimal(price_minor)).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def convert(minor: int, rate: Decimal, from_ccy: str, to_ccy: str) -> int:
    scale = Decimal(10) ** (exponent(to_ccy) - exponent(from_ccy))
    return int((Decimal(minor) * rate * scale).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def fmt(minor: int, currency: str) -> str:
    e = exponent(currency)
    d = Decimal(minor).scaleb(-e)
    body = f"{abs(d):,.{e}f}"
    return ("-" if minor < 0 else "") + SYMBOL.get(currency, currency + " ") + body
