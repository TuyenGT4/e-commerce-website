"""Số query của mỗi trang phải giữ nguyên khi số sản phẩm và số đơn tăng lên."""

import pytest
from django.core.cache import cache
from django.urls import reverse

from ecom_web.testing import make_customer, make_order, make_product, make_vendor
from store.models import Category, Review

pytestmark = pytest.mark.django_db

# (trang, người xem, số query tối đa)
PAGES = [
    ("/", None, 3),
    ("/shop/", None, 6),
    ("/filter_products/", None, 1),
    ("category", None, 4),
    ("/vendor/dashboard/", "vendor", 12),
    ("/vendor/products/", "vendor", 6),
    ("/vendor/orders/", "vendor", 7),
    ("/customer/orders/", "customer", 8),
    ("/customer/dashboard/", "customer", 10),
]


@pytest.fixture
def users():
    return {"vendor": make_vendor(), "customer": make_customer()}


def add_products_and_orders(users, count):
    for _ in range(count):
        first, second = (make_product(users["vendor"]) for _ in range(2))
        Review.objects.create(user=users["customer"], product=first, rating=4, active=True)
        make_order(users["customer"], first, second)


@pytest.mark.parametrize(("page", "role", "limit"), PAGES)
def test_query_count_does_not_grow_with_data(client, users, django_assert_max_num_queries, page, role, limit):
    if role:
        client.force_login(users[role])

    for added in (1, 7):
        add_products_and_orders(users, added)
        url = reverse("store:category", args=[Category.objects.get().pk]) if page == "category" else page
        cache.clear()  # Đo trường hợp xấu nhất: danh mục trên menu chưa có trong cache.
        with django_assert_max_num_queries(limit):
            assert client.get(url).status_code == 200
