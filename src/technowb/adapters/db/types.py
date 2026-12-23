"""Custom SQLAlchemy column types.

SQLite has no native DECIMAL. SQLAlchemy's ``Numeric`` works around that by
storing a float and applying scale-preserving processors, and in testing it
does round-trip two-decimal money correctly, even under ``SUM()`` over ten
thousand rows.

That is still float storage, and FR-1603 says *exact decimals, never binary
floating point*. ``Money`` below stores integer paise instead, which is exact
by construction rather than by careful handling:

- no rounding error is possible at any magnitude
- ``SUM()`` and ``ORDER BY`` work natively in SQL, which matters because
  TECH-STACK.md 3.2 requires report aggregation to happen in SQL rather than
  by pulling rows into Python (the defect that made the old reports unusable)
- the stored value is human-readable in a database browser during support
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import Integer
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator

__all__ = ["PAISE_PER_RUPEE", "Money"]

PAISE_PER_RUPEE = Decimal(100)
_PAISE = Decimal("0.01")


class Money(TypeDecorator[Decimal]):
    """Rupees, stored as integer paise.

    Reads and writes ``Decimal``; the integer conversion is invisible to
    callers. Rounding on the way in is half-up, matching
    ``core.calculations`` -- a value arriving with more than two decimal
    places is a caller bug, but rounding it consistently is better than
    truncating it inconsistently.
    """

    impl = Integer
    cache_ok = True

    def process_bind_param(self, value: Decimal | None, dialect: Dialect) -> int | None:
        if value is None:
            return None
        if not isinstance(value, Decimal):
            # Reject float explicitly rather than silently converting it.
            # A float reaching a money column means FR-1603 was violated
            # upstream, and converting it here would hide that.
            raise TypeError(
                f"Money columns take Decimal, got {type(value).__name__}. "
                "Money is exact (FR-1603) -- never pass a float."
            )
        rupees = value.quantize(_PAISE, rounding=ROUND_HALF_UP)
        return int(rupees * PAISE_PER_RUPEE)

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        if value is None:
            return None
        return (Decimal(int(value)) / PAISE_PER_RUPEE).quantize(_PAISE)
