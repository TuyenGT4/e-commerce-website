from decimal import Decimal

import requests

REQUEST_TIMEOUT = 10


def fetch_exchange_rates():
    response = requests.get('https://api.exchangerate-api.com/v4/latest/USD', timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    rates = response.json()['rates']
    return {currency: Decimal(str(rates[currency])) for currency in ('INR', 'NGN')}


# Tỷ giá được lấy khi gọi hàm, không lấy lúc import, để mạng chậm không chặn app khởi động.
def get_usd_to_inr_rate():
    return fetch_exchange_rates()['INR']


def get_usd_to_ngn_rate():
    return fetch_exchange_rates()['NGN']


def convert_usd_to_inr(usd_amount):
    return usd_amount * get_usd_to_inr_rate()


def convert_usd_to_kobo(usd_amount):
    return int(convert_usd_to_ngn(usd_amount) * 100)  # Convert NGN to Kobo


def convert_usd_to_ngn(usd_amount):
    return usd_amount * get_usd_to_ngn_rate()
