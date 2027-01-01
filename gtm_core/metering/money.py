"""Exact Decimal money."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

__all__ = [
    "CACHE_WRITE_MULT",
    "CACHE_READ_MULT",
    "_CACHE_WRITE_DEC",
    "_CACHE_READ_DEC",
    "_THOUSAND_DEC",
    "USD_QUANT",
    "CREDIT_QUANT",
    "CENT_QUANT",
    "CREDITS_PER_USD",
    "ZERO_DEC",
    "to_decimal",
    "quantize_usd",
    "quantize_credits",
    "quantize_cents",
    "usd_to_credits",
    "credits_to_usd",
    "token_cost_usd",
    "usd_for_ledger",
]


CACHE_WRITE_MULT = 1.25


CACHE_READ_MULT = 0.10


_CACHE_WRITE_DEC = Decimal("1.25")


_CACHE_WRITE_1H_DEC = Decimal("2")


_CACHE_READ_DEC = Decimal("0.10")


_THOUSAND_DEC = Decimal("1000")


USD_QUANT = Decimal("0.000001")


CREDIT_QUANT = Decimal("0.0001")


CENT_QUANT = Decimal("0.01")


CREDITS_PER_USD = Decimal("1000")


ZERO_DEC = Decimal("0")


def to_decimal(val: Any, default: Decimal = ZERO_DEC) -> Decimal:
    """Convert numeric input to exact ``Decimal`` via string representation without float rounding drift."""
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, Decimal):
        return val if val.is_finite() else default
    try:
        dec = Decimal(str(val))
        return dec if dec.is_finite() else default
    except InvalidOperation:
        return default


def quantize_usd(val: Any) -> Decimal:
    """Quantize a USD value to ``NUMERIC(10,6)`` (``0.000001``) with ``ROUND_HALF_UP``."""
    return to_decimal(val).quantize(USD_QUANT, rounding=ROUND_HALF_UP)


def quantize_credits(val: Any) -> Decimal:
    """Quantize a credit value to ``NUMERIC(14,4)`` (``0.0001``) with ``ROUND_HALF_UP``."""
    return to_decimal(val).quantize(CREDIT_QUANT, rounding=ROUND_HALF_UP)


def credits_for_json(val: Decimal | float | int) -> float:
    """Quantize a credit amount at the float boundary of an API response body."""
    return float(quantize_credits(val))


def quantize_cents(val: Any) -> Decimal:
    """Quantize a currency cent value to ``0.01`` with ``ROUND_HALF_UP``."""
    return to_decimal(val).quantize(CENT_QUANT, rounding=ROUND_HALF_UP)


def usd_to_credits(usd: Any) -> Decimal:
    """Convert USD to credits (``1 USD == 1,000 credits``) quantized to ``0.0001``."""
    return (to_decimal(usd) * CREDITS_PER_USD).quantize(CREDIT_QUANT, rounding=ROUND_HALF_UP)


def credits_to_usd(credits: Any) -> Decimal:
    """Convert credits to USD (``1,000 credits == 1 USD``) quantized to ``0.000001``."""
    return (to_decimal(credits) / CREDITS_PER_USD).quantize(USD_QUANT, rounding=ROUND_HALF_UP)


def token_cost_usd(
    input_tokens: int | float | Decimal,
    output_tokens: int | float | Decimal,
    *,
    in_per_1k: int | float | Decimal,
    out_per_1k: int | float | Decimal,
    cache_write: int | float | Decimal = 0,
    cache_read: int | float | Decimal = 0,
    cache_write_1h: int | float | Decimal = 0,
) -> Decimal:
    """Exact Decimal token cost in USD using per-1K rates and Anthropic cache multipliers (M-R2)."""
    in_equiv = (
        to_decimal(input_tokens)
        + to_decimal(cache_write_1h) * _CACHE_WRITE_1H_DEC
        + to_decimal(cache_write) * _CACHE_WRITE_DEC
        + to_decimal(cache_read) * _CACHE_READ_DEC
    )
    return in_equiv / _THOUSAND_DEC * to_decimal(in_per_1k) + to_decimal(
        output_tokens
    ) / _THOUSAND_DEC * to_decimal(out_per_1k)


def usd_for_ledger(usd: Decimal | float | int) -> float:
    """Quantize a USD cost to 6 decimal places at the single JSONL ledger float boundary (M-R2)."""
    return float(quantize_usd(usd))
