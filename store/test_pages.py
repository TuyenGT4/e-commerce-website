"""Ảnh thay thế, phân trang, menu danh mục và các thao tác xóa/sửa kho trong trang quản trị."""

from unittest.mock import patch

from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from redis.exceptions import ConnectionError as RedisConnectionError

from customer.models import Wishlist
from ecom_web.testing import make_customer, make_order, make_product, make_vendor
from plugin.image_url import PLACEHOLDER
from store.context import menu_categories
from store.models import Category, Gallery, Order, Product, Review, Variant, VariantItem
from userauths.models import User


class PageTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.vendor, self.customer = make_vendor(), make_customer()
        self.product = make_product(self.vendor)


class MissingImageTests(PageTestCase):
    def test_every_model_falls_back_to_placeholder(self):
        self.assertIsNotNone(finders.find(PLACEHOLDER))
        objects = [
            self.product, self.product.category, Gallery(product=self.product), self.vendor.vendor, self.customer.profile,
        ]
        for obj in objects:
            for name in (obj.image.name, "", None):
                obj.image = name
                with self.subTest(type(obj).__name__, name=name):
                    self.assertEqual(obj.get_image_url(), f"/static/{PLACEHOLDER}")

    def test_uploaded_image_is_used(self):
        self.product.image = "images/a.webp"
        self.assertEqual(self.product.get_image_url(), "/media/images/a.webp")

    def test_pages_render_without_image_and_category(self):
        order = make_order(self.customer, self.product)
        Product.objects.update(image="", category=None)
        Category.objects.update(image=None)
        Gallery.objects.create(product=self.product, image="")
        Wishlist.objects.create(user=self.customer, product=self.product)
        item = order.order_items().get()
        pages = {
            None: [
                "/", "/shop/", "/filter_products/", reverse("store:product_detail", args=[self.product.slug]),
                reverse("store:category", args=[Category.objects.get().pk]),
            ],
            self.vendor: [
                "/vendor/dashboard/", "/vendor/products/", "/vendor/orders/", "/vendor/profile/",
                reverse("vendor:update_product", args=[self.product.pk]),
                reverse("vendor:order_detail", args=[order.order_id]),
                reverse("vendor:order_item_detail", args=[order.order_id, item.item_id]),
            ],
            self.customer: [
                "/customer/dashboard/", "/customer/orders/", "/customer/wishlist/",
                reverse("customer:order_detail", args=[order.order_id]),
                reverse("customer:order_item_detail", args=[order.order_id, item.item_id]),
            ],
        }
        for user, urls in pages.items():
            client = Client()
            if user:
                client.force_login(user)
            for url in urls:
                with self.subTest(url):
                    self.assertEqual(client.get(url).status_code, 200)


class ListingTests(PageTestCase):
    def test_ratings_ignore_inactive_reviews(self):
        for user, rating, active in ((self.customer, 5, True), (self.vendor, 3, True), (None, 1, False)):
            Review.objects.create(user=user, product=self.product, rating=rating, active=active)

        product = Product.objects.with_ratings().get()
        self.assertEqual((product.avg_rating, product.review_count), (4, 2))

    def test_filters_do_not_change_rating_or_repeat_products(self):
        for user, rating in ((self.customer, 5), (self.vendor, 1)):
            Review.objects.create(user=user, product=self.product, rating=rating, active=True)
        variant = Variant.objects.create(product=self.product, name="Size")
        for content in ("M", "L"):
            VariantItem.objects.create(variant=variant, title=content, content=content)

        response = self.client.get("/filter_products/", {"rating[]": ["5", "1"], "sizes[]": ["M", "L"]})

        self.assertEqual(response.json()["product_count"], 1)
        [product] = response.context["products"]
        self.assertEqual((product.avg_rating, product.review_count), (3, 2))

    def test_home_shows_only_the_12_newest_products(self):
        for number in range(13):
            make_product(self.vendor, name=f"P{number}")

        response = self.client.get("/")

        self.assertEqual([product.name for product in response.context["products"]], [f"P{n}" for n in range(12, 0, -1)])
        self.assertContains(response, f'href="{reverse("store:shop")}"')

    def test_shop_counts_published_products_and_paginates_newest_first(self):
        for number in range(11):
            make_product(self.vendor, name=f"P{number}")
        make_product(self.vendor, name="Hidden", status="Draft")

        first, second = (self.client.get("/shop/", {"page": page}) for page in (1, 2))

        self.assertEqual(first.context["categories"].get().product_count, 12)
        self.assertEqual(first.context["products"][0].name, "P10")
        self.assertEqual([len(page.context["products"]) for page in (first, second)], [10, 2])
        self.assertContains(first, 'href="?page=2"')

    def test_order_lists_are_paginated(self):
        for _ in range(11):
            make_order(self.customer, self.product)

        for user, url in (
            (self.customer, "/customer/orders/"), (self.customer, "/customer/dashboard/"), (self.vendor, "/vendor/orders/"),
        ):
            self.client.force_login(user)
            with self.subTest(url):
                response = self.client.get(url)
                self.assertEqual(len(response.context["orders"]), 10)
                self.assertContains(response, 'href="?page=2"')
                self.assertEqual(len(self.client.get(url, {"page": 2}).context["orders"]), 1)


class MenuCategoryTests(PageTestCase):
    def test_categories_are_cached(self):
        self.assertEqual([category["title"] for category in menu_categories()], ["Phones"])
        with self.assertNumQueries(0):
            menu_categories()

    def test_page_still_renders_when_cache_is_down(self):
        with patch("store.context.cache.get", side_effect=RedisConnectionError), \
                self.assertLogs("store.context", "ERROR"):
            self.assertContains(self.client.get("/"), "Phones")


class AdminSafetyTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.create_superuser(username="r", email="r@example.com", password="x"))

    def try_to_delete(self, model, obj):
        self.client.post(reverse(f"admin:store_{model}_delete", args=[obj.pk]), {"post": "yes"})
        self.client.post(
            reverse(f"admin:store_{model}_changelist"),
            {"action": "delete_selected", "_selected_action": [obj.pk], "post": "yes"},
        )
        return not type(obj).objects.filter(pk=obj.pk).exists()

    def test_order_holding_stock_cannot_be_deleted(self):
        order = make_order(self.customer, self.product, payment_status="Processing")
        Order.objects.update(inventory_reserved=True)

        response = self.client.get(reverse("admin:store_order_delete", args=[order.pk]))
        self.assertContains(response, "still holds stock")
        self.assertFalse(self.try_to_delete("order", order))
        self.assertFalse(self.try_to_delete("orderitem", order.order_items().get()))

        self.client.post(
            reverse("admin:store_order_changelist"), {"action": "mark_failed_and_restock", "_selected_action": [order.pk]}
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 11)
        self.assertTrue(self.try_to_delete("order", order))

    def save_product(self, initial, stock):
        url = reverse("admin:store_product_change", args=[self.product.pk])
        form = self.client.get(url).context["adminform"].form
        self.assertContains(self.client.get(url), 'name="initial-stock"')
        data = {name: form[name].value() for name in form.fields if form[name].value() not in (None, "")}
        data.pop("image", None)
        data.update({"stock": stock, "initial-stock": initial, "date_0": "2026-01-01", "date_1": "00:00:00"})
        for prefix in ("gallery", "variant"):
            data.update({f"{prefix}_set-TOTAL_FORMS": 0, f"{prefix}_set-INITIAL_FORMS": 0})
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["errors"])
        self.product.refresh_from_db()

    def test_saving_an_old_product_form_keeps_units_already_sold(self):
        Product.objects.update(stock=2)  # Khách mua 8 trong 10 sản phẩm khi form đang mở.

        self.save_product(initial=10, stock=10)
        self.assertEqual(self.product.stock, 2)

        self.save_product(initial=2, stock=7)
        self.assertEqual(self.product.stock, 7)
