"""Known amount units expressed as factors of the base currency unit."""
from decimal import Decimal


UNIT_FACTORS = {"元": Decimal(1), "千元": Decimal(1000), "万元": Decimal(10000),
                "百万元": Decimal(1000000), "亿元": Decimal(100000000),
                "美元": Decimal(1), "千美元": Decimal(1000), "百万美元": Decimal(1000000),
                "港元": Decimal(1), "千港元": Decimal(1000), "百万港元": Decimal(1000000)}


def unit_family(unit):
    if unit not in UNIT_FACTORS:
        return None
    return "USD" if "美元" in unit else "HKD" if "港元" in unit else "base"


def units_convertible(left, right):
    return unit_family(left) is not None and unit_family(left) == unit_family(right)
