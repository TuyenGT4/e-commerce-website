import logging
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from store.models import Order
from store.services import payments
from store.services.errors import PaymentError
from store.services.orders import fail_order

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Đánh dấu Failed và hoàn kho cho các đơn quá hạn thanh toán. Nên chạy mỗi 5 đến 10 phút."

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(minutes=settings.ORDER_PAYMENT_TIMEOUT_MINUTES)
        expired = 0
        overdue = Order.objects.filter(payment_status="Processing", date__lt=cutoff).exclude(
            payment_hold_until__gt=timezone.now()
        )
        for order in overdue.order_by("id"):
            try:
                if payments.is_stripe_session_open(order):
                    continue
                payments.close_stripe_session(order)
            except PaymentError:
                # Khách vừa trả tiền, hoặc Stripe không trả lời. Lần chạy sau sẽ thử lại.
                logger.warning("Order %s was not expired because its payment is still open", order.order_id)
                continue
            expired += fail_order(order.pk)
        self.stdout.write(f"Expired {expired} unpaid orders")
