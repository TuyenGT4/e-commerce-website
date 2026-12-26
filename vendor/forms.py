from django import forms

from plugin.image_upload import SafeImageField
from store.models import RATING, Coupon, Gallery, Order, OrderItem, Product, Review, Variant, VariantItem


class ProductForm(forms.ModelForm):
    """Giá trị âm bị chặn bởi validator của model, mô tả được lọc HTML trong Product.save()."""

    image = SafeImageField(required=False, widget=forms.FileInput)
    price = forms.DecimalField(label="Sale price", min_value=0, max_digits=12, decimal_places=2)
    regular_price = forms.DecimalField(min_value=0, max_digits=12, decimal_places=2, required=False)
    shipping = forms.DecimalField(label="Shipping fee", min_value=0, max_digits=12, decimal_places=2, required=False)
    stock = forms.IntegerField(min_value=0, max_value=2_147_483_647, required=False)
    description = forms.CharField(widget=forms.Textarea, required=False)

    class Meta:
        model = Product
        fields = ["image", "name", "category", "description", "price", "regular_price", "shipping", "stock"]

    # Để trống nghĩa là 0: giỏ hàng và trang chi tiết không xử lý được NULL.
    def clean_regular_price(self):
        return self.cleaned_data["regular_price"] or 0

    def clean_shipping(self):
        return self.cleaned_data["shipping"] or 0

    def clean_stock(self):
        return self.cleaned_data["stock"] or 0


class GalleryImageForm(forms.ModelForm):
    image = SafeImageField(label="Gallery image")

    class Meta:
        model = Gallery
        fields = ["image"]


class VariantForm(forms.ModelForm):
    class Meta:
        model = Variant
        fields = ["name"]

    def clean_name(self):
        return self.cleaned_data["name"] or ""


class VariantItemForm(forms.ModelForm):
    class Meta:
        model = VariantItem
        fields = ["title", "content"]


class CouponForm(forms.ModelForm):
    discount = forms.IntegerField(min_value=1, max_value=100)

    class Meta:
        model = Coupon
        fields = ["code", "discount"]


class CouponCodeForm(forms.ModelForm):
    class Meta:
        model = Coupon
        fields = ["code"]


class OrderStatusForm(forms.ModelForm):
    class Meta:
        model = Order
        fields = ["order_status"]


class OrderItemStatusForm(forms.ModelForm):
    class Meta:
        model = OrderItem
        fields = ["order_status", "shipping_service", "tracking_id"]


class ReviewReplyForm(forms.ModelForm):
    class Meta:
        model = Review
        fields = ["reply"]


class ReviewFilterForm(forms.Form):
    """Danh sách cố định: không bao giờ đưa thẳng tham số của người dùng vào order_by()."""

    rating = forms.TypedChoiceField(choices=RATING, coerce=int, empty_value=None, required=False)
    date = forms.ChoiceField(choices=[("-date", "Newest"), ("date", "Oldest")], required=False)
