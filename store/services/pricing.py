"""Tính tiền. Mọi số tiền là Decimal, làm tròn ROUND_HALF_UP đến cent."""

from decimal import Decimal

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from plugin.service_fee import calculate_service_fee
from plugin.tax_calculation import round_money, tax_calculation
from store.models import Coupon, Order, OrderItem
from store.services.errors import CouponError, ServiceError

# Giới hạn của DecimalField(max_digits=12, decimal_places=2), chừa chỗ cho thuế và phí.
MAX_AMOUNT = Decimal("999999999.99")


def line_amounts(product, qty):
    """Tiền của một dòng hàng theo giá hiện tại của sản phẩm."""
    sub_total = round_money(product.price * qty)
    shipping = round_money(product.shipping * qty)
    if sub_total + shipping > MAX_AMOUNT:
        raise ServiceError("Quantity is too large")
    return {"price": product.price, "sub_total": sub_total, "shipping": shipping, "total": sub_total + shipping}


def item_amounts(*, sub_total, saved, shipping, country):
    """Thuế và tổng của một món. Phí ship không bị giảm giá và không chịu thuế."""
    net = max(sub_total - saved, Decimal("0.00"))
    return {"tax": tax_calculation(country, net), "total": net + shipping}


def order_amounts(items):
    """
    Tổng tiền của đơn, tính lại từ các món.

    Thuế của đơn là tổng thuế từng món, nên số tiền vendor và khách nhìn thấy luôn khớp nhau.
    """
    saved = sum((item.saved or 0 for item in items), Decimal("0.00"))
    sub_total = sum((item.sub_total for item in items), Decimal("0.00")) - saved
    shipping = sum((item.shipping for item in items), Decimal("0.00"))
    tax = sum((item.tax for item in items), Decimal("0.00"))
    service_fee = calculate_service_fee(sub_total + shipping + tax)
    return {
        "sub_total": sub_total,
        "shipping": shipping,
        "tax": tax,
        "service_fee": service_fee,
        "saved": saved,
        "total": sub_total + shipping + tax + service_fee,
    }


def _coupon_problem(coupon, order):
    """Lý do coupon không dùng được cho đơn này, hoặc None."""
    now = timezone.now()
    if not coupon.is_active:
        return "Coupon is not active"
    if coupon.valid_from and now < coupon.valid_from:
        return "Coupon is not active yet"
    if coupon.valid_to and now > coupon.valid_to:
        return "Coupon has expired"
    if coupon.max_uses is not None and coupon.used_count >= coupon.max_uses:
        return "Coupon has reached its usage limit"
    if not 1 <= coupon.discount <= 100:
        return "Coupon is not valid"
    if order.coupons.filter(pk=coupon.pk).exists():
        return "Coupon already activated"
    if order.coupons.filter(vendor_id=coupon.vendor_id).exists():
        return "You can only use one coupon per seller on each order"
    return None


def _find_usable_coupon(order, code, vendor_ids):
    """Nhiều vendor có thể đặt trùng mã, nên chỉ tìm trong các vendor có hàng trong đơn."""
    candidates = list(
        Coupon.objects.select_for_update()
        .filter(code=Coupon.normalize_code(code), vendor_id__in=vendor_ids)
        .order_by("id")
    )
    if not candidates:
        raise CouponError("Coupon does not exist")

    problems = [_coupon_problem(coupon, order) for coupon in candidates]
    for coupon, problem in zip(candidates, problems, strict=True):
        if problem is None:
            return coupon
    raise CouponError(problems[0])


@transaction.atomic
def apply_coupon(*, order_id, customer, code):
    """Áp coupon vào hàng của vendor phát hành, rồi tính lại thuế, phí dịch vụ và tổng tiền."""
    order = Order.objects.select_for_update().filter(order_id=order_id, customer=customer).first()
    if order is None:
        raise CouponError("Order not found")
    if order.payment_status != "Processing":
        raise CouponError("Coupons can only be applied to unpaid orders")
    # Phiên Stripe mở hoặc tiền đang về đều mang số tiền cũ.
    if order.stripe_session_id or order.has_payment_in_progress():
        raise CouponError("A payment for this order is in progress, please try again")

    items = list(OrderItem.objects.filter(order=order).order_by("id"))
    coupon = _find_usable_coupon(order, code, {item.vendor_id for item in items if item.vendor_id})

    for item in items:
        if item.vendor_id != coupon.vendor_id:
            continue
        remaining = item.sub_total - (item.saved or 0)
        discount = min(round_money(remaining * coupon.discount / 100), remaining)
        item.saved = (item.saved or 0) + discount
        item.applied_coupon = True
        for field, value in item_amounts(
            sub_total=item.sub_total, saved=item.saved, shipping=item.shipping, country=order.country
        ).items():
            setattr(item, field, value)
        item.save(update_fields=["saved", "applied_coupon", "tax", "total"])
        item.coupon.add(coupon)

    # Phiên thanh toán mở trước đó mang số tiền cũ, nên không được dùng nữa.
    Order.objects.filter(pk=order.pk).update(**order_amounts(items), paypal_order_id=None)
    order.coupons.add(coupon)
    Coupon.objects.filter(pk=coupon.pk).update(used_count=F("used_count") + 1)
    order.refresh_from_db()
    return order
