"""
Test tương thích với thư viện `stripe` thật.

Các test thanh toán khác giả lập Stripe bằng dict, nhưng SDK trả về StripeObject (không còn là dict)
và gửi kèm phiên bản API mới. File này dùng đúng kiểu dữ liệu và danh sách tham số của SDK đang cài.
"""

import time
from unittest.mock import patch

import stripe
from stripe.params.checkout import SessionCreateParams

from store.models import Order
from store.services import payments
from store.tests import CheckoutTestCase, store_url


def stripe_session(**values):
    return stripe.checkout.Session.construct_from({"object": "checkout.session", **values}, "sk_test_dummy")


class StripeSdkCompatibilityTests(CheckoutTestCase):
    def setUp(self):
        super().setUp()
        self.order = self.place_order()

    def test_sdk_does_not_retry_so_requests_stay_under_worker_timeout(self):
        self.assertEqual(stripe.max_network_retries, 0)

    def test_create_uses_only_parameters_known_to_sdk(self):
        session = stripe_session(id="cs_1", url="https://checkout.stripe.com/cs_1")

        with patch("stripe.checkout.Session.create", return_value=session) as create:
            response = self.client.post(store_url("stripe_payment", self.order.order_id))

        self.assertEqual(response.json()["url"], "https://checkout.stripe.com/cs_1")
        self.assertEqual(set(create.call_args.kwargs) - set(SessionCreateParams.__annotations__), set())
        self.assertEqual(create.call_args.kwargs["allowed_payment_method_types"], ["card"])

    def test_verify_accepts_a_real_session_object(self):
        session = stripe_session(
            id="cs_1", payment_status="paid", currency="usd", amount_total=22848,
            metadata={"order_id": self.order.order_id},
        )

        with patch("stripe.checkout.Session.retrieve", return_value=session):
            self.client.get(store_url("stripe_payment_verify", self.order.order_id), {"session_id": "cs_1"})

        self.assert_status(self.order, "Paid")

    def test_open_session_is_detected_from_a_real_session_object(self):
        Order.objects.filter(pk=self.order.pk).update(stripe_session_id="cs_1")
        self.order.refresh_from_db()
        session = stripe_session(id="cs_1", status="open", expires_at=int(time.time()) + 600)

        with patch("stripe.checkout.Session.retrieve", return_value=session):
            self.assertTrue(payments.is_stripe_session_open(self.order))
