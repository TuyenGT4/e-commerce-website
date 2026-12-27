import logging

from django.core.cache import cache
from django.utils.functional import SimpleLazyObject
from redis.exceptions import RedisError

from customer.models import Wishlist
from store.models import Cart, Category

logger = logging.getLogger(__name__)

CATEGORY_CACHE_KEY = "menu-categories"
# Danh mục mới tạo trong trang quản trị hiện trên menu sau tối đa chừng này giây.
CATEGORY_CACHE_SECONDS = 60


def menu_categories():
    """Danh mục cho menu. Redis hỏng thì đọc thẳng database, không làm hỏng trang."""
    try:
        categories = cache.get(CATEGORY_CACHE_KEY)
        if categories is None:
            categories = list(Category.objects.values("id", "title"))
            cache.set(CATEGORY_CACHE_KEY, categories, CATEGORY_CACHE_SECONDS)
        return categories
    except RedisError:
        logger.exception("Category cache is not available")
        return list(Category.objects.values("id", "title"))


def default(request):
    cart_id = request.session.get('cart_id')

    # Lazy: trang nào không hiện số này (trang vendor, trang quản trị) thì không tốn query.
    return {
        "category_": SimpleLazyObject(menu_categories),
        "total_cart_items": SimpleLazyObject(lambda: Cart.objects.filter(cart_id=cart_id).count() if cart_id else 0),
        "wishlist_count": SimpleLazyObject(
            lambda: Wishlist.objects.filter(user=request.user).count() if request.user.is_authenticated else 0
        ),
    }
