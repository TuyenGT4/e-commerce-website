import secrets

from django.db import transaction
from django.db.models import Sum

from store.models import Cart, Product
from store.services.errors import NotFoundError, OutOfStockError, ServiceError
from store.services.pricing import line_amounts

SESSION_KEY = "cart_id"


def get_cart_id(request):
    return request.session.get(SESSION_KEY) or None


def get_or_create_cart_id(request):
    """Mã giỏ luôn do server sinh và chỉ nằm trong session, client không gửi lên được."""
    cart_id = get_cart_id(request)
    if cart_id is None:
        cart_id = secrets.token_urlsafe(24)
        request.session[SESSION_KEY] = cart_id
    return cart_id


def cart_items(cart_id):
    if not cart_id:
        return Cart.objects.none()
    return Cart.objects.filter(cart_id=cart_id).select_related("product__vendor__profile").order_by("id")


def cart_summary(cart_id):
    items = cart_items(cart_id)
    return {"count": items.count(), "sub_total": items.aggregate(total=Sum("sub_total"))["total"] or 0}


def refresh_cart(cart_id):
    """Cập nhật giá hiển thị theo Product, để giỏ không cho thấy giá cũ. Trả về các dòng trong giỏ."""
    items = list(cart_items(cart_id))
    for item in items:
        try:
            amounts = line_amounts(item.product, item.qty)
        except ServiceError:
            continue  # Vượt giới hạn tiền: giữ giá cũ để hiển thị, create_order sẽ từ chối.
        if any(getattr(item, field) != value for field, value in amounts.items()):
            Cart.objects.filter(pk=item.pk).update(**amounts)
            for field, value in amounts.items():
                setattr(item, field, value)
    return items


def _get_published_product(product_id):
    # Khóa dòng sản phẩm để hai request thêm cùng một biến thể không cùng tạo dòng mới.
    product = Product.objects.select_for_update().filter(id=product_id, status="Published").first()
    if product is None:
        raise NotFoundError("Product not found")
    return product


def _lock_cart(cart_id):
    """Khóa giỏ trước sản phẩm, cùng thứ tự với create_order, để không khóa chéo nhau."""
    list(Cart.objects.select_for_update().filter(cart_id=cart_id).order_by("id"))


def _check_quantity(product, qty, cart_id, exclude_pk=None):
    if qty < 1:
        raise ServiceError("Quantity must be at least 1")
    others = Cart.objects.filter(cart_id=cart_id, product=product).exclude(pk=exclude_pk)
    in_cart = others.aggregate(total=Sum("qty"))["total"] or 0
    if qty + in_cart > product.stock:
        raise OutOfStockError("Qty exceed current stock amount")


@transaction.atomic
def set_cart_item(*, cart_id, product_id, qty, size="", color="", user=None):
    """Đặt số lượng cho một biến thể. Trả về (dòng giỏ, có phải dòng mới không)."""
    _lock_cart(cart_id)
    product = _get_published_product(product_id)
    size, color = (size or "").strip(), (color or "").strip()
    existing = Cart.objects.filter(cart_id=cart_id, product=product, size=size, color=color).first()
    _check_quantity(product, qty, cart_id, exclude_pk=existing.pk if existing else None)
    return Cart.objects.update_or_create(
        cart_id=cart_id, product=product, size=size, color=color,
        defaults={"qty": qty, "user": user, **line_amounts(product, qty)},
    )


@transaction.atomic
def update_item_quantity(*, cart_id, item_id, qty):
    """Đổi số lượng của một dòng có sẵn. Size và color giữ nguyên."""
    _lock_cart(cart_id)
    item = get_item(cart_id, item_id)
    product = _get_published_product(item.product_id)
    _check_quantity(product, qty, cart_id, exclude_pk=item.pk)
    updated = Cart.objects.filter(pk=item.pk).update(qty=qty, **line_amounts(product, qty))
    if not updated:
        raise NotFoundError("Item not found")
    item.refresh_from_db()
    return item


def get_item(cart_id, item_id):
    item = Cart.objects.filter(id=item_id, cart_id=cart_id).first() if cart_id else None
    if item is None:
        raise NotFoundError("Item not found")
    return item


def delete_item(*, cart_id, item_id):
    get_item(cart_id, item_id).delete()
