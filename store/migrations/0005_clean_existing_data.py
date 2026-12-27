"""
Dọn dữ liệu cũ để 0006 đặt được UNIQUE, CHECK và NOT NULL.

Nguyên tắc: không xóa đơn hàng, coupon hay review. Bản ghi trùng được đổi mã hoặc ngắt liên kết. Chỉ dòng
giỏ hàng bị xóa, và chỉ khi trùng hoặc không còn dùng được.
"""

import shortuuid
from django.db import migrations
from django.db.models import Count, Q
from django.utils.text import slugify

CODE_ALPHABET = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'
MAX_CART_ID_LENGTH = 64


def random_code(length):
    return shortuuid.ShortUUID(alphabet=CODE_ALPHABET).random(length=length)


def later_duplicates(queryset, *fields):
    """Các bản ghi trùng `fields`, trừ bản ghi có id nhỏ nhất của mỗi nhóm."""
    groups = queryset.order_by().values(*fields).annotate(total=Count('id')).filter(total__gt=1)
    for group in list(groups):
        duplicates = queryset.filter(**{field: group[field] for field in fields}).order_by('id')
        yield from list(duplicates)[1:]


def clean_products(apps):
    Product = apps.get_model('store', 'Product')
    # Sản phẩm thiếu giá hoặc giá âm sẽ thành 0 đồng, nên phải ngừng bán cho đến khi vendor đặt lại giá.
    Product.objects.filter(Q(price__isnull=True) | Q(price__lt=0)).update(price=0, status='Disabled')
    for field in ('regular_price', 'shipping', 'stock'):
        Product.objects.filter(Q(**{f'{field}__isnull': True}) | Q(**{f'{field}__lt': 0})).update(**{field: 0})

    missing = list(Product.objects.filter(Q(slug__isnull=True) | Q(slug='')))
    for product in [*missing, *later_duplicates(Product.objects.exclude(slug__isnull=True).exclude(slug=''), 'slug')]:
        base = slugify(product.slug or product.name)[:37] or 'product'
        Product.objects.filter(pk=product.pk).update(slug=f'{base}-{random_code(12).lower()}')


def clean_carts(apps):
    Cart = apps.get_model('store', 'Cart')
    Cart.objects.filter(size__isnull=True).update(size='')
    Cart.objects.filter(color__isnull=True).update(color='')
    Cart.objects.filter(Q(qty__isnull=True) | Q(qty__lt=1)).delete()
    Cart.objects.filter(Q(cart_id__isnull=True) | Q(cart_id='')).delete()
    for cart in Cart.objects.only('id', 'cart_id').iterator():
        if len(cart.cart_id) > MAX_CART_ID_LENGTH:
            Cart.objects.filter(pk=cart.pk).delete()
    for field in ('price', 'sub_total', 'shipping', 'tax', 'total'):
        Cart.objects.filter(**{f'{field}__isnull': True}).update(**{field: 0})
    for cart in later_duplicates(Cart.objects.all(), 'cart_id', 'product', 'size', 'color'):
        Cart.objects.filter(pk=cart.pk).delete()


def clean_coupons(apps):
    Coupon = apps.get_model('store', 'Coupon')
    Order = apps.get_model('store', 'Order')
    # Coupon có mức giảm sai bị tắt, vì không đoán được vendor muốn giảm bao nhiêu.
    Coupon.objects.filter(discount__gt=100).update(discount=100, is_active=False)
    Coupon.objects.filter(discount__lt=1).update(discount=1, is_active=False)
    for coupon in Coupon.objects.all():
        used = Order.objects.filter(coupons=coupon).exclude(payment_status='Failed').count()
        Coupon.objects.filter(pk=coupon.pk).update(code=coupon.code.strip().upper(), used_count=used)
    for coupon in later_duplicates(Coupon.objects.exclude(vendor__isnull=True), 'vendor', 'code'):
        Coupon.objects.filter(pk=coupon.pk).update(code=f'{coupon.code[:75]}-DUP{coupon.pk}', is_active=False)


def clean_orders(apps):
    Order = apps.get_model('store', 'Order')
    OrderItem = apps.get_model('store', 'OrderItem')

    for order in later_duplicates(Order.objects.all(), 'order_id'):
        Order.objects.filter(pk=order.pk).update(order_id=random_code(20))
    for item in later_duplicates(OrderItem.objects.all(), 'item_id'):
        OrderItem.objects.filter(pk=item.pk).update(item_id=random_code(16))

    Order.objects.filter(payment_id='').update(payment_id=None)
    for order in later_duplicates(Order.objects.exclude(payment_id__isnull=True), 'payment_id'):
        # Giữ lại mã gốc trong giá trị mới để còn đối soát được.
        Order.objects.filter(pk=order.pk).update(payment_id=f'{order.payment_id[:900]}#duplicate-{order.pk}')

    for order in Order.objects.exclude(customer_address__isnull=True).select_related('customer_address').iterator():
        source = order.customer_address
        Order.objects.filter(pk=order.pk).update(
            full_name=source.full_name or '',
            email=source.email or '',
            mobile=source.mobile or '',
            country=source.country or '',
            state=source.state or '',
            town_city=source.city or '',
            address=source.address or '',
            zip_code=source.zip_code or '',
        )

    for item in OrderItem.objects.select_related('product').iterator():
        OrderItem.objects.filter(pk=item.pk).update(product_title=item.product.name, product_sku=item.product.sku)
    OrderItem.objects.filter(qty__lt=0).update(qty=0)


def clean_reviews(apps):
    Review = apps.get_model('store', 'Review')
    reviews = Review.objects.exclude(user__isnull=True).exclude(product__isnull=True)
    groups = reviews.order_by().values('user', 'product').annotate(total=Count('id')).filter(total__gt=1)
    for group in list(groups):
        # Giữ review mới nhất. Review cũ còn nguyên nội dung nhưng bị ẩn và không gắn với user nữa.
        duplicates = reviews.filter(user=group['user'], product=group['product']).order_by('-date', '-id')
        old_ids = list(duplicates.values_list('id', flat=True))[1:]
        Review.objects.filter(id__in=old_ids).update(user=None, active=False)


def clean(apps, schema_editor):
    clean_products(apps)
    clean_carts(apps)
    clean_coupons(apps)
    clean_orders(apps)
    clean_reviews(apps)


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0004_order_snapshots_and_coupon_limits'),
    ]

    operations = [
        migrations.RunPython(clean, migrations.RunPython.noop),
    ]
