"""Exact currency arithmetic for SANA; amounts are stored as integer minor units."""
from __future__ import annotations
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional


class CurrencyAmountError(ValueError):
    """Invalid currency precision, amount, or conversion policy."""


def _decimal(value: object, field: str) -> Decimal:
    if isinstance(value, (bool, float)):
        raise CurrencyAmountError(f"{field} must be supplied as Decimal, int, or decimal text.")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise CurrencyAmountError(f"{field} is not a valid decimal amount.") from None
    if not result.is_finite():
        raise CurrencyAmountError(f"{field} must be finite.")
    return result


def _quantum(minor_unit_digits: int) -> Decimal:
    if type(minor_unit_digits) is not int or not 0 <= minor_unit_digits <= 4:
        raise CurrencyAmountError("Currency minor-unit digits must be an integer from 0 to 4.")
    return Decimal(1).scaleb(-minor_unit_digits)


def to_minor_units(amount: object, minor_unit_digits: int) -> int:
    """Convert a major-unit amount without silently rounding excess precision."""
    value = _decimal(amount, "Amount")
    quantum = _quantum(minor_unit_digits)
    quantized = value.quantize(quantum)
    if quantized != value:
        raise CurrencyAmountError(
            f"Amount has more than {minor_unit_digits} fractional currency digits."
        )
    return int(quantized.scaleb(minor_unit_digits))


def from_minor_units(amount_minor: int, minor_unit_digits: int) -> Decimal:
    if type(amount_minor) is not int:
        raise CurrencyAmountError("Minor-unit amount must be an integer.")
    return Decimal(amount_minor).scaleb(-minor_unit_digits).quantize(_quantum(minor_unit_digits))


def convert_minor_units(amount_minor: int, source_minor_unit_digits: int,
                        target_minor_unit_digits: int, quote_per_base: object,
                        *, rounding: Optional[str] = None) -> int:
    """Convert currencies; quote_per_base is target-major per source-major.

    FX conversion that needs a fractional target minor unit is rejected unless
    the caller explicitly chooses a Decimal rounding mode.
    """
    if type(amount_minor) is not int:
        raise CurrencyAmountError("Minor-unit amount must be an integer.")
    source = from_minor_units(amount_minor, source_minor_unit_digits)
    rate = _decimal(quote_per_base, "Exchange rate")
    if rate <= 0:
        raise CurrencyAmountError("Exchange rate must be positive.")
    target_quantum = _quantum(target_minor_unit_digits)
    raw_target = source * rate
    quantized = raw_target.quantize(target_quantum, rounding=rounding or ROUND_HALF_UP)
    if quantized != raw_target and rounding is None:
        raise CurrencyAmountError("FX conversion requires an explicit rounding policy.")
    return int(quantized.scaleb(target_minor_unit_digits))
