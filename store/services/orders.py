import logging
from collections import Counter

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import F

from plugin.countries import canonical_country
from store.models import Cart, Coupon, Order, OrderItem, Product
from store.services.errors import NotFoundError, OutOfStockError, ServiceError
from store.services.pricing import MAX_AMOUNT, item_amounts, line_amounts, order_amounts

logger = logging.getLogger(__name__)


def _address_snapshot(address):
    country = canonical_country(address.country)
    if country is None:
        raise ServiceError("Please edit this address and choose a country from the list")
    return {
        "full_name": address.full_name or "",
        "email": address.email or "",
        "mobile": address.mobile or "",
        "country": country,
        "state": address.state or "",
        "town_city": address.city or "",
        "address": address.address or "",
        "zip_code": address.zip_code or "",
    }


def _lock_products(product_ids):
    """Luôn khóa theo thứ tự id, để hai đơn có chung sản phẩm không khóa chéo nhau."""
    products = Product.objects.select_for_update().filter(id__in=product_ids).order_by("id")
    return {product.id: product for product in products}


def _take_stock(quantities, *, require_published):
    """Trừ kho cho {product_id: qty}. Phải chạy trong transaction. Trả về {product_id: product}."""
    products = _lock_products(quantities)
    for product_id, qty in quantities.items():
        product = products[product_id]
        if require_published and product.status != "Published":
            raise ServiceError(f"{product.name} is no longer available")
        if product.stock < qty:
            raise OutOfStockError(f"{product.name} does not have enough stock")
    for product_id, qty in quantities.items():
        Product.objects.filter(pk=product_id).update(stock=F("stock") - qty)
    return products


def keep_sold_stock(product, initial_stock):
    """
    Kho có thể đã bị đơn hàng trừ trong lúc form sửa sản phẩm đang mở. Chỉ áp phần người dùng thay đổi
    (giá trị gửi lên trừ giá trị lúc mở form) vào kho hiện tại. Phải chạy trong transaction.
    """
    if not product.pk or not (initial_stock or "").isdecimal():
        return
    current = Product.objects.select_for_update().values_list("stock", flat=True).get(pk=product.pk)
    product.stock = max(current + product.stock - int(initial_stock), 0)


def _check_unpaid_limit(customer):
    """Đơn chưa trả đang giữ hàng, nên mỗi tài khoản chỉ được giữ một số đơn nhất định."""
    # Khóa tài khoản để các request song song với giỏ khác nhau không cùng vượt giới hạn.
    # no_key=True không chặn việc chèn dòng khác tham chiếu tới tài khoản này.
    get_user_model().objects.select_for_update(no_key=True).get(pk=customer.pk)
    unpaid = Order.objects.filter(customer=customer, payment_status="Processing").count()
    if unpaid >= settings.MAX_UNPAID_ORDERS_PER_USER:
        raise ServiceError(
            f"You already have {unpaid} unpaid orders. Please complete the payment for one of them "
            "(see My Orders), or wait for it to be cancelled automatically, before placing a new order."
        )


def _find_by_key(customer, idempotency_key):
    if not idempotency_key:
        return None
    return Order.objects.filter(customer=customer, idempotency_key=idempotency_key).first()


def _reuse(order, address):
    """Chỉ trả lại đơn cũ khi đúng là gửi trùng, không phải form cũ được gửi lại với lựa chọn khác."""
    cancelled = order.payment_status == "Failed" or order.order_status == "Cancelled"
    if cancelled or order.customer_address_id != address.pk:
        raise ServiceError("This page was out of date, please check your cart and try again")
    return order


def create_order(*, customer, cart_id, address, idempotency_key=None):
    """
    Tạo đơn từ giỏ hàng, trừ kho và xóa giỏ. Tất cả thành công hoặc không có gì thay đổi.

    Gọi lại với cùng `idempotency_key` thì trả về đơn đã tạo.
    """
    existing = _find_by_key(customer, idempotency_key)
    if existing:
        return _reuse(existing, address)
    try:
        return _create_order(customer, cart_id, address, idempotency_key or None)
    except IntegrityError:
        # Request song song với cùng khóa đã tạo đơn trước.
        existing = _find_by_key(customer, idempotency_key)
        if existing:
            return _reuse(existing, address)
        raise


@transaction.atomic
def _create_order(customer, cart_id, address, idempotency_key):
    # Khóa giỏ trước: request thứ hai của một lần double-click chờ ở đây cho đến khi đơn được tạo xong.
    cart = Cart.objects.select_for_update().filter(cart_id=cart_id) if cart_id else Cart.objects.none()
    lines = list(cart.order_by("id"))
    existing = _find_by_key(customer, idempotency_key)
    if existing:
        return _reuse(existing, address)
    if not lines:
        raise NotFoundError("No item in cart")
    _check_unpaid_limit(customer)

    snapshot = _address_snapshot(address)
    quantities = Counter()
    for line in lines:
        quantities[line.product_id] += line.qty
    products = _take_stock(quantities, require_published=True)

    order = Order.objects.create(
        customer=customer, customer_address=address, idempotency_key=idempotency_key, inventory_reserved=True,
        **snapshot,
    )
    items = [_create_item(order, products[line.product_id], line) for line in lines]
    order.vendors.add(*{item.vendor_id for item in items if item.vendor_id})

    amounts = order_amounts(items)
    if amounts["total"] > MAX_AMOUNT:
        raise ServiceError("Order total is too large")
    for field, value in {**amounts, "initial_total": amounts["total"]}.items():
        setattr(order, field, value)
    order.save()

    Cart.objects.filter(pk__in=[line.pk for line in lines]).delete()
    return order


def _create_item(order, product, line):
    # Giá lấy từ Product vừa khóa, không lấy giá đã lưu trong giỏ.
    amounts = line_amounts(product, line.qty)
    taxed = item_amounts(
        sub_total=amounts["sub_total"], saved=0, shipping=amounts["shipping"], country=order.country
    )
    return OrderItem.objects.create(
        order=order, product=product, vendor_id=product.vendor_id,
        product_title=product.name, product_sku=product.sku,
        qty=line.qty, size=line.size, color=line.color,
        **{**amounts, **taxed}, initial_total=taxed["total"],
    )


def _order_quantities(order):
    quantities = Counter()
    for product_id, qty in OrderItem.objects.filter(order=order).values_list("product_id", "qty"):
        quantities[product_id] += qty
    return quantities


@transaction.atomic
def release_order_inventory(order):
    """Trả hàng của đơn về kho. Gọi nhiều lần chỉ hoàn một lần. Trả về True nếu lần này có hoàn."""
    locked = Order.objects.select_for_update().get(pk=order.pk)
    if not locked.inventory_reserved:
        return False
    quantities = _order_quantities(locked)
    for product_id in _lock_products(quantities):
        Product.objects.filter(pk=product_id).update(stock=F("stock") + quantities[product_id])
    Order.objects.filter(pk=locked.pk).update(inventory_reserved=False)
    order.inventory_reserved = False
    return True


def reserve_order_inventory(order):
    """
    Giữ lại hàng cho đơn được trả tiền sau khi đã hoàn kho. `order` phải đang bị khóa.

    Trả về False nếu kho không còn đủ.
    """
    if order.inventory_reserved:
        return True
    try:
        with transaction.atomic():
            _take_stock(_order_quantities(order), require_published=False)
    except OutOfStockError:
        return False
    order.inventory_reserved = True
    return True


@transaction.atomic
def fail_order(order_pk, *, stripe_session_id=None):
    """
    Chuyển đơn chưa trả tiền sang Failed, hoàn kho và trả lại lượt dùng coupon.

    Khi có `stripe_session_id`, chỉ xử lý nếu đó còn là phiên đang mở của đơn: phiên cũ bị thay thế
    cũng gửi sự kiện hết hạn. Trả về True nếu đơn vừa chuyển trạng thái.
    """
    order = Order.objects.select_for_update().get(pk=order_pk)
    if order.payment_status != "Processing":
        return False
    if stripe_session_id is not None and order.stripe_session_id != stripe_session_id:
        return False

    release_order_inventory(order)
    order.payment_status = "Failed"
    order.save(update_fields=["payment_status"])
    Coupon.objects.filter(order=order, used_count__gt=0).update(used_count=F("used_count") - 1)
    logger.info("Order %s marked as failed", order.order_id)
    return True


@transaction.atomic
def restore_cart(order, *, cart_id):
    """
    Hủy đơn chưa trả tiền và đưa hàng trở lại giỏ, để khách sửa đơn hoặc thanh toán lại theo giá mới.

    Trả về số món không đưa lại được vì đã ngừng bán hoặc hết hàng.
    """
    locked = Order.objects.select_for_update().get(pk=order.pk)
    if locked.payment_status == "Paid":
        raise ServiceError("This order has already been paid")
    if locked.order_status == "Cancelled":
        raise ServiceError("This order has already been moved back to your cart")
    if locked.has_payment_in_progress():
        raise ServiceError("A payment for this order is being processed")
    fail_order(locked.pk)
    Order.objects.filter(pk=locked.pk).update(order_status="Cancelled", paypal_order_id=None)

    skipped = 0
    in_cart = Counter()
    for product_id, qty in Cart.objects.filter(cart_id=cart_id).values_list("product_id", "qty"):
        in_cart[product_id] += qty
    items = list(OrderItem.objects.filter(order=locked).order_by("id"))
    products = _lock_products({item.product_id for item in items})
    for item in items:
        product = products[item.product_id]
        variant = {"cart_id": cart_id, "product": product, "size": item.size or "", "color": item.color or ""}
        qty = min(item.qty, product.stock - in_cart[product.id])
        if Cart.objects.filter(**variant).exists():
            continue
        if product.status != "Published" or qty < 1:
            skipped += 1
            continue
        Cart.objects.create(**variant, user=locked.customer, qty=qty, **line_amounts(product, qty))
        in_cart[product.id] += qty
    return skipped
