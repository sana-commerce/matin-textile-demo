"""Exact FX settlement and open-item revaluation calculations."""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_EVEN, ROUND_HALF_UP, ROUND_UP

class FXSettlementError(ValueError):
    """Invalid FX settlement or revaluation input."""

_ROUNDING = {"half_up": ROUND_HALF_UP, "half_even": ROUND_HALF_EVEN,
             "down": ROUND_DOWN, "up": ROUND_UP, "floor": ROUND_FLOOR,
             "ceiling": ROUND_CEILING}

def _decimal(value, label):
    if isinstance(value, (bool, float)):
        raise FXSettlementError(f"{label} must be Decimal, int, or decimal text.")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise FXSettlementError(f"{label} is not a valid decimal.") from None
    if not result.is_finite():
        raise FXSettlementError(f"{label} must be finite.")
    return result

def _digits(value, label):
    if type(value) is not int or not 0 <= value <= 4:
        raise FXSettlementError(f"{label} must be an integer from 0 to 4.")
    return value

def _rounding(mode):
    if mode not in _ROUNDING:
        raise FXSettlementError("An explicit supported rounding mode is required.")
    return _ROUNDING[mode]

def _to_base_minor(amount_minor, source_digits, base_digits, base_per_source, rounding):
    if type(amount_minor) is not int or amount_minor <= 0:
        raise FXSettlementError("Currency amount must be a positive integer in minor units.")
    source_digits, base_digits = _digits(source_digits, "Source precision"), _digits(base_digits, "Base precision")
    rate = _decimal(base_per_source, "Exchange rate")
    if rate <= 0:
        raise FXSettlementError("Exchange rate must be positive.")
    major = Decimal(amount_minor).scaleb(-source_digits)
    quantum = Decimal(1).scaleb(-base_digits)
    return int((major * rate).quantize(quantum, rounding=_rounding(rounding)).scaleb(base_digits))

@dataclass(frozen=True)
class RealizedFXResult:
    obligation_currency: str
    settlement_currency: str
    base_currency: str
    obligation_amount_minor: int
    settlement_amount_minor: int
    carrying_base_minor: int
    settlement_base_minor: int
    realized_gain_minor: int
    realized_loss_minor: int
    obligation_rate: Decimal
    settlement_rate: Decimal

@dataclass(frozen=True)
class OpenItemRevaluation:
    obligation_currency: str
    base_currency: str
    outstanding_minor: int
    carrying_base_minor: int
    closing_base_minor: int
    unrealized_gain_minor: int
    unrealized_loss_minor: int
    closing_rate: Decimal

def calculate_realized_fx(*, direction, obligation_currency, settlement_currency, base_currency,
                           obligation_outstanding_minor, obligation_settlement_minor,
                           carrying_base_outstanding_minor, settlement_amount_minor,
                           obligation_minor_digits, settlement_minor_digits, base_minor_digits,
                           obligation_base_rate, settlement_base_rate, rounding):
    """Calculate one allocation; the obligation and payment amounts remain separate."""
    if direction not in ("receivable", "payable"):
        raise FXSettlementError("Direction must be receivable or payable.")
    currencies = (obligation_currency, settlement_currency, base_currency)
    if any(not isinstance(c, str) or len(c) != 3 or c != c.upper() for c in currencies):
        raise FXSettlementError("Currencies must be uppercase three-letter codes.")
    if type(obligation_outstanding_minor) is not int or obligation_outstanding_minor <= 0:
        raise FXSettlementError("Outstanding obligation must be positive minor units.")
    if type(obligation_settlement_minor) is not int or not 0 < obligation_settlement_minor <= obligation_outstanding_minor:
        raise FXSettlementError("Allocation must be within the outstanding obligation.")
    if type(carrying_base_outstanding_minor) is not int or carrying_base_outstanding_minor <= 0:
        raise FXSettlementError("Carrying base amount must be positive minor units.")
    _digits(obligation_minor_digits, "Obligation precision")
    _digits(settlement_minor_digits, "Settlement precision")
    _digits(base_minor_digits, "Base precision")
    mode = _rounding(rounding)
    allocated_carrying = int((Decimal(carrying_base_outstanding_minor) *
        Decimal(obligation_settlement_minor) / Decimal(obligation_outstanding_minor))
        .quantize(Decimal("1"), rounding=mode))
    if allocated_carrying <= 0 or allocated_carrying > carrying_base_outstanding_minor:
        raise FXSettlementError("Rounded carrying amount is outside the remaining base balance.")
    payment_base = _to_base_minor(settlement_amount_minor, settlement_minor_digits,
                                  base_minor_digits, settlement_base_rate, rounding)
    obligation_rate = _decimal(obligation_base_rate, "Obligation exchange rate")
    settlement_rate = _decimal(settlement_base_rate, "Settlement exchange rate")
    if obligation_rate <= 0:
        raise FXSettlementError("Obligation exchange rate must be positive.")
    signed_gain = (payment_base - allocated_carrying if direction == "receivable"
                   else allocated_carrying - payment_base)
    return RealizedFXResult(obligation_currency, settlement_currency, base_currency,
        obligation_settlement_minor, settlement_amount_minor, allocated_carrying, payment_base,
        max(signed_gain, 0), max(-signed_gain, 0), obligation_rate, settlement_rate)

def calculate_open_item_revaluation(*, direction, obligation_currency, base_currency,
                                    outstanding_minor, carrying_base_minor,
                                    obligation_minor_digits, base_minor_digits,
                                    closing_base_rate, rounding):
    """Value an open receivable/payable at an approved period-end closing rate."""
    if direction not in ("receivable", "payable"):
        raise FXSettlementError("Direction must be receivable or payable.")
    if any(not isinstance(c, str) or len(c) != 3 or c != c.upper()
           for c in (obligation_currency, base_currency)):
        raise FXSettlementError("Currencies must be uppercase three-letter codes.")
    if type(outstanding_minor) is not int or outstanding_minor <= 0:
        raise FXSettlementError("Outstanding amount must be positive minor units.")
    if type(carrying_base_minor) is not int or carrying_base_minor <= 0:
        raise FXSettlementError("Carrying base amount must be positive minor units.")
    rate = _decimal(closing_base_rate, "Closing exchange rate")
    if rate <= 0:
        raise FXSettlementError("Closing exchange rate must be positive.")
    closing_base = _to_base_minor(outstanding_minor, obligation_minor_digits,
                                  base_minor_digits, rate, rounding)
    if closing_base <= 0:
        raise FXSettlementError("Closing base-currency valuation must remain positive after rounding.")
    signed_gain = (closing_base - carrying_base_minor if direction == "receivable"
                   else carrying_base_minor - closing_base)
    return OpenItemRevaluation(obligation_currency, base_currency, outstanding_minor,
        carrying_base_minor, closing_base, max(signed_gain, 0), max(-signed_gain, 0), rate)
