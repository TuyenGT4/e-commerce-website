from decimal import ROUND_HALF_UP, Decimal

from plugin.countries import TAX_RATES, canonical_country

CENT = Decimal("0.01")


def round_money(amount):
    """Làm tròn đến cent, 0.005 làm tròn lên."""
    return Decimal(amount).quantize(CENT, rounding=ROUND_HALF_UP)


def tax_calculation(country, order_total):
    rate = Decimal(TAX_RATES.get(canonical_country(country), "0"))
    return round_money(Decimal(order_total) * rate / 100)
