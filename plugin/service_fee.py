from decimal import Decimal

from plugin.tax_calculation import round_money

SERVICE_FEE_PERCENT = Decimal("2")


def calculate_service_fee(order_total):
    return round_money(Decimal(order_total) * SERVICE_FEE_PERCENT / 100)
