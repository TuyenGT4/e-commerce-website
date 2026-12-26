import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from store.models import Order

logger = logging.getLogger(__name__)


def send_order_emails(order_pk):
    """Gửi email cho khách và từng vendor. Lỗi gửi mail chỉ được ghi log, vì đơn đã trả tiền xong."""
    order = Order.objects.get(pk=order_pk)
    items = list(order.order_items().select_related("product", "vendor__profile").order_by("id"))

    if order.email:
        _send(order, "customer/customer_new_order", order.email, {"order": order, "order_items": items})
    for item in items:
        if item.vendor:
            _send(order, "vendor/vendor_new_order", item.vendor.email, {"order": order, "item": item})


def _send(order, template, recipient, context):
    try:
        message = EmailMultiAlternatives(
            subject="New Order!",
            body=render_to_string(f"email/order/{template}.txt", context),
            from_email=settings.FROM_EMAIL,
            to=[recipient],
        )
        message.attach_alternative(render_to_string(f"email/order/{template}.html", context), "text/html")
        message.send()
    except Exception:
        logger.exception("Could not send %s email for order %s", template, order.order_id)
