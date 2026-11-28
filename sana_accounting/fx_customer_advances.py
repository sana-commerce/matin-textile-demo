"""Exact arithmetic for foreign-currency customer advance applications.

This module contains pure calculations only. Posting and persistence remain in
FXCustomerAdvanceService so no calculation can create an accounting side effect.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP
from typing import Mapping


class FXCustomerAdvanceCalculationError(ValueError):
    """An FX customer advance allocation cannot be calculated safely."""


_ROUNDING: Mapping[str, str] = {
    "ROUND_HALF_UP": ROUND_HALF_UP,
    "ROUND_HALF_EVEN": ROUND_HALF_EVEN,
    "ROUND_DOWN": ROUND_DOWN,
}


def _positive_int(value: int, field: str, *, allow_zero: bool = False) -> None:
    if type(value) is not int or value < 0 or (not allow_zero and value == 0):
        qualifier = "non-negative" if allow_zero else "positive"
        raise FXCustomerAdvanceCalculationError(f"{field} must be a {qualifier} integer.")


def _round_ratio(total: int, numerator: int, denominator: int, rounding_mode: str) -> int:
    if rounding_mode not in _ROUNDING:
        raise FXCustomerAdvanceCalculationError("A supported rounding mode is required.")
    _positive_int(total, "Total", allow_zero=True)
    _positive_int(numerator, "Numerator", allow_zero=True)
    _positive_int(denominator, "Denominator")
    value = (Decimal(total) * Decimal(numerator) / Decimal(denominator))
    return int(value.quantize(Decimal("1"), rounding=_ROUNDING[rounding_mode]))


@dataclass(frozen=True)
class FXAdvanceApplicationAmounts:
    native_amount_minor: int
    advance_base_released_minor: int
    receivable_base_settled_minor: int
    realized_gain_minor: int
    realized_loss_minor: int


def calculate_fx_advance_application(
    *,
    advance_native_total_minor: int,
    advance_base_total_minor: int,
    advance_native_applied_before_minor: int,
    advance_base_released_before_minor: int,
    receivable_native_open_minor: int,
    receivable_base_open_minor: int,
    application_native_minor: int,
    advance_rounding_mode: str,
    receivable_rounding_mode: str,
) -> FXAdvanceApplicationAmounts:
    """Allocate advance and receivable carrying values without rounding drift."""
    _positive_int(advance_native_total_minor, "Original advance native amount")
    _positive_int(advance_base_total_minor, "Original advance base carrying amount")
    _positive_int(advance_native_applied_before_minor, "Previously applied native amount", allow_zero=True)
    _positive_int(advance_base_released_before_minor, "Previously released base amount", allow_zero=True)
    _positive_int(receivable_native_open_minor, "Open receivable native amount")
    _positive_int(receivable_base_open_minor, "Open receivable base carrying amount")
    _positive_int(application_native_minor, "Application native amount")

    if advance_native_applied_before_minor + application_native_minor > advance_native_total_minor:
        raise FXCustomerAdvanceCalculationError("Application exceeds the remaining advance.")
    if application_native_minor > receivable_native_open_minor:
        raise FXCustomerAdvanceCalculationError("Application exceeds the open receivable.")

    cumulative_native = advance_native_applied_before_minor + application_native_minor
    target_advance_base = _round_ratio(
        advance_base_total_minor, cumulative_native, advance_native_total_minor,
        advance_rounding_mode,
    )
    advance_base_release = target_advance_base - advance_base_released_before_minor
    if advance_base_release <= 0 or target_advance_base > advance_base_total_minor:
        raise FXCustomerAdvanceCalculationError("Application produces an invalid advance carrying release.")

    if application_native_minor == receivable_native_open_minor:
        receivable_base_release = receivable_base_open_minor
    else:
        receivable_base_release = _round_ratio(
            receivable_base_open_minor, application_native_minor,
            receivable_native_open_minor, receivable_rounding_mode,
        )
    if receivable_base_release <= 0 or receivable_base_release > receivable_base_open_minor:
        raise FXCustomerAdvanceCalculationError("Application produces an invalid receivable carrying release.")

    difference = advance_base_release - receivable_base_release
    return FXAdvanceApplicationAmounts(
        native_amount_minor=application_native_minor,
        advance_base_released_minor=advance_base_release,
        receivable_base_settled_minor=receivable_base_release,
        realized_gain_minor=max(difference, 0),
        realized_loss_minor=max(-difference, 0),
    )


def cumulative_reversal_component(
    *,
    original_component_minor: int,
    original_native_minor: int,
    native_reversed_before_minor: int,
    component_reversed_before_minor: int,
    reversal_native_minor: int,
    rounding_mode: str,
) -> int:
    """Return the exact incremental component to reverse for a partial reversal."""
    _positive_int(original_component_minor, "Original component", allow_zero=True)
    _positive_int(original_native_minor, "Original native amount")
    _positive_int(native_reversed_before_minor, "Previously reversed native amount", allow_zero=True)
    _positive_int(component_reversed_before_minor, "Previously reversed component", allow_zero=True)
    _positive_int(reversal_native_minor, "Reversal native amount")
    if native_reversed_before_minor + reversal_native_minor > original_native_minor:
        raise FXCustomerAdvanceCalculationError("Cumulative reversal exceeds the original application.")
    target = _round_ratio(
        original_component_minor,
        native_reversed_before_minor + reversal_native_minor,
        original_native_minor,
        rounding_mode,
    )
    increment = target - component_reversed_before_minor
    if increment < 0 or target > original_component_minor:
        raise FXCustomerAdvanceCalculationError("Reversal component exceeds its original snapshot.")
    return increment
