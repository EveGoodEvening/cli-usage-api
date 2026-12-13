"""Exact bounded quota percentages, credit counts and monetary amounts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation, localcontext

from cli_usage_api.core.validation import DomainError, fail, integer

# Bound coefficient precision and stored scale before any exact arithmetic.
# These generous limits preserve provider decimals without letting a compact
# exponent force gigabytes of zero padding during subtraction or presentation.
_MAX_PERCENT_DIGITS = 1024
_MAX_PERCENT_EXPONENT = 1000
_MAX_PERCENT_TEXT_LENGTH = 4096


def _representation(value: Decimal) -> tuple[int, int]:
    """The coefficient length and absolute stored exponent of a finite value."""
    parts = value.as_tuple()
    if not isinstance(parts.exponent, int):
        fail()
    return len(parts.digits), abs(parts.exponent)


def percent(value: Decimal | int | str) -> Decimal:
    """Read exact nonnegative percentages within bounded precision and scale."""
    if type(value) not in (Decimal, int, str):
        fail()
    if type(value) is str and len(value) > _MAX_PERCENT_TEXT_LENGTH:
        fail()
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        raise DomainError("Invalid percentage.") from None
    digits, exponent = _representation(result)
    if result < 0 or digits > _MAX_PERCENT_DIGITS or exponent > _MAX_PERCENT_EXPONENT:
        fail()
    return result


# Credit balances are non-currency counts; bound them tightly before any use.
_MAX_CREDIT_DIGITS = 40
_MAX_CREDIT_EXPONENT = 40
_MAX_CREDIT_TEXT_LENGTH = 64


def credit_amount(value: Decimal | int | str) -> Decimal:
    """Read an exact credit balance (zero/negative allowed) within bounded representation."""
    if type(value) not in (Decimal, int, str):
        fail()
    if type(value) is str and len(value) > _MAX_CREDIT_TEXT_LENGTH:
        fail()
    if type(value) is int and abs(value) >= 10**_MAX_CREDIT_DIGITS:
        fail()
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        raise DomainError("Invalid credit amount.") from None
    digits, exponent = _representation(result)
    if digits > _MAX_CREDIT_DIGITS or exponent > _MAX_CREDIT_EXPONENT:
        fail()
    return result


def remaining_percent(used: Decimal | int | str) -> Decimal:
    used = percent(used)
    if used >= 100:
        return Decimal(0)
    with localcontext() as context:
        digits, exponent = _representation(used)
        context.prec = max(28, digits + exponent + 3)
        return Decimal(100) - used


@dataclass(frozen=True, slots=True)
class Money:
    minor: int
    currency: str
    exponent: int

    def __post_init__(self) -> None:
        integer(self.minor)
        integer(self.exponent, minimum=0, maximum=4)
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            fail()

    def __add__(self, other: Money) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        if (self.currency, self.exponent) != (other.currency, other.exponent):
            raise DomainError("Money units must match.")
        return Money(self.minor + other.minor, self.currency, self.exponent)

    def format(self) -> str:
        digits = str(abs(self.minor)).zfill(self.exponent + 1)
        if self.exponent:
            digits = digits[: -self.exponent] + "." + digits[-self.exponent :]
        return f"{group_thousands(('-' if self.minor < 0 else '') + digits)} {self.currency}"


def group_thousands(text: str) -> str:
    """Comma-group the integer digits of plain fixed-point text (display only).

    ``"-1234567.891"`` -> ``"-1,234,567.891"``; the sign and decimals are kept as
    written. API JSON, snapshots and the debug log keep ungrouped exact values.
    """
    sign = "-" if text.startswith("-") else ""
    whole, dot, fraction = text[len(sign) :].partition(".")
    head = len(whole) % 3 or 3
    groups = [whole[:head], *(whole[i : i + 3] for i in range(head, len(whole), 3))]
    return sign + ",".join(groups) + dot + fraction


_CENT = Decimal("0.01")


def round_to_cents(value: Decimal) -> Decimal:
    """Round an exact bounded amount half-even to two decimal places (display only)."""
    value = credit_amount(value)
    with localcontext() as context:
        # credit_amount bounds digits and exponent, so this precision is exact.
        context.prec = 2 * (_MAX_CREDIT_DIGITS + _MAX_CREDIT_EXPONENT) + 4
        return value.quantize(_CENT, rounding=ROUND_HALF_EVEN)


def format_two_decimals(value: Decimal) -> str:
    """Half-even rounded, always two decimals, grouped plain notation (``1,137.50``)."""
    return group_thousands(f"{round_to_cents(value):f}")


@dataclass(frozen=True, slots=True)
class ExactMoney:
    """An exact provider money amount whose minor-unit scale is not reported.

    ``amount`` keeps the wire value (bounded like ``credit_amount``; zero and
    negative allowed). Presentation rounds to cents; data never does.
    """

    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if type(self.amount) not in (Decimal, int, str):
            fail()
        object.__setattr__(self, "amount", credit_amount(self.amount))
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            fail()

    def rounded_to_cents(self) -> tuple[Decimal, bool]:
        """The half-even cents value and whether rounding changed the amount."""
        rounded = round_to_cents(self.amount)
        return rounded, rounded != self.amount

    def format_cents(self) -> str:
        return f"{format_two_decimals(self.amount)} {self.currency}"


@dataclass(frozen=True, slots=True)
class QuotaValue:
    used_percent: Decimal | None = None
    remaining_percent: Decimal | None = None
    used_count: int | None = None
    limit_count: int | None = None
    remaining_count: int | None = None

    def __post_init__(self) -> None:
        for name in ("used_percent", "remaining_percent"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, percent(value))
        if self.used_percent is not None:
            expected = remaining_percent(self.used_percent)
            if self.remaining_percent is not None and self.remaining_percent != expected:
                fail()
            object.__setattr__(self, "remaining_percent", expected)
        if self.remaining_percent is not None and self.remaining_percent > 100:
            fail()
        for name in ("used_count", "limit_count", "remaining_count"):
            value = getattr(self, name)
            if value is not None:
                integer(value, minimum=0)
