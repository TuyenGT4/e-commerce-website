"""Đánh giá sản phẩm: ai được viết, form, thông báo cho vendor và phần hiển thị."""

from unittest.mock import patch

from django.conf import settings
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from ecom_web.testing import make_customer, make_order, make_product, make_vendor
from store.forms import REVIEW_MAX_LENGTH, REVIEW_MIN_LENGTH, ReviewForm
from store.models import Order, OrderItem, Product, Review
from store.services import reviews as review_service
from vendor.models import Notifications

TEXT = "Works very well, fast delivery."
XSS = "<script>alert(1)</script>"


class ReviewTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.vendor, self.customer = make_vendor(), make_customer()
        self.product = make_product(self.vendor)
        self.detail_url = reverse("store:product_detail", args=[self.product.slug])
        self.create_url = reverse("store:create_review", args=[self.product.slug])
        self.update_url = reverse("store:update_review", args=[self.product.slug])

    def buy(self, customer=None, product=None, item_status="Fulfilled", **order_fields):
        order = make_order(customer or self.customer, product or self.product, **order_fields)
        order.orderitem_set.update(order_status=item_status)
        return order

    def post(self, url=None, **data):
        return self.client.post(url or self.create_url, {"rating": 5, "review": TEXT, **data})

    def message(self, response):
        return str(list(get_messages(response.wsgi_request))[-1])

    def assert_blocked(self, message):
        response = self.post()
        self.assertRedirects(response, f"{self.detail_url}#reviews", fetch_redirect_response=False)
        self.assertEqual(self.message(response), message)
        self.assertFalse(Review.objects.exists())
        self.assertFalse(Notifications.objects.exists())
        page = self.client.get(self.detail_url)
        self.assertContains(page, message)
        self.assertNotContains(page, 'name="rating"')


class WhoCanReviewTests(ReviewTestCase):
    def test_anonymous_is_sent_to_login_and_sees_no_form(self):
        self.assertRedirects(self.post(), f"{reverse('userauths:sign-in')}?next={self.create_url}")
        self.assertFalse(Review.objects.exists())

        page = self.client.get(self.detail_url)
        self.assertContains(page, review_service.NOT_PURCHASED)
        self.assertNotContains(page, 'name="rating"')

    def test_customer_without_order_is_blocked(self):
        self.buy(customer=make_customer("other@example.com"))
        self.buy(product=make_product(self.vendor, name="Another"))
        self.client.force_login(self.customer)

        self.assert_blocked(review_service.NOT_PURCHASED)

    def test_unpaid_orders_are_blocked_even_when_fulfilled(self):
        for status in ("Processing", "Failed"):
            self.buy(payment_status=status)
        self.client.force_login(self.customer)

        for required in (True, False):
            with self.subTest(required=required), self.settings(REVIEW_REQUIRE_DELIVERED=required):
                self.assert_blocked(review_service.NOT_PURCHASED)

    def test_paid_but_not_delivered_is_blocked(self):
        for status in ("Pending", "Processing", "Shipped", "Cancelled"):
            self.buy(item_status=status)
        self.client.force_login(self.customer)

        self.assert_blocked(review_service.NOT_DELIVERED)

    @override_settings(REVIEW_REQUIRE_DELIVERED=False)
    def test_delivery_is_not_needed_when_setting_is_off(self):
        self.buy(item_status="Pending")
        self.client.force_login(self.customer)

        self.post()

        self.assertEqual(Review.objects.count(), 1)

    def test_delivery_status_of_the_whole_order_counts_except_for_cancelled_items(self):
        order = self.buy(item_status="Cancelled")
        Order.objects.filter(pk=order.pk).update(order_status="Fulfilled")
        self.client.force_login(self.customer)
        self.assert_blocked(review_service.NOT_DELIVERED)

        order.orderitem_set.update(order_status="Pending")
        self.post()
        self.assertEqual(Review.objects.count(), 1)

    def test_vendor_cannot_review_own_product_even_after_buying_it(self):
        self.buy(customer=self.vendor)
        self.client.force_login(self.vendor)

        self.assert_blocked(review_service.OWN_PRODUCT)

    def test_vendor_can_review_product_bought_from_another_vendor(self):
        other = make_vendor("other@example.com")
        self.buy(customer=other)
        self.client.force_login(other)

        self.post()

        self.assertEqual(Review.objects.get().user, other)

    def test_unpublished_product_returns_404(self):
        self.buy()
        Product.objects.update(status="Draft")
        self.client.force_login(self.customer)

        self.assertEqual(self.post().status_code, 404)


class CreateReviewTests(ReviewTestCase):
    def setUp(self):
        super().setUp()
        self.order = self.buy()
        self.client.force_login(self.customer)

    def test_review_is_public_and_vendor_is_notified(self):
        self.assertContains(self.client.get(self.detail_url), f'action="{self.create_url}"')

        response = self.post(rating=4, review=f"  {TEXT}  ")

        self.assertRedirects(response, f"{self.detail_url}#reviews", fetch_redirect_response=False)
        review = Review.objects.get()
        self.assertEqual(
            (review.user, review.product, review.rating, review.review, review.active),
            (self.customer, self.product, 4, TEXT, True),
        )
        product = Product.objects.with_ratings().get(pk=self.product.pk)
        self.assertEqual((product.avg_rating, product.review_count), (4, 1))

        noti = Notifications.objects.get()
        self.assertEqual((noti.user, noti.type, noti.order), (self.vendor, "New Review", self.order.orderitem_set.get()))

        page = Client().get(self.detail_url)
        self.assertContains(page, TEXT)
        self.assertContains(page, "(1 Reviews)")
        self.assertContains(page, "Verified Purchase")

        self.client.force_login(self.vendor)
        self.assertContains(self.client.get(reverse("vendor:notis")), self.product.name)

    def test_product_without_vendor_can_be_reviewed(self):
        Product.objects.update(vendor=None)

        self.post()

        self.assertEqual(Review.objects.count(), 1)
        self.assertFalse(Notifications.objects.exists())

    def test_client_cannot_set_other_fields(self):
        self.post(active="", user=self.vendor.pk, reply="Fake reply", product=999)

        review = Review.objects.get()
        self.assertEqual((review.user, review.product, review.reply, review.active),
                         (self.customer, self.product, None, True))

    def test_second_review_is_refused_without_error(self):
        self.post()

        response = self.post(rating=1, review="A completely different text")

        self.assertRedirects(response, f"{self.detail_url}#reviews", fetch_redirect_response=False)
        self.assertEqual(self.message(response), review_service.ALREADY_REVIEWED)
        self.assertEqual(Review.objects.get().rating, 5)
        self.assertEqual(Notifications.objects.count(), 1)

    def test_failed_notification_does_not_leave_a_half_saved_review(self):
        with patch("store.services.reviews.notify_vendor_of_review", side_effect=RuntimeError), \
                self.assertRaises(RuntimeError):
            self.post()

        self.assertFalse(Review.objects.exists())

    def test_invalid_input_is_rejected_and_kept_in_the_form(self):
        cases = [
            {"rating": rating} for rating in ("0", "6", "-1", "4.5", "abc", "")
        ] + [
            {"review": review} for review in (
                "", "   ", "short", "a" + " " * 50 + "b", "x" * (REVIEW_MAX_LENGTH + 1), "null \x00 character",
            )
        ]
        for data in cases:
            with self.subTest(data=str(data)[:40]):
                response = self.post(**data)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(set(response.context["review_form"].errors), set(data))
        self.assertFalse(Review.objects.exists())

        self.assertContains(self.post(rating="9"), TEXT, status_code=400)

    def test_length_limits_are_inclusive_and_line_breaks_count_once(self):
        for text in ("x" * REVIEW_MIN_LENGTH, "x" * REVIEW_MAX_LENGTH, "x\r\n" * (REVIEW_MAX_LENGTH // 2 - 1) + "xx"):
            with self.subTest(length=len(text)):
                self.assertTrue(ReviewForm({"rating": 5, "review": text}).is_valid())

    def test_html_is_escaped_everywhere(self):
        self.post(review=XSS)
        Review.objects.update(reply=XSS)

        public, own = Client().get(self.detail_url), self.client.get(self.detail_url)
        self.client.force_login(self.vendor)
        for page in (public, own, self.client.get(reverse("vendor:reviews"))):
            self.assertNotContains(page, XSS)
            self.assertContains(page, "&lt;script&gt;alert(1)&lt;/script&gt;")


class UpdateReviewTests(ReviewTestCase):
    def setUp(self):
        super().setUp()
        self.buy()
        self.client.force_login(self.customer)

    def test_owner_sees_own_review_and_can_edit_it(self):
        self.post()

        page = self.client.get(self.detail_url)
        self.assertContains(page, "Your review")
        self.assertContains(page, f'action="{self.update_url}"')
        self.assertNotContains(page, f'action="{self.create_url}"')

        self.post(self.update_url, rating=2, review="It broke after two days.")
        review = Review.objects.get()
        self.assertEqual((review.rating, review.review), (2, "It broke after two days."))
        self.assertEqual(Notifications.objects.count(), 1)

    def test_invalid_edit_keeps_the_saved_review(self):
        self.post()

        response = self.post(self.update_url, rating=9)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Review.objects.get().rating, 5)

    def test_nobody_else_can_edit_it(self):
        self.post()

        self.client.force_login(make_customer("other@example.com"))
        self.assertEqual(self.post(self.update_url, rating=1).status_code, 404)
        self.client.logout()
        self.assertEqual(self.post(self.update_url, rating=1).status_code, 302)
        self.assertEqual(Review.objects.get().rating, 5)

    def test_editing_does_not_publish_a_review_hidden_by_admin(self):
        self.post()
        Review.objects.update(active=False)

        self.post(self.update_url, review="Edited after being hidden")

        self.assertFalse(Review.objects.get().active)
        self.assertNotContains(Client().get(self.detail_url), "Edited after being hidden")
        self.assertContains(self.client.get(self.detail_url), "hidden by a moderator")


class ReviewRequestTests(ReviewTestCase):
    def setUp(self):
        super().setUp()
        self.buy()
        self.client.force_login(self.customer)

    def test_get_returns_405(self):
        for url in (self.create_url, self.update_url):
            self.assertEqual(self.client.get(url).status_code, 405)

    def test_csrf_token_is_required(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.customer)
        for url in (self.create_url, self.update_url):
            self.assertEqual(client.post(url, {"rating": 5, "review": TEXT}).status_code, 403)
        self.assertFalse(Review.objects.exists())

    @override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMITS={**settings.RATE_LIMITS, "review": (2, 60)})
    def test_create_and_update_share_one_limit_per_user(self):
        self.assertEqual(self.post().status_code, 302)
        self.assertEqual(self.post(self.update_url, rating=3).status_code, 302)
        self.assertEqual(self.post(self.update_url, rating=1).status_code, 429)
        self.assertEqual(self.post().status_code, 429)
        self.assertEqual(Review.objects.get().rating, 3)

        other = make_customer("other@example.com")
        self.client.force_login(other)
        self.assertEqual(self.post().status_code, 302)


class ReviewDisplayTests(ReviewTestCase):
    def add_reviews(self, count):
        start = Review.objects.count()
        for number in range(start, start + count):
            user = make_customer(f"buyer{number}@example.com")
            self.buy(customer=user)
            Review.objects.create(user=user, product=self.product, rating=4, review=TEXT, reply="Thanks", active=True)

    def test_query_count_does_not_grow_with_reviews(self):
        self.buy()
        for user in (None, self.customer):
            client = Client()
            if user:
                client.force_login(user)
            counts = []
            for added in (1, 7):
                self.add_reviews(added)
                client.get(self.detail_url)  # Danh mục trên menu được cache ở lần đầu.
                with CaptureQueriesContext(connection) as queries:
                    response = client.get(self.detail_url)
                counts.append(len(queries))
            self.assertEqual(counts[0], counts[1])
            self.assertContains(response, "Seller reply", count=Review.objects.count())

    def test_only_paid_buyers_get_the_badge(self):
        Review.objects.create(user=make_customer("x@example.com"), product=self.product, rating=5, active=True)
        Review.objects.create(user=None, product=self.product, rating=5, active=True)

        page = self.client.get(self.detail_url)
        self.assertNotContains(page, "Verified Purchase")
        self.assertContains(page, "Deleted user")

    def order_pages(self, order):
        item = order.orderitem_set.get()
        self.client.force_login(self.customer)
        return [
            self.client.get(reverse("customer:order_detail", args=[order.order_id])),
            self.client.get(reverse("customer:order_item_detail", args=[order.order_id, item.item_id])),
        ]

    def test_order_pages_link_to_the_review_form(self):
        for page in self.order_pages(self.buy()):
            self.assertContains(page, f'href="{self.detail_url}#reviews"')
            self.assertContains(page, "Write a Review")

        Review.objects.create(user=self.customer, product=self.product, rating=5, active=True)
        for page in self.order_pages(Order.objects.get()):
            self.assertNotContains(page, "Write a Review")
            self.assertContains(page, "Reviewed")

    def test_order_pages_hide_the_link_when_review_is_not_possible(self):
        orders = [
            self.buy(item_status="Shipped"),
            self.buy(payment_status="Processing"),
            self.buy(product=make_product(self.vendor, status="Draft")),
            self.buy(product=make_product(self.customer)),
        ]
        for order in orders:
            for page in self.order_pages(order):
                self.assertEqual(page.status_code, 200)
                self.assertNotContains(page, "Write a Review")

    def test_order_detail_query_count_does_not_grow_with_items(self):
        order = self.buy()
        self.client.force_login(self.customer)
        url = reverse("customer:order_detail", args=[order.order_id])
        self.client.get(url)
        with CaptureQueriesContext(connection) as queries:
            self.client.get(url)
        for _ in range(5):
            product = make_product(self.vendor)
            OrderItem.objects.create(order=order, product=product, vendor=self.vendor, order_status="Fulfilled")
        with self.assertNumQueries(len(queries)):
            self.assertContains(self.client.get(url), "Write a Review", count=6)
