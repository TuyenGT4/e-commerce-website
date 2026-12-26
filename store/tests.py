import hashlib
import hmac
import json
import time
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import Mock, patch

import requests
import stripe
from django.contrib.messages import get_messages
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from blog.models import Blog
from customer.models import Address, Wishlist
from customer.models import Notifications as CustomerNotification
from ecom_web.testing import make_customer, make_order, make_product, make_vendor
from plugin.tax_calculation import tax_calculation
from store.models import Cart, Coupon, Order, Product, Review
from store.services import orders as order_service
from store.services import payments
from userauths.models import ContactMessage, Profile, User
from vendor.models import Notifications as VendorNotification


def store_url(name, *args):
    return reverse(f"store:{name}", args=args)


class StoreTestCase(TestCase):
    def setUp(self):
        self.vendor = make_vendor()
        self.customer = make_customer()
        self.other = make_customer("other@example.com")
        self.product = make_product(self.vendor)


class OrderPrivacyTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.order = make_order(self.customer, self.product, payment_status="Processing")

    def test_checkout_and_payment_status_are_owner_only(self):
        for name in ("checkout", "payment_status"):
            url = store_url(name, self.order.order_id)
            with self.subTest(name):
                self.client.logout()
                self.assertRedirects(self.client.get(url), f"{reverse('userauths:sign-in')}?next={url}")
                self.client.force_login(self.other)
                self.assertEqual(self.client.get(url).status_code, 404)
                self.client.force_login(self.customer)
                self.assertContains(self.client.get(url), "", status_code=200)

    def test_only_owner_can_apply_coupon(self):
        Coupon.objects.create(vendor=self.vendor, code="HALF", discount=50)
        url = store_url("coupon_apply", self.order.order_id)

        self.assertEqual(self.client.post(url, {"coupon_code": "HALF"}).status_code, 302)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url, {"coupon_code": "HALF"}).status_code, 404)
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, 100)

        self.client.force_login(self.customer)
        self.client.post(url, {"coupon_code": "HALF"})
        self.order.refresh_from_db()
        # $50 tiền hàng cộng 2% phí dịch vụ
        self.assertEqual(self.order.total, 51)


    def test_same_code_from_another_vendor_does_not_break_coupon(self):
        Coupon.objects.create(vendor=make_vendor("b@example.com"), code="SAME", discount=90)
        Coupon.objects.create(vendor=self.vendor, code="SAME", discount=10)
        self.client.force_login(self.customer)

        self.client.post(store_url("coupon_apply", self.order.order_id), {"coupon_code": "SAME"})

        self.order.refresh_from_db()
        self.assertEqual(self.order.sub_total, 90)

    def test_coupon_cannot_change_paid_order(self):
        Coupon.objects.create(vendor=self.vendor, code="HALF", discount=50)
        order = make_order(self.customer, self.product, payment_status="Paid")
        self.client.force_login(self.customer)

        self.client.post(store_url("coupon_apply", order.order_id), {"coupon_code": "HALF"})

        order.refresh_from_db()
        self.assertEqual(order.total, 100)


class OrderTrackerTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.item = make_order(self.customer, self.product).orderitem_set.get()
        self.detail_url = store_url("order_tracker_detail", self.item.item_id)
        self.page_url = store_url("order_tracker_page")

    def track(self, contact, item_id=None):
        return self.client.post(self.page_url, {"item_id": item_id or self.item.item_id, "contact": contact})

    def test_code_alone_reveals_nothing(self):
        self.assertRedirects(self.client.get(self.detail_url), self.page_url)

    def test_matching_email_or_phone_opens_detail(self):
        for contact in ("BUYER@example.com ", "customer@example.com", "84987654321", "+84 987-654-321"):
            with self.subTest(contact):
                self.client = Client()
                self.assertRedirects(self.track(contact), self.detail_url)

    def test_wrong_contact_and_unknown_code_give_same_answer(self):
        answers = set()
        for contact, code in (("evil@example.com", None), ("123", None), ("+", None), ("@", None),
                              ("buyer@example.com", "nope")):
            response = self.track(contact, code)
            self.assertEqual(response.status_code, 200)
            answers.add(str(list(get_messages(response.wsgi_request))[-1]))
        self.assertEqual(answers, {"No order matches these details"})
        self.assertRedirects(self.client.get(self.detail_url), self.page_url)

    def test_empty_or_short_phone_on_order_never_matches(self):
        for index, mobile in enumerate(("", "12345")):
            item = make_order(self.customer, self.product, mobile=mobile).orderitem_set.get()
            with self.subTest(index=index):
                self.assertEqual(self.track(mobile or "-", item.item_id).status_code, 200)

    def test_only_owner_sees_detail_without_contact(self):
        self.client.force_login(self.other)
        self.assertRedirects(self.client.get(self.detail_url), self.page_url)
        self.client.force_login(self.customer)
        self.assertEqual(self.client.get(self.detail_url).status_code, 200)


class PublishedOnlyTests(StoreTestCase):
    def test_drafts_are_hidden(self):
        make_product(self.vendor, name="Secret draft", status="Draft")
        make_product(self.vendor, name="Public sibling")

        self.assertNotIn("Secret draft", self.client.get(store_url("filter_products")).json()["html"])
        response = self.client.get(store_url("product_detail", self.product.slug))
        self.assertContains(response, "Public sibling")
        self.assertNotContains(response, "Secret draft")

    def test_draft_and_unknown_pages_are_404(self):
        draft = make_product(self.vendor, status="Draft")

        for url in (store_url("product_detail", draft.slug), store_url("product_detail", "nope"),
                    store_url("category", 999), "/category/abc/"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_invalid_filter_values_are_ignored(self):
        for query in ("categories[]=abc", "rating[]=abc", "display=abc", "display=-1", f"categories[]={10**30}"):
            with self.subTest(query):
                response = self.client.get(f"{store_url('filter_products')}?{query}")
                self.assertEqual(response.json()["product_count"], 1)

        response = self.client.get(f"{store_url('filter_products')}?categories[]=999")
        self.assertEqual(response.json()["product_count"], 0)

    def test_draft_blogs_are_hidden(self):
        draft = Blog.objects.create(title="Secret post", author=self.vendor, status="Draft", image="a.png")
        public = Blog.objects.create(title="Public post", author=self.vendor, image="a.png")
        comment = {"full_name": "A", "email": "a@example.com", "content": "Hi"}

        response = self.client.get(reverse("blog:blog_list"))
        self.assertContains(response, "Public post")
        self.assertNotContains(response, "Secret post")
        for name in ("blog_detail", "create_comment"):
            self.assertEqual(self.client.post(reverse(f"blog:{name}", args=[draft.slug]), comment).status_code, 404)

        self.client.post(reverse("blog:create_comment", args=[public.slug]), comment)
        self.client.post(reverse("blog:create_comment", args=[public.slug]), {**comment, "email": "bad"})
        self.assertEqual(public.comments.count(), 1)


class StoredXssTests(StoreTestCase):
    def test_description_saved_before_sanitizer_is_cleaned_on_display(self):
        # update() bỏ qua save(), giống dữ liệu đã có sẵn trong database.
        Product.objects.filter(pk=self.product.pk).update(
            description='<b>Bold</b><script>alert("pwned")</script><img src=x onerror=alert(1)>'
        )

        response = self.client.get(store_url("product_detail", self.product.slug))

        self.assertContains(response, "<b>Bold</b>")
        self.assertNotContains(response, "pwned")
        self.assertNotContains(response, "onerror")

    def test_blog_content_is_cleaned_on_display(self):
        blog = Blog.objects.create(
            title="Post", author=self.vendor, image="a.png", content='<b>Bold</b><img src=x onerror="pwned()">'
        )

        for url in (reverse("blog:blog_list"), reverse("blog:blog_detail", args=[blog.slug])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "Bold")
                self.assertNotContains(response, "pwned")


class CartTests(StoreTestCase):
    def add(self, client=None, **overrides):
        return (client or self.client).post(
            store_url("add_to_cart"), {"id": self.product.id, "qty": 2, **overrides}
        )

    def update(self, item, qty, client=None):
        return (client or self.client).post(store_url("update_cart_item"), {"item_id": item.id, "qty": qty})

    def test_get_returns_405(self):
        for name in ("add_to_cart", "update_cart_item", "delete_cart_item", "create_order"):
            with self.subTest(name):
                self.assertEqual(self.client.get(store_url(name)).status_code, 405)

    def test_invalid_quantity_is_rejected(self):
        for qty in ("0", "-2", "abc", "1.5", "", 10**30):
            with self.subTest(qty):
                self.assertEqual(self.add(qty=qty).status_code, 400)
        self.assertEqual(self.add(qty=11).status_code, 409)
        self.assertEqual(self.add(id=10**30).status_code, 400)
        self.assertEqual(self.add(id=999).status_code, 404)
        self.assertFalse(Cart.objects.exists())

    def test_cart_id_is_generated_by_server(self):
        self.add(cart_id="1234567890")

        cart_id = Cart.objects.get().cart_id
        self.assertEqual(cart_id, self.client.session["cart_id"])
        self.assertGreaterEqual(len(cart_id), 32)

    def test_variants_are_separate_lines(self):
        for size in ("S", "M", "M"):
            self.add(size=size, color="Red")

        self.assertEqual(sorted(Cart.objects.values_list("size", "qty")), [("M", 2), ("S", 2)])

    def test_stock_limit_counts_every_variant(self):
        self.assertEqual(self.add(size="S", qty=6).status_code, 200)
        self.assertEqual(self.add(size="M", qty=5).status_code, 409)
        self.assertEqual(self.add(size="M", qty=4).status_code, 200)

    def test_changing_quantity_keeps_variant(self):
        self.add(size="M", color="Red")
        item = Cart.objects.get()

        response = self.update(item, 3)

        self.assertEqual(response.json()["item_sub_total"], "300.00")
        item.refresh_from_db()
        self.assertEqual((item.qty, item.size, item.color), (3, "M", "Red"))
        for qty, status in (("0", 400), ("-1", 400), ("abc", 400), ("11", 409)):
            with self.subTest(qty):
                self.assertEqual(self.update(item, qty).status_code, status)
        item.refresh_from_db()
        self.assertEqual(item.qty, 3)

    def test_other_session_cannot_change_or_delete_item(self):
        self.add()
        item = Cart.objects.get()
        stranger = Client()
        self.add(client=stranger, size="S")

        for client in (Client(), stranger):
            self.assertEqual(self.update(item, 1, client).status_code, 404)
            self.assertEqual(client.post(store_url("delete_cart_item"), {"item_id": item.id}).status_code, 404)
        self.assertEqual(self.client.post(store_url("delete_cart_item"), {"item_id": item.id}).status_code, 200)
        self.assertFalse(Cart.objects.filter(pk=item.pk).exists())

    def test_cart_page_shows_current_price(self):
        self.add()
        Product.objects.filter(pk=self.product.pk).update(price=250)

        self.assertContains(self.client.get(store_url("cart")), "500.00")

    def test_empty_cart_redirects(self):
        self.assertRedirects(self.client.get(store_url("cart")), store_url("index"))

    def test_database_rejects_invalid_cart_rows(self):
        row = {"product": self.product, "cart_id": "x"}
        Cart.objects.create(**row)
        for label, fields in {"duplicate": {}, "zero qty": {"qty": 0, "size": "S"}}.items():
            with self.subTest(label), self.assertRaises(IntegrityError), transaction.atomic():
                Cart.objects.create(**row, **fields)


class CheckoutTestCase(StoreTestCase):
    """Khách mua 2 sản phẩm giá $100, ship $5, giao tới United States (thuế 7%)."""

    # 200 + 10 ship + 14 thuế = 224, phí dịch vụ 2% = 4.48
    TOTAL = Decimal("228.48")

    def setUp(self):
        super().setUp()
        self.address = Address.objects.create(
            user=self.customer, full_name="Jane Buyer", email="jane@example.com", mobile="0987654321",
            country="United States", state="TX", city="Austin", address="1 Main St", zip_code="73301",
        )
        self.client.force_login(self.customer)

    def fill_cart(self, qty=2, product=None):
        response = self.client.post(
            store_url("add_to_cart"), {"id": (product or self.product).id, "qty": qty, "size": "M", "color": "Red"}
        )
        self.assertEqual(response.status_code, 200)

    def submit(self, key="key-1", **overrides):
        return self.client.post(
            store_url("create_order"), {"address": self.address.id, "idempotency_key": key, **overrides}
        )

    def place_order(self, **kwargs):
        self.fill_cart(**kwargs)
        self.submit(key=f"key-{Order.objects.count()}")
        return Order.objects.latest("id")

    def assert_stock(self, expected, product=None):
        product = product or self.product
        product.refresh_from_db()
        self.assertEqual(product.stock, expected)

    def assert_status(self, order, expected):
        order.refresh_from_db()
        self.assertEqual(order.payment_status, expected)


class CreateOrderTests(CheckoutTestCase):
    def test_order_has_exact_amounts_and_snapshots(self):
        self.fill_cart()

        response = self.submit()

        order = Order.objects.get()
        item = order.orderitem_set.get()
        self.assertRedirects(response, store_url("checkout", order.order_id))
        self.assertEqual(
            (order.sub_total, order.shipping, order.tax, order.service_fee, order.total, order.initial_total),
            (200, 10, 14, Decimal("4.48"), self.TOTAL, self.TOTAL),
        )
        self.assertEqual(
            (order.full_name, order.email, order.country, order.town_city, order.address, order.zip_code),
            ("Jane Buyer", "jane@example.com", "United States", "Austin", "1 Main St", "73301"),
        )
        self.assertEqual(
            (item.product_title, item.product_sku, item.qty, item.size, item.color),
            ("Phone", self.product.sku, 2, "M", "Red"),
        )
        self.assertEqual(list(order.vendors.all()), [self.vendor])
        self.assertRegex(order.order_id, r"^[A-Z0-9]{20}$")
        self.assert_stock(8)
        self.assertFalse(Cart.objects.exists())

    def test_login_and_own_address_are_required(self):
        self.fill_cart()
        stranger = Address.objects.create(user=self.other, full_name="X", country="India")

        self.assertRedirects(self.submit(address=stranger.id), store_url("cart"))
        self.assertRedirects(self.submit(address="abc"), store_url("cart"))
        self.client.logout()
        self.assertEqual(self.submit().status_code, 302)
        self.assertFalse(Order.objects.exists())

    def test_double_submit_creates_one_order(self):
        self.fill_cart()

        first, second = self.submit(), self.submit()

        self.assertEqual(first.url, second.url)
        self.assertEqual(Order.objects.count(), 1)
        self.assert_stock(8)

    def test_parallel_submit_with_same_key_returns_first_order(self):
        order = self.place_order()
        self.fill_cart()
        cart_id = self.client.session["cart_id"]

        # Request thứ hai đã qua bước kiểm tra khóa trước khi đơn đầu được lưu.
        with patch.object(order_service, "_find_by_key", side_effect=[None, None, order]):
            result = order_service.create_order(
                customer=self.customer, cart_id=cart_id, address=self.address, idempotency_key=order.idempotency_key
            )

        self.assertEqual(result, order)
        self.assertEqual(Order.objects.count(), 1)
        self.assert_stock(8)

    def test_key_of_another_customer_does_not_reveal_order(self):
        self.place_order()
        self.client.force_login(self.other)

        self.assertIsNone(order_service._find_by_key(self.other, "key-0"))
        self.assertRedirects(
            self.submit(key="key-0", address=Address.objects.create(user=self.other, country="India").id),
            store_url("cart"), fetch_redirect_response=False,
        )

    def test_latest_price_is_used(self):
        self.fill_cart()
        Product.objects.filter(pk=self.product.pk).update(price=500, shipping=0)

        self.submit()

        self.assertEqual(Order.objects.get().sub_total, 1000)
        self.assertEqual(Order.objects.get().shipping, 0)

    def test_unavailable_products_cannot_be_ordered(self):
        self.fill_cart()
        for change in ({"stock": 1}, {"stock": 10, "status": "Disabled"}, {"status": "Draft"}):
            with self.subTest(change):
                Product.objects.filter(pk=self.product.pk).update(**change)
                self.assertRedirects(self.submit(), store_url("cart"))
        self.assertFalse(Order.objects.exists())
        self.assertEqual(Cart.objects.count(), 1)

    def test_failure_on_second_product_changes_nothing(self):
        second = make_product(self.vendor, name="Case")
        self.fill_cart()
        self.fill_cart(product=second)
        Product.objects.filter(pk=second.pk).update(stock=0)

        self.submit()

        self.assertFalse(Order.objects.exists())
        self.assert_stock(10)

    def test_empty_cart_does_not_crash(self):
        self.assertRedirects(self.submit(), store_url("cart"), fetch_redirect_response=False)
        self.assertFalse(Order.objects.exists())

    def test_unknown_country_must_be_fixed_first(self):
        self.fill_cart()
        Address.objects.filter(pk=self.address.pk).update(country="Neverland")

        self.submit()

        self.assertFalse(Order.objects.exists())

    def test_snapshot_survives_address_changes(self):
        order = self.place_order()
        self.address.full_name = "Someone Else"
        self.address.save()
        self.address.delete()

        order.refresh_from_db()
        self.assertEqual(order.full_name, "Jane Buyer")
        self.assertContains(self.client.get(reverse("customer:order_detail", args=[order.order_id])), "1 Main St")

    def test_ordered_product_is_disabled_instead_of_deleted(self):
        order = self.place_order()
        self.client.force_login(self.vendor)

        response = self.client.post(reverse("vendor:delete_product", args=[self.product.id]))

        self.assertRedirects(response, reverse("vendor:products"))
        self.product.refresh_from_db()
        self.assertEqual(self.product.status, "Disabled")
        self.assertEqual(order.orderitem_set.count(), 1)


class StaleCheckoutTests(CheckoutTestCase):
    def test_old_cart_page_does_not_silently_return_another_order(self):
        order = self.place_order()
        other_address = Address.objects.create(user=self.customer, full_name="New", country="India")

        self.assertRedirects(
            self.submit(key="key-0", address=other_address.id), store_url("cart"), fetch_redirect_response=False
        )
        self.client.post(store_url("restore_cart", order.order_id))
        self.assertRedirects(self.submit(key="key-0"), store_url("cart"), fetch_redirect_response=False)
        self.assertEqual(Order.objects.count(), 1)

    def test_cart_page_is_never_cached(self):
        self.fill_cart()

        self.assertIn("no-store", self.client.get(store_url("cart"))["Cache-Control"])


class VendorStockTests(CheckoutTestCase):
    def edit_stock(self, initial, stock):
        self.client.force_login(self.vendor)
        url = reverse("vendor:update_product", args=[self.product.id])
        data = {"name": "Phone", "price": 100, "shipping": 5, "stock": stock, "initial_stock": initial}
        self.assertEqual(self.client.post(url, data).status_code, 302)

    def test_saving_an_old_form_keeps_units_already_sold(self):
        self.place_order(qty=8)

        self.edit_stock(initial=10, stock=10)
        self.assert_stock(2)
        self.edit_stock(initial=2, stock=7)
        self.assert_stock(7)

    def test_admin_blank_amounts_and_duplicate_coupon_are_form_errors(self):
        self.product.price = None
        self.product.full_clean(exclude=["description"])
        self.assertEqual(self.product.price, 0)
        Coupon.objects.create(vendor=self.vendor, code="TEN", discount=10)
        with self.assertRaises(ValidationError):
            Coupon(vendor=self.vendor, code=" ten", discount=10).full_clean()


class UnpaidOrderLimitTests(CheckoutTestCase):
    def test_fourth_unpaid_order_is_rejected(self):
        orders = [self.place_order(qty=1) for _ in range(3)]
        self.fill_cart(qty=1)

        response = self.submit(key="fourth")

        self.assertRedirects(response, store_url("cart"), fetch_redirect_response=False)
        self.assertIn("3 unpaid orders", str(list(get_messages(response.wsgi_request))[-1]))
        self.assertEqual(Order.objects.count(), 3)
        self.assertEqual(Cart.objects.count(), 1)
        self.assert_stock(7)
        for name in ("customer:orders", "customer:dashboard"):
            self.assertContains(self.client.get(reverse(name)), store_url("checkout", orders[0].order_id))

        Order.objects.filter(pk=orders[0].pk).update(payment_status="Paid")
        self.submit(key="fourth")
        self.assertEqual(Order.objects.count(), 4)

    def test_double_submit_of_last_allowed_order_still_works(self):
        for _ in range(2):
            self.place_order(qty=1)
        self.fill_cart(qty=1)

        first, second = self.submit(key="third"), self.submit(key="third")

        self.assertEqual(first.url, second.url)
        self.assertEqual(Order.objects.count(), 3)

    @override_settings(MAX_UNPAID_ORDERS_PER_USER=1)
    def test_limit_is_configurable_and_per_account(self):
        self.place_order(qty=1)
        self.fill_cart(qty=1)
        self.submit(key="again")
        self.assertEqual(Order.objects.count(), 1)

        self.client.force_login(self.other)
        address = Address.objects.create(user=self.other, full_name="X", country="India")
        self.fill_cart(qty=1)
        self.submit(key="other", address=address.id)
        self.assertEqual(Order.objects.count(), 2)


class RestoreCartTests(CheckoutTestCase):
    def restore(self, order):
        return self.client.post(store_url("restore_cart", order.order_id))

    def test_unpaid_order_goes_back_to_cart_once(self):
        order = self.place_order()

        self.assertRedirects(self.restore(order), store_url("cart"))
        self.assert_status(order, "Failed")
        self.assert_stock(10)
        self.assertEqual(Cart.objects.values_list("qty", "size", "color").get(), (2, "M", "Red"))

        self.assertRedirects(self.restore(order), store_url("payment_status", order.order_id))
        self.assert_stock(10)
        self.assertEqual(Cart.objects.count(), 1)

    def test_paid_order_and_other_customers_order_are_rejected(self):
        order = self.place_order()
        self.client.force_login(self.other)
        self.assertEqual(self.restore(order).status_code, 404)

        Order.objects.filter(pk=order.pk).update(payment_status="Paid")
        self.client.force_login(self.customer)
        self.restore(order)
        self.assert_status(order, "Paid")
        self.assert_stock(8)

    def test_sold_out_items_are_skipped(self):
        order = self.place_order()
        Product.objects.filter(pk=self.product.pk).update(status="Disabled")

        self.restore(order)

        self.assertFalse(Cart.objects.exists())


class CouponTests(CheckoutTestCase):
    def setUp(self):
        super().setUp()
        self.order = self.place_order()

    def make_coupon(self, code="HALF", **fields):
        return Coupon.objects.create(vendor=self.vendor, code=code, **{"discount": 50, **fields})

    def apply(self, code="HALF", order=None):
        response = self.client.post(
            store_url("coupon_apply", (order or self.order).order_id), {"coupon_code": code}
        )
        self.order.refresh_from_db()
        return response

    def test_discount_excludes_shipping_and_recalculates_everything(self):
        coupon = self.make_coupon()

        self.apply(" half ")

        # 100 + 10 ship + 7 thuế = 117, phí 2% = 2.34
        order = self.order
        self.assertEqual(
            (order.sub_total, order.shipping, order.tax, order.service_fee, order.total, order.saved),
            (100, 10, 7, Decimal("2.34"), Decimal("119.34"), 100),
        )
        self.assertEqual(order.initial_total, self.TOTAL)
        coupon.refresh_from_db()
        self.assertEqual(coupon.used_count, 1)

    def test_unusable_coupons_are_rejected(self):
        now = timezone.now()
        cases = {
            "EXPIRED": {"valid_to": now - timedelta(minutes=1)},
            "FUTURE": {"valid_from": now + timedelta(days=1)},
            "INACTIVE": {"is_active": False},
            "USEDUP": {"max_uses": 3, "used_count": 3},
        }
        for code, fields in cases.items():
            self.make_coupon(code, **fields)
        for code in [*cases, "UNKNOWN", ""]:
            with self.subTest(code):
                self.apply(code)
                self.assertEqual(self.order.total, self.TOTAL)

    def test_same_coupon_applies_once(self):
        self.make_coupon()
        self.apply()
        self.apply()

        self.assertEqual(self.order.sub_total, 100)
        self.assertEqual(Coupon.objects.get().used_count, 1)

    def test_full_discount_never_goes_negative(self):
        self.make_coupon("ALL", discount=100)

        self.apply("ALL")

        self.assertEqual(self.order.sub_total, 0)
        self.assertEqual(self.order.total, Decimal("10.20"))  # chỉ còn phí ship và 2%

    def test_second_coupon_of_same_vendor_is_rejected(self):
        self.make_coupon()
        second = self.make_coupon("MORE", discount=10)
        self.apply()

        response = self.apply("MORE")

        self.assertEqual(self.order.sub_total, 100)
        self.assertIn(
            "one coupon per seller", " ".join(str(m) for m in get_messages(response.wsgi_request))
        )
        second.refresh_from_db()
        self.assertEqual(second.used_count, 0)

    def test_each_vendor_may_give_one_coupon(self):
        vendor = make_vendor("b@example.com")
        product = make_product(vendor, name="Other", price=1000, shipping=0)
        self.fill_cart(qty=1)
        self.fill_cart(qty=1, product=product)
        self.submit(key="two-vendors")
        order = Order.objects.latest("id")
        self.make_coupon()
        Coupon.objects.create(vendor=vendor, code="OTHER", discount=10)

        self.apply(order=order)
        self.apply("OTHER", order=order)

        order.refresh_from_db()
        self.assertEqual((order.sub_total, order.saved), (950, 150))

    def test_paid_order_and_other_customer_are_rejected(self):
        self.make_coupon()
        self.client.force_login(self.other)
        self.assertEqual(self.apply().status_code, 404)

        self.client.force_login(self.customer)
        for status in ("Paid", "Failed"):
            Order.objects.filter(pk=self.order.pk).update(payment_status=status)
            self.apply()
            self.assertEqual(self.order.total, self.TOTAL)

    def test_only_items_of_coupon_vendor_are_discounted(self):
        product = make_product(make_vendor("b@example.com"), name="Other", price=1000, shipping=0)
        self.fill_cart(qty=1)
        self.fill_cart(qty=1, product=product)
        self.submit(key="two-vendors")
        order = Order.objects.latest("id")
        self.make_coupon()

        self.apply(order=order)

        order.refresh_from_db()
        self.assertEqual((order.sub_total, order.saved), (1050, 50))

    def test_database_rejects_invalid_coupons(self):
        self.make_coupon("TEN")
        for code, discount in (("A", 0), ("B", 150), ("ten ", 10)):
            with self.subTest(code), self.assertRaises(IntegrityError), transaction.atomic():
                self.make_coupon(code, discount=discount)

    def test_vendor_form_reports_duplicate_code_and_bad_dates(self):
        self.make_coupon()
        self.client.force_login(self.vendor)
        url = reverse("vendor:create_coupon")

        for data in ({"code": "half", "discount": 10},
                     {"code": "NEW", "discount": 10, "valid_from": "2030-01-02T00:00", "valid_to": "2030-01-01T00:00"}):
            with self.subTest(data):
                self.assertEqual(self.client.post(url, data).status_code, 302)
                self.assertEqual(Coupon.objects.count(), 1)

        self.client.post(url, {"code": "new", "discount": 10, "max_uses": 5})
        coupon = Coupon.objects.get(code="NEW")
        self.assertTrue(coupon.is_active)
        self.client.post(reverse("vendor:update_coupon", args=[coupon.id]), {"code": "NEW"})
        coupon.refresh_from_db()
        self.assertFalse(coupon.is_active)
        self.assertContains(self.client.get(reverse("vendor:coupons")), "HALF")


class InventoryTests(CheckoutTestCase):
    def test_release_runs_only_once(self):
        order = self.place_order()
        stale = Order.objects.get(pk=order.pk)

        self.assertTrue(order_service.release_order_inventory(order))
        self.assertFalse(order_service.release_order_inventory(order))
        self.assertFalse(order_service.release_order_inventory(stale))
        self.assert_stock(10)

    def test_failed_order_gives_back_coupon_use(self):
        order = self.place_order()
        coupon = Coupon.objects.create(vendor=self.vendor, code="HALF", discount=50, max_uses=1)
        self.client.post(store_url("coupon_apply", order.order_id), {"coupon_code": "HALF"})

        self.assertTrue(order_service.fail_order(order.pk))
        self.assertFalse(order_service.fail_order(order.pk))

        coupon.refresh_from_db()
        self.assertEqual(coupon.used_count, 0)

    def test_command_expires_only_overdue_unpaid_orders(self):
        overdue, paid, recent = (self.place_order(qty=1) for _ in range(3))
        old = timezone.now() - timedelta(hours=3)
        Order.objects.filter(pk__in=[overdue.pk, paid.pk]).update(date=old)
        Order.objects.filter(pk=paid.pk).update(payment_status="Paid")

        call_command("expire_unpaid_orders", stdout=StringIO())

        for order, status in ((overdue, "Failed"), (paid, "Paid"), (recent, "Processing")):
            self.assert_status(order, status)
        self.assert_stock(8)

    def test_command_keeps_order_when_stripe_payment_is_complete(self):
        order = self.place_order()
        Order.objects.filter(pk=order.pk).update(
            date=timezone.now() - timedelta(hours=3), stripe_session_id="cs_1"
        )
        error = stripe.error.InvalidRequestError("complete", None)
        with patch("stripe.checkout.Session.expire", side_effect=error), \
                patch("stripe.checkout.Session.retrieve", return_value={"status": "complete"}):
            call_command("expire_unpaid_orders", stdout=StringIO())

        self.assert_status(order, "Processing")
        self.assertEqual(order.stripe_session_id, "cs_1")


class PaymentAccessTests(CheckoutTestCase):
    def test_payment_endpoints_need_login_ownership_and_post(self):
        order = self.place_order()
        names = ("stripe_payment", "stripe_payment_verify", "paypal_create_order", "paypal_capture_order")
        with patch("requests.request") as http, patch("stripe.checkout.Session.create") as create, \
                patch("stripe.checkout.Session.retrieve") as retrieve:
            for name in names:
                url = store_url(name, order.order_id)
                send = self.client.get if name == "stripe_payment_verify" else self.client.post
                with self.subTest(name):
                    self.client.logout()
                    self.assertRedirects(send(url), f"{reverse('userauths:sign-in')}?next={url}")
                    self.client.force_login(self.other)
                    self.assertEqual(send(url).status_code, 404)
                    self.client.force_login(self.customer)
                    self.assertEqual(send(store_url(name, "NOPE")).status_code, 404)
                    if name != "stripe_payment_verify":
                        self.assertEqual(self.client.get(url).status_code, 405)
            for mock in (http, create, retrieve):
                mock.assert_not_called()

    def test_totals_below_minimum_never_reach_the_gateways(self):
        order = self.place_order()
        for total in ("0.49", "0.00"):
            Order.objects.filter(pk=order.pk).update(total=Decimal(total))
            for name in ("stripe_payment", "paypal_create_order"):
                with self.subTest(name=name, total=total), patch("requests.request") as http, \
                        patch("stripe.checkout.Session.create") as create:
                    response = self.client.post(store_url(name, order.order_id))

                    self.assertEqual(response.status_code, 400)
                    self.assertIn("at least $0.50", response.json()["error"])
                    http.assert_not_called()
                    create.assert_not_called()

        Order.objects.filter(pk=order.pk).update(total=Decimal("0.50"))
        with patch("stripe.checkout.Session.create", return_value={"id": "cs_1", "url": "x"}):
            self.assertEqual(self.client.post(store_url("stripe_payment", order.order_id)).status_code, 200)

    def test_payment_endpoints_need_csrf_token(self):
        order = self.place_order()
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.customer)

        for name in ("stripe_payment", "paypal_create_order", "paypal_capture_order"):
            with self.subTest(name):
                self.assertEqual(client.post(store_url(name, order.order_id)).status_code, 403)

    def test_paid_order_cannot_be_paid_again(self):
        order = self.place_order()
        Order.objects.filter(pk=order.pk).update(payment_status="Paid")

        for name in ("stripe_payment", "paypal_create_order"):
            self.assertEqual(self.client.post(store_url(name, order.order_id)).status_code, 400)


class PaymentStatusPageTests(CheckoutTestCase):
    def test_page_ignores_url_and_reads_database(self):
        order = self.place_order()
        url = store_url("payment_status", order.order_id)

        response = self.client.get(url, {"payment_status": "paid"})
        self.assertNotContains(response, "Order Completed!")
        self.assertContains(response, "Payment Pending")

        Order.objects.filter(pk=order.pk).update(payment_status="Paid")
        for _ in range(2):
            self.assertContains(self.client.get(url, {"payment_status": "failed"}), "Order Completed!")
        self.assertRedirects(self.client.get(store_url("stripe_payment_verify", order.order_id)), url)
        self.assertRedirects(self.client.get(store_url("checkout", order.order_id)), url)

        Order.objects.filter(pk=order.pk).update(payment_status="Failed")
        self.assertContains(self.client.get(url), "Order Payment Failed!")


class StripeTests(CheckoutTestCase):
    def setUp(self):
        super().setUp()
        self.order = self.place_order()

    def session(self, order=None, **overrides):
        order = order or self.order
        return {
            "id": "cs_test_1", "object": "checkout.session", "payment_status": "paid", "currency": "usd",
            "amount_total": 22848, "metadata": {"order_id": order.order_id}, **overrides,
        }

    def send_event(self, event_type, data, secret="whsec_test_dummy", timestamp=None):
        payload = json.dumps({"id": "evt_1", "object": "event", "type": event_type, "data": {"object": data}})
        timestamp = timestamp or int(time.time())
        signature = hmac.new(secret.encode(), f"{timestamp}.{payload}".encode(), hashlib.sha256).hexdigest()
        # Webhook đến từ Stripe: không có phiên đăng nhập và không có CSRF token.
        return Client(enforce_csrf_checks=True).post(
            store_url("stripe_webhook"), payload, content_type="application/json",
            headers={"Stripe-Signature": f"t={timestamp},v1={signature}"},
        )

    def verify(self, session, order=None):
        with patch("stripe.checkout.Session.retrieve", return_value=session):
            return self.client.get(
                store_url("stripe_payment_verify", (order or self.order).order_id), {"session_id": session["id"]}
            )

    def start_payment(self, session_id="cs_test_1"):
        result = {"id": session_id, "url": f"https://checkout.stripe.com/{session_id}"}
        with patch("stripe.checkout.Session.create", return_value=result) as create:
            response = self.client.post(store_url("stripe_payment", self.order.order_id))
        return response, create

    def test_session_is_created_from_database_values(self):
        response, create = self.start_payment()

        self.assertEqual(response.json()["url"], "https://checkout.stripe.com/cs_test_1")
        params = create.call_args.kwargs
        price = params["line_items"][0]["price_data"]
        self.assertEqual((price["unit_amount"], price["currency"]), (22848, "usd"))
        self.assertIn(self.order.order_id, price["product_data"]["name"])
        self.assertNotIn("Jane", str(price))
        self.assertEqual(params["client_reference_id"], self.order.order_id)
        self.assertEqual(
            params["metadata"], {"order_id": self.order.order_id, "customer_id": str(self.customer.id)}
        )
        self.assertEqual(params["payment_intent_data"]["metadata"]["order_id"], self.order.order_id)

    def test_new_session_replaces_and_expires_old_one(self):
        self.start_payment("cs_old")
        with patch("stripe.checkout.Session.expire") as expire:
            self.start_payment("cs_new")
        expire.assert_called_once_with("cs_old")

        self.send_event("checkout.session.expired", self.session(id="cs_old", payment_status="unpaid"))
        self.assert_status(self.order, "Processing")
        self.assertEqual(self.order.stripe_session_id, "cs_new")

    def test_session_created_in_parallel_is_expired(self):
        def create(**kwargs):
            Order.objects.filter(pk=self.order.pk).update(stripe_session_id="cs_first")
            return {"id": "cs_second", "url": "x"}

        with patch("stripe.checkout.Session.create", side_effect=create), \
                patch("stripe.checkout.Session.expire") as expire:
            response = self.client.post(store_url("stripe_payment", self.order.order_id))

        self.assertEqual(response.status_code, 400)
        expire.assert_called_once_with("cs_second")

    def test_coupon_closes_open_session(self):
        Coupon.objects.create(vendor=self.vendor, code="HALF", discount=50)
        self.start_payment()
        url = store_url("coupon_apply", self.order.order_id)

        # Khách đã trả tiền ở tab khác: không được đổi tổng tiền nữa.
        error = stripe.error.InvalidRequestError("complete", None)
        with patch("stripe.checkout.Session.expire", side_effect=error), \
                patch("stripe.checkout.Session.retrieve", return_value={"status": "complete"}):
            self.client.post(url, {"coupon_code": "HALF"})
        self.order.refresh_from_db()
        self.assertEqual((self.order.total, self.order.stripe_session_id), (self.TOTAL, "cs_test_1"))

        with patch("stripe.checkout.Session.expire"):
            self.client.post(url, {"coupon_code": "HALF"})
        self.order.refresh_from_db()
        self.assertEqual((self.order.sub_total, self.order.stripe_session_id), (100, None))

    def test_stripe_outage_returns_502(self):
        with patch("stripe.checkout.Session.create", side_effect=stripe.error.APIConnectionError("down")):
            response = self.client.post(store_url("stripe_payment", self.order.order_id))
        self.assertEqual(response.status_code, 502)

        with patch("stripe.checkout.Session.retrieve", side_effect=stripe.error.APIConnectionError("down")):
            response = self.client.get(
                store_url("stripe_payment_verify", self.order.order_id), {"session_id": "cs_1"}
            )
        self.assertRedirects(response, store_url("payment_status", self.order.order_id))
        self.assert_status(self.order, "Processing")

    def test_declined_card_only_logs_a_warning(self):
        self.start_payment()
        event = {
            "id": "pi_1", "metadata": {"order_id": self.order.order_id},
            "last_payment_error": {"message": "card 4000 declined for jane@example.com"},
        }

        with patch("stripe.checkout.Session.expire") as expire, \
                self.assertLogs("store.services.payments", "WARNING") as logs:
            self.assertEqual(self.send_event("payment_intent.payment_failed", event).status_code, 200)

        expire.assert_not_called()
        self.assertEqual(len(logs.output), 1)
        self.assertIn(self.order.order_id, logs.output[0])
        self.assertNotIn("jane@example.com", logs.output[0])
        self.assert_status(self.order, "Processing")
        self.assertEqual(self.order.stripe_session_id, "cs_test_1")
        self.assert_stock(8)

    def test_retry_with_another_card_succeeds(self):
        self.start_payment()
        self.send_event("payment_intent.payment_failed", {"metadata": {"order_id": self.order.order_id}})

        self.send_event("checkout.session.completed", self.session())

        self.assert_status(self.order, "Paid")
        self.assert_stock(8)

    def test_command_waits_for_open_session(self):
        Order.objects.filter(pk=self.order.pk).update(
            date=timezone.now() - timedelta(hours=3), stripe_session_id="cs_1"
        )
        session = {"status": "open", "expires_at": time.time() + 600}

        with patch("stripe.checkout.Session.retrieve", return_value=session):
            call_command("expire_unpaid_orders", stdout=StringIO())

        self.assert_status(self.order, "Processing")

    def test_webhook_with_bad_signature_is_rejected(self):
        event = ("checkout.session.completed", self.session())

        self.assertEqual(self.send_event(*event, secret="wrong").status_code, 400)
        self.assertEqual(self.send_event(*event, timestamp=int(time.time()) - 3600).status_code, 400)
        response = self.client.post(store_url("stripe_webhook"), "{}", content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get(store_url("stripe_webhook")).status_code, 405)
        self.assert_status(self.order, "Processing")

    @override_settings(STRIPE_WEBHOOK_SECRET="")
    def test_webhook_without_configured_secret_rejects_everything(self):
        response = self.send_event("checkout.session.completed", self.session(), secret="")

        self.assertEqual(response.status_code, 503)
        self.assert_status(self.order, "Processing")

    def test_webhook_marks_paid_once(self):
        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(2):
                self.assertEqual(
                    self.send_event("checkout.session.completed", self.session()).status_code, 200
                )

        self.assert_status(self.order, "Paid")
        self.assertEqual((self.order.payment_method, self.order.payment_id), ("Stripe", "cs_test_1"))
        self.assertEqual(CustomerNotification.objects.filter(user=self.customer).count(), 1)
        self.assertEqual(VendorNotification.objects.filter(user=self.vendor).count(), 1)
        self.assertEqual([message.to for message in mail.outbox], [["jane@example.com"], [self.vendor.email]])
        for message in mail.outbox:
            self.assertIn("Phone", message.body)
            self.assertIn(self.order.order_id, message.alternatives[0][0])
        self.assert_stock(8)

    def test_webhook_ignores_payments_that_do_not_match(self):
        cases = {
            "amount": {"amount_total": 1}, "currency": {"currency": "vnd"}, "unpaid": {"payment_status": "unpaid"},
            "no metadata": {"metadata": {}}, "unknown order": {"metadata": {"order_id": "NOPE"}},
        }
        for label, overrides in cases.items():
            with self.subTest(label):
                self.assertEqual(
                    self.send_event("checkout.session.completed", self.session(**overrides)).status_code, 200
                )
                self.assert_status(self.order, "Processing")

    def test_session_of_one_order_cannot_pay_another(self):
        other_order = self.place_order()
        self.verify(self.session())
        self.assert_status(self.order, "Paid")

        # Dùng lại URL với session của đơn A
        self.verify(self.session(), order=other_order)
        self.assert_status(other_order, "Processing")
        # Metadata trỏ tới đơn B nhưng session đã trả cho đơn A
        self.verify(self.session(order=other_order), order=other_order)
        self.assert_status(other_order, "Processing")

    def test_verify_checks_amount_and_shows_success(self):
        self.verify(self.session(amount_total=1))
        self.assert_status(self.order, "Processing")

        response = self.verify(self.session())
        self.assertRedirects(response, store_url("payment_status", self.order.order_id))
        self.assertContains(self.client.get(response.url), "Order Completed!")

    def test_expired_session_releases_stock_once(self):
        Order.objects.filter(pk=self.order.pk).update(stripe_session_id="cs_test_1")
        expired = self.session(payment_status="unpaid")

        for _ in range(2):
            self.send_event("checkout.session.expired", expired)

        self.assert_status(self.order, "Failed")
        self.assert_stock(10)

    def test_late_payment_on_failed_order_takes_stock_again(self):
        order_service.fail_order(self.order.pk)
        self.assert_stock(10)

        self.send_event("checkout.session.completed", self.session())

        self.assert_status(self.order, "Paid")
        self.assert_stock(8)

    def test_late_payment_without_stock_is_recorded_and_flagged(self):
        order_service.fail_order(self.order.pk)
        Product.objects.filter(pk=self.product.pk).update(stock=1)

        with self.assertLogs("store.services.payments", "ERROR"):
            self.send_event("checkout.session.completed", self.session())

        self.assert_status(self.order, "Paid")
        self.assertFalse(self.order.inventory_reserved)
        self.assert_stock(1)

    def test_second_payment_for_paid_order_is_logged(self):
        self.send_event("checkout.session.completed", self.session())

        with self.assertLogs("store.services.payments", "ERROR"):
            self.send_event("checkout.session.completed", self.session(id="cs_test_2"))

        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_id, "cs_test_1")

    def test_email_failure_does_not_break_payment(self):
        with patch("store.services.notifications.EmailMultiAlternatives.send", side_effect=OSError), \
                self.assertLogs("store.services.notifications", "ERROR"), \
                self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.send_event("checkout.session.completed", self.session()).status_code, 200)
        self.assert_status(self.order, "Paid")


class PayPalTests(CheckoutTestCase):
    PAYPAL_ID = "5O190127TN364715T"

    def setUp(self):
        super().setUp()
        # Đơn $339.66 trong báo cáo audit: 3 x $109, ship $2 mỗi món, không thuế, phí 2%.
        self.address.country = "Vietnam"
        self.address.save()
        self.product = make_product(self.vendor, name="Tablet", price=109, shipping=2)
        self.order = self.place_order(qty=3)
        self.assertEqual(self.order.total, Decimal("339.66"))
        self.calls = []

    def capture_body(self, value="339.66", currency="USD", custom_id=None, status="COMPLETED", capture_id="CAP1"):
        capture = {
            "id": capture_id, "status": status, "custom_id": custom_id or self.order.order_id,
            "amount": {"value": value, "currency_code": currency},
        }
        return {"id": self.PAYPAL_ID, "status": "COMPLETED", "purchase_units": [{"payments": {"captures": [capture]}}]}

    def fake_paypal(self, **responses):
        """responses: capture, order, verify = (status, body)"""
        def request(method, url, **kwargs):
            self.calls.append((method, url, kwargs))
            path = url.removeprefix("https://api-m.sandbox.paypal.com")
            if path == "/v1/oauth2/token":
                status, body = responses.get("token", (200, {"access_token": "T"}))
            elif path == "/v2/checkout/orders":
                status, body = responses.get("create", (201, {"id": self.PAYPAL_ID}))
            elif path.endswith("/capture"):
                status, body = responses["capture"]
            elif path == "/v1/notifications/verify-webhook-signature":
                status, body = responses["verify"]
            else:
                status, body = responses["order"]
            return Mock(status_code=status, json=Mock(return_value=body))
        return patch("requests.request", side_effect=request)

    def create(self):
        with self.fake_paypal():
            return self.client.post(store_url("paypal_create_order", self.order.order_id))

    def capture(self, paypal_order_id=PAYPAL_ID, **responses):
        with self.fake_paypal(**responses):
            return self.client.post(
                store_url("paypal_capture_order", self.order.order_id), {"paypal_order_id": paypal_order_id}
            )

    def send_event(self, event, verified=True, headers=None, **responses):
        signature = {header: "x" for header in payments.PAYPAL_SIGNATURE_HEADERS.values()}
        verify = (200, {"verification_status": "SUCCESS" if verified else "FAILURE"})
        with self.fake_paypal(verify=verify, **responses):
            return Client(enforce_csrf_checks=True).post(
                store_url("paypal_webhook"), json.dumps(event), content_type="application/json",
                headers=signature if headers is None else headers,
            )

    def test_server_sets_the_amount(self):
        response = self.create()

        self.assertEqual(response.json(), {"paypal_order_id": self.PAYPAL_ID})
        unit = self.calls[-1][2]["json"]["purchase_units"][0]
        self.assertEqual(unit["amount"], {"currency_code": "USD", "value": "339.66"})
        self.assertEqual(unit["custom_id"], self.order.order_id)
        self.assertNotContains(self.client.get(store_url("checkout", self.order.order_id)), "actions.order.create")

    def test_capture_marks_order_paid(self):
        self.create()

        response = self.capture(capture=(201, self.capture_body()))

        self.assertEqual(response.json()["payment_status"], "Paid")
        self.assert_status(self.order, "Paid")
        self.assertEqual((self.order.payment_method, self.order.payment_id), ("PayPal", "CAP1"))
        self.assertEqual({call[2]["timeout"] for call in self.calls}, {10})
        self.assertEqual(self.capture().status_code, 200)

    def test_mismatched_captures_are_rejected(self):
        self.create()
        cases = {
            "one cent": {"value": "0.01"}, "currency": {"currency": "VND"}, "other order": {"custom_id": "OTHER"},
            "pending": {"status": "PENDING"},
        }
        for label, overrides in cases.items():
            with self.subTest(label):
                response = self.capture(capture=(201, self.capture_body(**overrides)))
                self.assertEqual(response.status_code, 400)
                self.assert_status(self.order, "Processing")

    def test_path_traversal_and_foreign_ids_never_reach_paypal(self):
        self.create()
        self.calls.clear()
        for value in ("../../v1/payments", "ABC/../DEF", "abc", "A?x=1", "ABC\n", "", "A" * 65, "OTHER123"):
            with self.subTest(value):
                self.assertEqual(self.capture(value).status_code, 400)
        self.assertEqual(self.calls, [])

    def test_capture_id_cannot_pay_two_orders(self):
        make_order(self.other, self.product)
        Order.objects.exclude(pk=self.order.pk).update(payment_id="CAP1")
        self.create()

        self.assertEqual(self.capture(capture=(201, self.capture_body())).status_code, 400)
        self.assert_status(self.order, "Processing")

    def test_already_captured_order_is_read_back(self):
        self.create()
        already = (422, {"details": [{"issue": "ORDER_ALREADY_CAPTURED"}]})

        self.assertEqual(self.capture(capture=already, order=(200, self.capture_body())).status_code, 200)
        self.assert_status(self.order, "Paid")

    def test_declined_card_and_outage(self):
        self.create()
        declined = (422, {"details": [{"issue": "INSTRUMENT_DECLINED"}]})

        self.assertEqual(self.capture(capture=declined).status_code, 400)
        self.assertEqual(self.capture(capture=(500, {})).status_code, 502)
        self.assertEqual(self.capture(token=(401, {})).status_code, 502)
        # Không rõ kết quả capture thì đơn bị giữ vài phút trước khi cho thử lại.
        self.assertEqual(self.client.post(store_url("paypal_create_order", self.order.order_id)).status_code, 400)
        Order.objects.filter(pk=self.order.pk).update(payment_hold_until=timezone.now())
        with patch("requests.request", side_effect=requests.Timeout):
            response = self.client.post(store_url("paypal_create_order", self.order.order_id))
        self.assertEqual(response.status_code, 502)
        self.assert_status(self.order, "Processing")

    def test_pending_capture_blocks_other_actions_until_resolved(self):
        self.create()
        pending = self.capture_body(status="PENDING")

        self.assertEqual(self.capture(capture=(201, pending)).status_code, 400)

        Coupon.objects.create(vendor=self.vendor, code="HALF", discount=50)
        self.client.post(store_url("coupon_apply", self.order.order_id), {"coupon_code": "HALF"})
        for name in ("stripe_payment", "paypal_create_order"):
            self.assertEqual(self.client.post(store_url(name, self.order.order_id)).status_code, 400)
        self.client.post(store_url("restore_cart", self.order.order_id))
        Order.objects.filter(pk=self.order.pk).update(date=timezone.now() - timedelta(hours=3))
        call_command("expire_unpaid_orders", stdout=StringIO())
        self.order.refresh_from_db()
        self.assertEqual((self.order.payment_status, self.order.total), ("Processing", Decimal("339.66")))

    def test_declined_capture_does_not_block_retry(self):
        self.create()

        self.capture(capture=(422, {"details": [{"issue": "INSTRUMENT_DECLINED"}]}))

        self.order.refresh_from_db()
        self.assertFalse(self.order.has_payment_in_progress())

    def test_webhook_needs_valid_signature(self):
        event = {"event_type": "PAYMENT.CAPTURE.COMPLETED",
                 "resource": self.capture_body()["purchase_units"][0]["payments"]["captures"][0]}

        self.assertEqual(self.send_event(event, verified=False).status_code, 400)
        self.assertEqual(self.send_event(event, headers={}).status_code, 400)
        self.assertEqual(self.send_event([]).status_code, 400)
        with override_settings(PAYPAL_WEBHOOK_ID=""):
            self.assertEqual(self.send_event(event).status_code, 503)
        self.assert_status(self.order, "Processing")

        for _ in range(2):
            self.assertEqual(self.send_event(event).status_code, 200)
        self.assert_status(self.order, "Paid")
        self.assertEqual(CustomerNotification.objects.count(), 1)

    def test_webhook_captures_when_customer_closed_the_tab(self):
        self.create()
        event = {"event_type": "CHECKOUT.ORDER.APPROVED", "resource": {"id": self.PAYPAL_ID}}

        self.assertEqual(self.send_event(event, capture=(503, {})).status_code, 503)
        self.assertEqual(self.send_event(event, capture=(201, self.capture_body())).status_code, 200)
        self.assert_status(self.order, "Paid")

    def test_denied_capture_releases_stock(self):
        event = {"event_type": "PAYMENT.CAPTURE.DENIED", "resource": {"custom_id": self.order.order_id}}

        self.send_event(event)

        self.assert_status(self.order, "Failed")
        self.assert_stock(10)


class TaxTests(SimpleTestCase):
    def test_tax_is_exact_and_ignores_case(self):
        for country, amount, expected in (
            ("United States", "19.99", "1.40"),  # 1.3993
            (" united states ", "0.50", "0.04"),  # 0.035 làm tròn lên
            ("INDIA", "100", "6.00"), ("Vietnam", "100", "0.00"), (None, "100", "0.00"),
        ):
            with self.subTest(country):
                tax = tax_calculation(country, Decimal(amount))
                self.assertEqual((type(tax), str(tax)), (Decimal, expected))


class ReviewVisibilityTests(StoreTestCase):
    def test_only_active_reviews_are_public_and_unique(self):
        Review.objects.create(user=self.customer, product=self.product, rating=1, review="Hidden words")
        Review.objects.create(user=self.other, product=self.product, rating=5, review="Shown words", active=True)

        response = self.client.get(store_url("product_detail", self.product.slug))

        self.assertContains(response, "Shown words")
        self.assertNotContains(response, "Hidden words")
        self.assertEqual(self.product.average_rating(), 5)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Review.objects.create(user=self.customer, product=self.product, rating=2)


class SchemaTests(StoreTestCase):
    def test_product_amounts_cannot_be_negative(self):
        for field in ("price", "shipping", "stock"):
            with self.subTest(field), self.assertRaises(IntegrityError), transaction.atomic():
                Product.objects.filter(pk=self.product.pk).update(**{field: -1})

    def test_same_name_gets_different_slug(self):
        self.assertNotEqual(make_product(self.vendor).slug, self.product.slug)
        self.assertRegex(make_product(self.vendor, name="手机").slug, r"^product-[a-z0-9]{12}$")

    def test_superuser_gets_profile(self):
        user = User.objects.create_superuser(username="root", email="root@example.com", password="x")

        self.client.force_login(user)
        self.assertEqual(Profile.objects.filter(user=user).count(), 1)
        self.assertEqual(self.client.get(reverse("customer:profile")).status_code, 200)

    def test_admin_action_cancels_unpaid_orders(self):
        order = make_order(self.customer, self.product, payment_status="Processing")
        self.client.force_login(User.objects.create_superuser(username="r", email="r@example.com", password="x"))
        url = reverse("admin:store_order_changelist")

        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:store_order_change", args=[order.pk])).status_code, 200)
        self.client.post(url, {"action": "mark_failed_and_restock", "_selected_action": [order.pk]})

        order.refresh_from_db()
        self.assertEqual(order.payment_status, "Failed")


class DataMigrationTests(TransactionTestCase):
    """Chạy migration từ schema Giai đoạn 2 với dữ liệu bẩn."""

    before = [
        ("store", "0003_image_fields_and_value_limits"), ("customer", "0003_initial"),
        ("userauths", "0002_case_insensitive_email_manager"),
    ]

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return MigrationExecutor(connection).loader.project_state(targets).apps

    def setUp(self):
        self.addCleanup(call_command, "migrate", verbosity=0)
        self.old = self.migrate(self.before)

    def test_dirty_data_is_cleaned_without_losing_orders(self):
        def model(app, name):
            return self.old.get_model(app, name)

        user = model("userauths", "User").objects.create(email="a@example.com", username="a")
        product_model = model("store", "Product")
        product = product_model.objects.create(name="A", slug="same", sku="1", price=5, vendor=user)
        product_model.objects.create(name="B", slug="same", sku="2", price=-5, vendor=user)
        product_model.objects.create(name="C", slug=None, sku="3", price=None, stock=None, vendor=user)
        address = model("customer", "Address").objects.create(
            user=user, full_name="Jane", city="Austin", country=" india "
        )
        orders = [
            model("store", "Order").objects.create(
                customer=user, address=address, order_id="111111", payment_id=payment_id
            ) for payment_id in ("tx", "tx", "")
        ]
        for order in orders:
            model("store", "OrderItem").objects.create(order=order, product=product, item_id="222222", vendor=user)
        for size in (None, None, "M"):
            model("store", "Cart").objects.create(product=product, cart_id="1", qty=1, size=size)
        model("store", "Cart").objects.create(product=product, cart_id=None, qty=0)
        for code, discount in (("ten", 10), (" TEN ", 10), ("BIG", 150)):
            coupon = model("store", "Coupon").objects.create(vendor=user, code=code, discount=discount)
        orders[0].coupons.add(coupon)
        for text in ("old", "new"):
            model("store", "Review").objects.create(user=user, product=product, rating=5, review=text, active=True)
            model("customer", "Wishlist").objects.create(user=user, product=product)

        call_command("migrate", verbosity=0)

        self.assertEqual(Order.objects.count(), 3)
        self.assertEqual(Order.objects.values("order_id").distinct().count(), 3)
        self.assertEqual(
            list(Order.objects.order_by("id").values_list("payment_id", flat=True)),
            ["tx", f"tx#duplicate-{orders[1].pk}", None],
        )
        order = Order.objects.order_by("id").first()
        self.assertEqual((order.full_name, order.town_city), ("Jane", "Austin"))
        self.assertEqual(order.orderitem_set.get().product_title, "A")
        self.assertEqual(
            list(Product.objects.order_by("id").values_list("price", "status", "stock")),
            [(5, "Published", 0), (0, "Disabled", 0), (0, "Disabled", 0)],
        )
        self.assertEqual(sorted(Cart.objects.values_list("size", flat=True)), ["", "M"])
        self.assertEqual(
            list(Coupon.objects.order_by("id").values_list("discount", "is_active", "used_count")),
            [(10, True, 0), (10, False, 0), (100, False, 1)],
        )
        self.assertEqual(Review.objects.count(), 2)
        self.assertEqual(Review.objects.get(user__isnull=False).review, "new")
        self.assertEqual(Wishlist.objects.count(), 1)
        self.assertEqual(Address.objects.get().country, "India")
        self.assertEqual(Profile.objects.get().full_name, "a")


class CsrfTests(StoreTestCase):
    def test_ajax_post_needs_token_from_cookie_set_by_any_page(self):
        client = Client(enforce_csrf_checks=True)
        data = {"id": self.product.id, "qty": 1}
        url = store_url("add_to_cart")

        self.assertEqual(client.post(url, data).status_code, 403)
        client.get(store_url("index"))
        token = client.cookies["csrftoken"].value
        self.assertEqual(client.post(url, data, headers={"X-CSRFToken": token}).status_code, 200)


class ContactTests(TestCase):
    def test_contact_form_validates_input(self):
        data = {"full_name": "A", "email": "a@example.com", "subject": "S", "message": "Hello"}
        url = store_url("contact")

        self.assertIn("email", self.client.post(url, {**data, "email": "bad"}).context["form"].errors)
        self.assertRedirects(self.client.post(url, data), url)
        self.assertEqual(ContactMessage.objects.get().message, "Hello")
