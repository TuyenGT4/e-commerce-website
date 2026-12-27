from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q

from store.models import OrderItem, Review
from store.services.errors import ReviewError
from store.services.notifications import notify_vendor_of_review

# ORDER_STATUS không có "Delivered". "Fulfilled" là trạng thái cuối, đứng sau "Shipped".
DELIVERED_STATUS = "Fulfilled"

NOT_PURCHASED = "Only customers who have purchased this product can review it"
NOT_DELIVERED = "You can review this product once your order has been fulfilled"
OWN_PRODUCT = "You cannot review your own product"
ALREADY_REVIEWED = "You have already reviewed this product. You can edit your review instead"


def paid_items(customer, product):
    """`customer` và `product` có thể là đối tượng hoặc OuterRef."""
    return OrderItem.objects.filter(product=product, order__customer=customer, order__payment_status="Paid")


def only_reviewable(items):
    """Lọc các món đã trả tiền theo REVIEW_REQUIRE_DELIVERED."""
    if not settings.REVIEW_REQUIRE_DELIVERED:
        return items
    # Trạng thái nằm ở cả đơn và từng món. Đơn đã giao xong vẫn có thể có món bị hủy.
    order_delivered = Q(order__order_status=DELIVERED_STATUS) & ~Q(order_status="Cancelled")
    return items.filter(Q(order_status=DELIVERED_STATUS) | order_delivered)


def review_block_reason(user, product):
    """Lý do không được viết đánh giá, hoặc chuỗi rỗng nếu được."""
    if not user.is_authenticated:
        return NOT_PURCHASED
    if product.vendor_id == user.pk:
        return OWN_PRODUCT
    items = paid_items(user, product)
    if only_reviewable(items).exists():
        return ""
    return NOT_DELIVERED if items.exists() else NOT_PURCHASED


def create_review(user, product, rating, text):
    reason = review_block_reason(user, product)
    if reason:
        raise ReviewError(reason)

    try:
        with transaction.atomic():
            review = Review.objects.create(user=user, product=product, rating=rating, review=text, active=True)
            notify_vendor_of_review(review, only_reviewable(paid_items(user, product)).first())
    except IntegrityError as error:
        # Ràng buộc unique (user, product) chặn được cả hai request gửi cùng lúc.
        raise ReviewError(ALREADY_REVIEWED) from error
    return review


def public_reviews(product):
    """Các đánh giá đang hiện công khai, mới nhất trước, kèm cờ is_verified."""
    verified = only_reviewable(paid_items(OuterRef("user"), OuterRef("product")))
    return (
        product.active_reviews()
        .select_related("user__profile")
        .annotate(is_verified=Exists(verified))
        .order_by("-date", "-pk")
    )


def add_review_state(user, items):
    """Gắn item.review_state là "reviewed", "can_review" hoặc "" cho các món trong đơn của `user`."""
    products = [item.product_id for item in items]
    reviewed = set(Review.objects.filter(user=user, product__in=products).values_list("product_id", flat=True))
    paid = OrderItem.objects.filter(
        pk__in=[item.pk for item in items], order__customer=user, order__payment_status="Paid"
    )
    reviewable = set(only_reviewable(paid).values_list("pk", flat=True))
    for item in items:
        # Trang sản phẩm chưa đăng trả 404, nên không dẫn khách tới đó.
        open_for_review = item.product.status == "Published" and item.product.vendor_id != user.pk
        if item.product_id in reviewed:
            item.review_state = "reviewed"
        elif item.pk in reviewable and open_for_review:
            item.review_state = "can_review"
        else:
            item.review_state = ""
