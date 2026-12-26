from store import models as store_models
from customer import models as customer_models

def default(request):
    category_ = store_models.Category.objects.all()

    cart_id = request.session.get('cart_id')
    total_cart_items = store_models.Cart.objects.filter(cart_id=cart_id).count() if cart_id else 0

    wishlist_count = 0
    if request.user.is_authenticated:
        wishlist_count = customer_models.Wishlist.objects.filter(user=request.user)

    return {
        "total_cart_items": total_cart_items,
        "category_": category_,
        "wishlist_count": wishlist_count,
    }
