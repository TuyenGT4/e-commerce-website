from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from store.models import Order
from vendor.models import Notifications as VendorNotification

SUMMED_FIELDS = ("sub_total", "saved", "shipping", "tax")


def order_vendor_ids(order_pk):
    """Các vendor cần nhận email của đơn, mỗi vendor một lần."""
    items = Order.objects.get(pk=order_pk).order_items().filter(vendor__isnull=False)
    return sorted(set(items.values_list("vendor_id", flat=True)))


def send_customer_order_email(order_pk):
    order = Order.objects.get(pk=order_pk)
    if not order.email:
        return
    items = order.order_items().order_by("id")
    _send(
        f"Your FastCart order #{order.order_id}", "customer/customer_new_order", order.email,
        {"order": order, "items": items},
    )


def send_vendor_order_email(order_pk, vendor_id):
    """Một email gộp mọi món của vendor trong đơn. Không có món của vendor khác hay tổng tiền của cả đơn."""
    order = Order.objects.get(pk=order_pk)
    items = list(order.order_items().filter(vendor_id=vendor_id).select_related("vendor__profile").order_by("id"))
    if not items:
        return
    totals = {field: sum(getattr(item, field) or 0 for item in items) for field in SUMMED_FIELDS}
    _send(
        f"New FastCart order #{order.order_id}", "vendor/vendor_new_order", items[0].vendor.email,
        {"order": order, "vendor": items[0].vendor, "items": items, "totals": totals},
    )


def notify_vendor_of_review(review, item):
    """`item` là món đã mua. Trang thông báo của vendor lấy tên sản phẩm từ đó."""
    vendor_id = review.product.vendor_id
    if vendor_id is not None:
        VendorNotification.objects.create(type="New Review", user_id=vendor_id, order=item)


def _send(subject, template, recipient, context):
    message = EmailMultiAlternatives(
        subject=subject,
        body=render_to_string(f"email/order/{template}.txt", context),
        from_email=settings.FROM_EMAIL,
        to=[recipient],
    )
    message.attach_alternative(render_to_string(f"email/order/{template}.html", context), "text/html")
    message.send()
