from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Coalesce
from shortuuid.django_fields import ShortUUIDField
from django.utils import timezone
from django.utils.text import slugify
from django_ckeditor_5.fields import CKEditor5Field

from plugin.html_sanitizer import sanitize_html
from plugin.image_url import image_url
from userauths import models as user_models

import shortuuid

# Bỏ I, O, 0, 1 để khách đọc mã qua điện thoại không nhầm. 32 ký tự, nên mỗi ký tự là 5 bit ngẫu nhiên.
CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
ZERO = Decimal("0.00")

SLUG_MAX_LENGTH = 50
SLUG_SUFFIX_LENGTH = 12

STATUS = (
    ("Published", "Published"),
    ("Draft", "Draft"),
    ("Disabled", "Disabled"),
)

PAYMENT_STATUS = (
    ("Paid", "Paid"),
    ("Processing", "Processing"),
    ("Failed", 'Failed'),
)

PAYMENT_METHOD = (
    ("PayPal", "PayPal"),
    ("Stripe", "Stripe"),
)

ORDER_STATUS = (
    ("Pending", "Pending"),
    ("Processing", "Processing"),
    ("Shipped", "Shipped"),
    ("Fulfilled", "Fulfilled"),
    ("Cancelled", "Cancelled"),
)

SHIPPING_SERVICE = (
    ("DHL", "DHL"),
    ("FedX", "FedX"),
    ("UPS", "UPS"),
    ("GIG Logistics", "GIG Logistics")
)


RATING = (
    ( 1,  "★☆☆☆☆"),
    ( 2,  "★★☆☆☆"),
    ( 3,  "★★★☆☆"),
    ( 4,  "★★★★☆"),
    ( 5,  "★★★★★"),
)

class Category(models.Model):
    title = models.CharField(max_length=100)
    image = models.ImageField(upload_to="images", default="category.jpg", null=True, blank=True)
    slug = models.SlugField(unique=True)

    class Meta:
        verbose_name_plural = "Categories"

    def __str__(self):
        return self.title

    def get_image_url(self):
        return image_url(self.image)


class ProductQuerySet(models.QuerySet):
    def with_ratings(self):
        """
        Thêm avg_rating và review_count, chỉ tính review đã duyệt.

        Không lọc theo reviews__... trên cùng queryset: bộ lọc dùng chung JOIN nên làm sai hai số này.
        Truy vấn có GROUP BY bỏ qua Meta.ordering, nên phải gọi order_by() khi phân trang.
        """
        active = models.Q(reviews__active=True)
        return self.annotate(
            avg_rating=models.Avg("reviews__rating", filter=active),
            review_count=models.Count("reviews", filter=active),
        )

    def with_paid_order_count(self):
        """Dùng subquery vì JOIN thêm một bảng nữa sẽ nhân số dòng của review."""
        paid_items = (
            OrderItem.objects
            .filter(product=models.OuterRef("pk"), vendor=models.OuterRef("vendor"), order__payment_status="Paid")
            .order_by()
            .values("product")
            .annotate(total=models.Count("pk"))
        )
        return self.annotate(order_count=Coalesce(models.Subquery(paid_items.values("total")), 0))


class Product(models.Model):
    name = models.CharField(max_length=100)
    image = models.ImageField(upload_to="images", blank=True, null=True, default="product.jpg")
    description = CKEditor5Field('Text', config_name='extends')
    
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="products")

    price = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, blank=True, verbose_name="Sale Price", validators=[MinValueValidator(0)])
    regular_price = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, blank=True, verbose_name="Regular Price", validators=[MinValueValidator(0)])

    stock = models.PositiveIntegerField(default=0, blank=True)
    shipping = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, blank=True, verbose_name="Shipping Amount", validators=[MinValueValidator(0)])
    
    status = models.CharField(choices=STATUS, max_length=50, default="Published")
    featured = models.BooleanField(default=False, verbose_name="Marketplace Featured")
    
    vendor = models.ForeignKey(user_models.User, on_delete=models.SET_NULL, null=True, blank=True)
    
    sku = ShortUUIDField(unique=True, length=5, max_length=50, prefix="SKU", alphabet="1234567890")
    slug = models.SlugField(max_length=SLUG_MAX_LENGTH, unique=True, blank=True)
    
    date = models.DateTimeField(default=timezone.now)

    objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ['-id']
        verbose_name_plural = "Products"
        # Khóa ngoại vendor và category đã có index riêng. Hai index này phục vụ các trang lọc theo status.
        indexes = [
            models.Index(fields=["status", "category"], name="product_status_category_idx"),
            models.Index(fields=["vendor", "status"], name="product_vendor_status_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="product_price_gte_0"),
            models.CheckConstraint(condition=models.Q(regular_price__gte=0), name="product_regular_price_gte_0"),
            models.CheckConstraint(condition=models.Q(shipping__gte=0), name="product_shipping_gte_0"),
            models.CheckConstraint(condition=models.Q(stock__gte=0), name="product_stock_gte_0"),
        ]

    def clean(self):
        # Admin để trống ô số thì form trả None, trong khi cột không nhận NULL.
        for field in ("price", "regular_price", "shipping", "stock"):
            if getattr(self, field) is None:
                setattr(self, field, 0)

    def __str__(self):
        return self.name
    
    def active_reviews(self):
        """Chỉ review đã được duyệt mới hiện công khai."""
        return self.reviews.filter(active=True)

    def average_rating(self):
        return self.active_reviews().aggregate(avg_rating=models.Avg('rating'))['avg_rating']

    def gallery(self):
        return Gallery.objects.filter(product=self)
  
    def variants(self):
        return Variant.objects.filter(product=self)

    def get_image_url(self):
        return image_url(self.image)

    def save(self, *args, **kwargs):
        if not self.slug :
            base = slugify(self.name)[:SLUG_MAX_LENGTH - SLUG_SUFFIX_LENGTH - 1] or "product"
            suffix = shortuuid.ShortUUID(alphabet=CODE_ALPHABET).random(length=SLUG_SUFFIX_LENGTH)
            self.slug = f"{base}-{suffix.lower()}"

        self.description = sanitize_html(self.description)
        super(Product, self).save(*args, **kwargs) 

class Variant(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, null=True)
    name = models.CharField(max_length=1000, verbose_name="Variant Name", null=True, blank=True)

    def items(self):
        return VariantItem.objects.filter(variant=self)
    
    def __str__(self):
        return self.name

class VariantItem(models.Model):
    variant = models.ForeignKey(Variant, on_delete=models.CASCADE, related_name='variant_items')
    title = models.CharField(max_length=1000, verbose_name="Item Title", null=True, blank=True)
    content = models.CharField(max_length=1000, verbose_name="Item Content", null=True, blank=True)

    def __str__(self):
        return self.variant.name
    
class Gallery(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, null=True)
    image = models.ImageField(upload_to="images", default="gallery.jpg")
    gallery_id = ShortUUIDField(length=6, max_length=10, alphabet="1234567890")

    def __str__(self):
        return f"{self.product.name} - image"

    def get_image_url(self):
        return image_url(self.image)

class Cart(models.Model):
    """Một dòng trong giỏ. Các cột tiền chỉ để hiển thị, create_order luôn đọc lại giá từ Product."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    user = models.ForeignKey(user_models.User, on_delete=models.SET_NULL, null=True, blank=True)
    qty = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    price = models.DecimalField(decimal_places=2, max_digits=12, default=ZERO)
    sub_total = models.DecimalField(decimal_places=2, max_digits=12, default=ZERO)
    shipping = models.DecimalField(decimal_places=2, max_digits=12, default=ZERO)
    tax = models.DecimalField(decimal_places=2, max_digits=12, default=ZERO)
    total = models.DecimalField(decimal_places=2, max_digits=12, default=ZERO)
    # Chuỗi rỗng thay cho NULL: trong UNIQUE, hai NULL được coi là khác nhau.
    size = models.CharField(max_length=100, blank=True, default="")
    color = models.CharField(max_length=100, blank=True, default="")
    cart_id = models.CharField(max_length=64, db_index=True)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["cart_id", "product", "size", "color"], name="unique_cart_variant"),
            models.CheckConstraint(condition=models.Q(qty__gte=1), name="cart_qty_gte_1"),
        ]

    def __str__(self):
        return f'{self.product.name} x {self.qty}'

class Coupon(models.Model):
    vendor = models.ForeignKey(user_models.User, on_delete=models.SET_NULL, null=True)
    code = models.CharField(max_length=100)
    discount = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(100)])
    is_active = models.BooleanField(default=True)
    valid_from = models.DateTimeField(null=True, blank=True, help_text="Leave empty to start immediately")
    valid_to = models.DateTimeField(null=True, blank=True, help_text="Leave empty for no expiry")
    max_uses = models.PositiveIntegerField(null=True, blank=True, help_text="Leave empty for unlimited uses")
    used_count = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["vendor", "code"], name="unique_coupon_code_per_vendor"),
            models.CheckConstraint(condition=models.Q(discount__gte=1, discount__lte=100), name="coupon_discount_1_100"),
        ]

    def __str__(self):
        return self.code

    @staticmethod
    def normalize_code(code):
        return (code or "").strip().upper()

    def clean(self):
        # Chạy trước validate_constraints, nên mã trùng khác hoa thường thành lỗi form thay vì lỗi 500.
        self.code = self.normalize_code(self.code)

    def save(self, *args, **kwargs):
        self.code = self.normalize_code(self.code)
        super().save(*args, **kwargs)

class Order(models.Model):
    vendors = models.ManyToManyField(user_models.User, blank=True)
    customer = models.ForeignKey(user_models.User, on_delete=models.SET_NULL, null=True, related_name="customer", blank=True)
    sub_total = models.DecimalField(default=ZERO, max_digits=12, decimal_places=2)
    shipping = models.DecimalField(default=ZERO, max_digits=12, decimal_places=2)
    tax = models.DecimalField(default=ZERO, max_digits=12, decimal_places=2)
    service_fee = models.DecimalField(default=ZERO, max_digits=12, decimal_places=2)
    total = models.DecimalField(default=ZERO, max_digits=12, decimal_places=2)
    payment_status = models.CharField(max_length=100, choices=PAYMENT_STATUS, default="Processing")
    payment_method = models.CharField(max_length=100, choices=PAYMENT_METHOD, default=None, null=True, blank=True)
    order_status = models.CharField(max_length=100, choices=ORDER_STATUS, default="Pending")
    initial_total = models.DecimalField(default=ZERO, max_digits=12, decimal_places=2, help_text="The original total before discounts")
    saved = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, null=True, blank=True, help_text="Amount saved by customer")

    # Bản chụp địa chỉ lúc đặt hàng. Mọi nơi hiển thị đơn phải đọc các cột này.
    full_name = models.CharField(max_length=200, blank=True, default="")
    email = models.EmailField(max_length=254, blank=True, default="")
    mobile = models.CharField(max_length=50, blank=True, default="")
    country = models.CharField(max_length=100, blank=True, default="")
    state = models.CharField(max_length=100, blank=True, default="")
    town_city = models.CharField(max_length=100, blank=True, default="")
    address = models.CharField(max_length=100, blank=True, default="")
    zip_code = models.CharField(max_length=100, blank=True, default="")
    # Địa chỉ gốc trong sổ địa chỉ, chỉ để tham chiếu. Khách có thể sửa hoặc xóa nó.
    customer_address = models.ForeignKey("customer.Address", on_delete=models.SET_NULL, null=True, blank=True)

    coupons = models.ManyToManyField(Coupon, blank=True)
    order_id = ShortUUIDField(length=20, max_length=25, alphabet=CODE_ALPHABET, unique=True, db_index=True)
    # Mã giao dịch thật ở cổng thanh toán. Unique để một giao dịch không trả được cho hai đơn.
    payment_id = models.CharField(null=True, blank=True, max_length=1000, unique=True, db_index=True)
    # Phiên thanh toán đang mở. Mỗi cổng chỉ có một phiên còn hiệu lực cho một đơn.
    stripe_session_id = models.CharField(max_length=255, null=True, blank=True, editable=False)
    paypal_order_id = models.CharField(max_length=64, null=True, blank=True, editable=False)
    idempotency_key = models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)
    # True khi đơn đang giữ hàng trong kho. Cờ này chống hoàn kho hai lần.
    inventory_reserved = models.BooleanField(default=False, editable=False)
    # Đang thu tiền hoặc PayPal báo PENDING. Đến hạn thì tự hết hiệu lực.
    payment_hold_until = models.DateTimeField(null=True, blank=True, editable=False)
    date = models.DateTimeField(default=timezone.now)
    
    class Meta:
        verbose_name_plural = "Order"
        ordering = ['-date']

    def has_payment_in_progress(self):
        return self.payment_hold_until is not None and self.payment_hold_until > timezone.now()

    def __str__(self):
        return self.order_id

    def order_items(self):
        """Dùng lại dữ liệu của prefetch_related nếu có. Trong template không gọi thêm .all, vì sẽ query lại."""
        return self.orderitem_set.all()


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE)
    order_status = models.CharField(max_length=100, choices=ORDER_STATUS, default="Pending")
    shipping_service = models.CharField(max_length=100, choices=SHIPPING_SERVICE, default=None, null=True, blank=True)
    tracking_id = models.CharField(max_length=100, default=None, null=True, blank=True)

    # PROTECT: xóa sản phẩm không được kéo theo lịch sử đơn hàng.
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    product_title = models.CharField(max_length=100, blank=True, default="")
    product_sku = models.CharField(max_length=50, blank=True, default="")
    qty = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    color = models.CharField(max_length=100, null=True, blank=True)
    size = models.CharField(max_length=100, null=True, blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    sub_total = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    shipping = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    tax = models.DecimalField(default=ZERO, max_digits=12, decimal_places=2)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    initial_total = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, help_text="Grand Total of all amount listed above before discount")
    saved = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, null=True, blank=True, help_text="Amount saved by customer")
    coupon = models.ManyToManyField(Coupon, blank=True)
    applied_coupon = models.BooleanField(default=False)
    item_id = ShortUUIDField(length=16, max_length=25, alphabet=CODE_ALPHABET, unique=True, db_index=True)
    vendor = models.ForeignKey(user_models.User, on_delete=models.SET_NULL, null=True, related_name="vendor_order_items")
    date = models.DateTimeField(default=timezone.now)

    def order_id(self):
        return f"{self.order.order_id}"
  
    def __str__(self):
        return self.item_id

    def save(self, *args, **kwargs):
        if self._state.adding and not self.product_title:
            self.product_title = self.product.name
            self.product_sku = self.product.sku
        super().save(*args, **kwargs)
    
    class Meta:
        ordering = ['-date']

class Review(models.Model):
    user = models.ForeignKey(user_models.User, on_delete=models.SET_NULL, blank=True, null=True)
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, blank=True, null=True, related_name="reviews")
    review = models.TextField(null=True, blank=True)
    reply = models.TextField(null=True, blank=True)
    rating = models.IntegerField(choices=RATING, default=None)
    active = models.BooleanField(default=False)
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "product"], name="unique_review_per_user_product"),
        ]

    def __str__(self):
        author = self.user.username if self.user else "Deleted user"
        product = self.product.name if self.product else "deleted product"
        return f"{author} review on {product}"
