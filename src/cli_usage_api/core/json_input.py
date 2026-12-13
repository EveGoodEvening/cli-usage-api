"""JSON syntax shared by strict inputs. The caller owns size and schema checks."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any


class DuplicateKey(ValueError):
    """Callers may distinguish an ambiguous object from other JSON syntax errors."""


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKey("Duplicate key.")
        result[key] = value
    return result


def reject_constant(value: str) -> None:
    raise ValueError("Non-JSON numeric constant.")


def strict_json(data: bytes | str, *, exact: bool = False) -> Any:
    """Reject duplicate keys and non-JSON constants at any depth."""
    return json.loads(
        data,
        object_pairs_hook=unique_object,
        parse_constant=reject_constant,
        parse_float=Decimal if exact else float,
    )
