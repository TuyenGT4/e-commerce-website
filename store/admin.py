from django.contrib import admin, messages
from plugin.image_upload import SafeImageAdminMixin
from store import models as store_models
from store.services import payments
from store.services.errors import PaymentError
from store.services.orders import fail_order

class GalleryInline(SafeImageAdminMixin, admin.TabularInline):
    model = store_models.Gallery

class VariantInline(admin.TabularInline):
    model = store_models.Variant

class VariantItemInline(admin.TabularInline):
    model = store_models.VariantItem

class CategoryAdmin(admin.ModelAdmin):
    list_display = ['title', 'image']
    list_editable = ['image']
    prepopulated_fields = {'slug': ('title',)}

class ProductAdmin(SafeImageAdminMixin, admin.ModelAdmin):
    list_display = ['name', 'category', 'price', 'regular_price', 'stock', 'status', 'featured', 'vendor', 'date']
    search_fields = ['name', 'category__title']
    list_filter = ['status', 'featured', 'category']
    inlines = [GalleryInline, VariantInline]
    prepopulated_fields = {'slug': ('name',)}

class VariantAdmin(admin.ModelAdmin):
    list_display = ['product', 'name']
    search_fields = ['product__name', 'name']
    inlines = [VariantItemInline]
    
class VariantItemAdmin(admin.ModelAdmin):
    list_display = ['variant', 'title', 'content']
    search_fields = ['variant__name', 'title']

class GalleryAdmin(SafeImageAdminMixin, admin.ModelAdmin):
    list_display = ['product', 'gallery_id']
    search_fields = ['product__name', 'gallery_id']

class CartAdmin(admin.ModelAdmin):
    list_display = ['cart_id', 'product', 'user', 'qty', 'price', 'total', 'date']
    search_fields = ['cart_id', 'product__name', 'user__username']
    list_filter = ['date', 'product']

class CouponAdmin(admin.ModelAdmin):
    list_display = ['code', 'vendor', 'discount', 'is_active', 'valid_to', 'used_count', 'max_uses']
    list_filter = ['is_active']
    readonly_fields = ['used_count']
    search_fields = ['code', 'vendor__username']

class OrderAdmin(admin.ModelAdmin):
    list_display = ['order_id', 'customer', 'total', 'payment_status', 'order_status', 'payment_method', 'date']
    list_editable = ['order_status']
    search_fields = ['order_id', 'payment_id', 'customer__username']
    # Đơn Paid tạo sau bản nâng cấp mà inventory_reserved = False là trả tiền muộn khi kho đã hết, cần xử lý tay.
    list_filter = ['payment_status', 'order_status', 'inventory_reserved']
    # Sửa tay trạng thái thanh toán sẽ bỏ qua bước hoàn kho, nên dùng action bên dưới.
    readonly_fields = [
        'payment_status', 'payment_method', 'payment_id', 'inventory_reserved', 'stripe_session_id', 'paypal_order_id',
    ]
    actions = ['mark_failed_and_restock']

    @admin.action(description="Cancel unpaid orders and return their items to stock", permissions=['change'])
    def mark_failed_and_restock(self, request, queryset):
        failed = 0
        for order in queryset:
            try:
                payments.close_stripe_session(order)
            except PaymentError as error:
                self.message_user(request, f"{order.order_id}: {error}", messages.ERROR)
                continue
            failed += fail_order(order.pk)
        self.message_user(request, f"{failed} unpaid orders were cancelled")

class OrderItemAdmin(admin.ModelAdmin):
    list_display = ['item_id', 'order', 'product', 'qty', 'price', 'total']
    search_fields = ['item_id', 'order__order_id', 'product__name']
    list_filter = ['order__date']

class ReviewAdmin(admin.ModelAdmin):
    list_display = ['user', 'product', 'rating', 'active', 'date']
    search_fields = ['user__username', 'product__name']
    list_filter = ['active', 'rating']

admin.site.register(store_models.Category, CategoryAdmin)
admin.site.register(store_models.Product, ProductAdmin)
admin.site.register(store_models.Variant, VariantAdmin)
admin.site.register(store_models.VariantItem, VariantItemAdmin)
admin.site.register(store_models.Gallery, GalleryAdmin)
admin.site.register(store_models.Cart, CartAdmin)
admin.site.register(store_models.Coupon, CouponAdmin)
admin.site.register(store_models.Order, OrderAdmin)
admin.site.register(store_models.OrderItem, OrderItemAdmin)
admin.site.register(store_models.Review, ReviewAdmin)
