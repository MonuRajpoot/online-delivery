"""Decimal-safe column types.

Money is stored as an integer number of paise and Quantity as integer
thousandths, so no floating point ever touches stored values. Both return
``decimal.Decimal`` to Python code and work unchanged on PostgreSQL.
"""
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.types import BigInteger, TypeDecorator


class _ScaledDecimal(TypeDecorator):
    impl = BigInteger
    cache_ok = True
    scale = 100
    places = Decimal("0.01")

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        d = value if isinstance(value, Decimal) else Decimal(str(value))
        return int((d * self.scale).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return (Decimal(int(value)) / self.scale).quantize(self.places)


class Money(_ScaledDecimal):
    """Rupees with 2 decimal places, stored as paise."""
    cache_ok = True
    scale = 100
    places = Decimal("0.01")


class Quantity(_ScaledDecimal):
    """Stock quantity with 3 decimal places (kg/litre/piece), stored as thousandths."""
    cache_ok = True
    scale = 1000
    places = Decimal("0.001")
