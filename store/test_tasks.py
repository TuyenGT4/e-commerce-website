from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from kombu.exceptions import OperationalError

from ecom_web.celery import app
from ecom_web.testing import make_customer, make_order, make_product, make_vendor
from store.models import Order, Product
from store.tasks import expire_unpaid_orders_task, queue_order_emails, send_order_confirmation_emails

MAX_EMAIL_BYTES = 25 * 1024
EMAIL_DIR = Path(settings.BASE_DIR) / "templates/email/order"


class OrderEmailTests(TestCase):
    def setUp(self):
        self.vendor_a, self.vendor_b = make_vendor("a@example.com"), make_vendor("b@example.com")
        self.order = make_order(
            make_customer(),
            make_product(self.vendor_a, name="Phone & Case"),
            make_product(self.vendor_a, name="Charger"),
            make_product(self.vendor_b, name="Laptop"),
        )

    def sent_to(self, recipient):
        return [message for message in mail.outbox if message.to == [recipient]]

    def test_one_email_for_customer_and_one_per_vendor(self):
        send_order_confirmation_emails.delay(self.order.pk)

        self.assertEqual(
            sorted(message.to[0] for message in mail.outbox), ["a@example.com", "b@example.com", "buyer@example.com"]
        )
        cases = {
            "buyer@example.com": (["Phone & Case", "Charger", "Laptop"], []),
            "a@example.com": (["Phone & Case", "Charger"], ["Laptop"]),
            "b@example.com": (["Laptop"], ["Phone", "Charger"]),
        }
        for recipient, (included, excluded) in cases.items():
            [message] = self.sent_to(recipient)
            html = message.alternatives[0][0].replace("&amp;", "&")
            for body in (message.body, html):
                with self.subTest(recipient, html=body is html):
                    self.assertIn(self.order.order_id, body)
                    self.assertIn("1 Secret Street", body)
                    for name in included:
                        self.assertIn(name, body)
                    for name in excluded:
                        self.assertNotIn(name, body)

    def test_vendor_totals_only_cover_own_items(self):
        send_order_confirmation_emails.delay(self.order.pk)

        [message] = self.sent_to("a@example.com")
        self.assertIn("Sub-total: $200.00", message.body)
        self.assertIn("$200.00", message.alternatives[0][0])

    def test_retry_does_not_repeat_delivered_emails(self):
        send = EmailMultiAlternatives.send
        failures = iter([True, True])

        def flaky(message, *args, **kwargs):
            if message.to == ["a@example.com"] and next(failures, False):
                raise ConnectionError("mail server is down")
            return send(message, *args, **kwargs)

        with patch.object(EmailMultiAlternatives, "send", flaky):
            send_order_confirmation_emails.delay(self.order.pk)

        self.assertEqual(len(mail.outbox), 3)
        self.assertEqual(len(self.sent_to("a@example.com")), 1)

    def test_broker_failure_is_only_logged(self):
        with patch.object(send_order_confirmation_emails, "delay", side_effect=OperationalError("down")), \
                self.assertLogs("store.tasks", "ERROR"):
            queue_order_emails(self.order.pk)

    def test_templates_are_small_and_clean(self):
        files = sorted(EMAIL_DIR.rglob("*.*"))

        self.assertEqual(len(files), 4)
        for path in files:
            content = path.read_text()
            with self.subTest(path.name):
                self.assertLess(path.stat().st_size, MAX_EMAIL_BYTES)
                for junk in ("jslog", "googleusercontent", "desphixs"):
                    self.assertNotIn(junk, content.lower())


class ExpireUnpaidOrdersTaskTests(TestCase):
    def setUp(self):
        self.product = make_product(make_vendor(), stock=3)
        customer = make_customer()
        self.overdue, self.paid, self.recent = (
            make_order(customer, self.product, payment_status=status) for status in ("Processing", "Paid", "Processing")
        )
        Order.objects.update(inventory_reserved=True)
        Order.objects.exclude(pk=self.recent.pk).update(date=timezone.now() - timedelta(hours=3))

    def assert_only_overdue_order_expired(self):
        statuses = [Order.objects.get(pk=order.pk).payment_status for order in (self.overdue, self.paid, self.recent)]
        self.assertEqual(statuses, ["Failed", "Paid", "Processing"])
        self.assertEqual(Product.objects.get().stock, 4)

    def test_task_expires_overdue_orders_once(self):
        self.assertEqual(expire_unpaid_orders_task.delay().get(), 1)
        self.assertEqual(expire_unpaid_orders_task.delay().get(), 0)
        self.assert_only_overdue_order_expired()

    def test_command_does_the_same(self):
        output = StringIO()
        call_command("expire_unpaid_orders", stdout=output)

        self.assertIn("Expired 1 unpaid orders", output.getvalue())
        self.assert_only_overdue_order_expired()

    def test_beat_runs_it_every_five_minutes(self):
        entry = app.conf.beat_schedule["expire-unpaid-orders"]

        self.assertEqual(entry["schedule"], timedelta(minutes=5))
        self.assertEqual(entry["task"], expire_unpaid_orders_task.name)
