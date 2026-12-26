from django.http import JsonResponse
from django.shortcuts import redirect, render, get_object_or_404
from django.contrib import messages
from django.db import models, transaction
from django.db.models.deletion import ProtectedError
from django.db.models.functions import TruncMonth
from django.db.models import Count, Prefetch
from django.views.decorators.http import require_POST

import json

from plugin.form_errors import add_form_errors
from plugin.paginate_queryset import paginate_queryset
from plugin.rate_limit import rate_limit, user_or_ip
from store import models as store_models
from store.forms import valid_ids
from userauths.forms import ProfileForm
from userauths.views import handle_change_password
from vendor import forms as vendor_forms
from vendor import models as vendor_models
from vendor.decorators import vendor_required

def get_monthly_sales(vendor):
    monthly_sales = (
        store_models.OrderItem.objects
        .filter(vendor=vendor)
        .annotate(month=TruncMonth('date'))  # Group by month
        .values('month')  # Select the month field
        .annotate(order_count=Count('id'))  # Count the number of orders per month
        .order_by('month')  # Order the results by month
    )
    return monthly_sales

def get_vendor_orders(vendor):
    """Đơn đã trả tiền có hàng của vendor. `vendor_items` chỉ chứa phần hàng của vendor đó."""
    own_items = store_models.OrderItem.objects.filter(vendor=vendor).select_related("product")
    return (
        store_models.Order.objects
        .filter(orderitem__vendor=vendor, payment_status="Paid")
        .distinct()
        .prefetch_related(Prefetch("orderitem_set", queryset=own_items, to_attr="vendor_items"))
    )

def is_sole_vendor(order, vendor):
    """Trạng thái cả đơn chỉ được đổi khi mọi món hàng trong đơn đều của vendor này."""
    return not order.orderitem_set.exclude(vendor=vendor).exists()

def sum_items(items):
    """Tổng tiền phần hàng của vendor, vì tổng của cả đơn gồm cả hàng của vendor khác."""
    return {
        field: sum(getattr(item, field) or 0 for item in items)
        for field in ("sub_total", "shipping", "tax", "saved", "total")
    }

@vendor_required
def dashboard(request):
    products = store_models.Product.objects.filter(vendor=request.user)
    orders = store_models.Order.objects.filter(vendors=request.user, payment_status="Paid")
    revenue = store_models.OrderItem.objects.filter(vendor=request.user).aggregate(total = models.Sum("total"))['total']
    notis = vendor_models.Notifications.objects.filter(user=request.user, seen=False)
    reviews = store_models.Review.objects.filter(product__vendor=request.user)
    rating = store_models.Review.objects.filter(product__vendor=request.user).aggregate(avg = models.Avg("rating"))['avg']
    monthly_sales = get_monthly_sales(request.user)

    # Extract months and order counts
    labels = [sale['month'].strftime('%B %Y') for sale in monthly_sales]  # Format the month
    data = [sale['order_count'] for sale in monthly_sales]


    context = {
        "products": products,
        "orders": orders,
        "revenue": revenue,
        "notis": notis,
        "reviews": reviews,
        "rating": rating,
        "labels": json.dumps(labels),
        "data": json.dumps(data),
    }

    return render(request, "vendor/dashboard.html", context)

@vendor_required
def products(request):
    products_list = store_models.Product.objects.filter(vendor=request.user)
    products = paginate_queryset(request, products_list, 10)

    context = {
        "products": products,
        "products_list": products_list,
    }
    return render(request, "vendor/products.html", context)

@vendor_required
def orders(request):
    orders_list = get_vendor_orders(request.user)

    orders = paginate_queryset(request, orders_list, 10)
    for order in orders:
        order.vendor_total = sum_items(order.vendor_items)["total"]

    context = {
        "orders": orders,
        "orders_list": orders_list,
    }

    return render(request, "vendor/orders.html", context)

@vendor_required
def order_detail(request, order_id):
    order = get_object_or_404(get_vendor_orders(request.user), order_id=order_id)

    context = {
        "order": order,
        "items": order.vendor_items,
        "summary": sum_items(order.vendor_items),
        "can_update_order": is_sole_vendor(order, request.user),
    }

    return render(request, "vendor/order_detail.html", context)

@vendor_required
def order_item_detail(request, order_id, item_id):
    order = get_object_or_404(get_vendor_orders(request.user), order_id=order_id)
    item = get_object_or_404(store_models.OrderItem, order=order, vendor=request.user, item_id=item_id)
    context = {
        "order": order,
        "item": item,
    }
    return render(request, "vendor/order_item_detail.html", context)


@require_POST
@vendor_required
def update_order_status(request, order_id):
    order = get_object_or_404(get_vendor_orders(request.user), order_id=order_id)

    if not is_sole_vendor(order, request.user):
        messages.error(request, "This order has items from other vendors. Update the status of your own items instead.")
        return redirect("vendor:order_detail", order.order_id)

    form = vendor_forms.OrderStatusForm(request.POST, instance=order)
    if form.is_valid():
        form.save()
        messages.success(request, "Order status updated")
    else:
        add_form_errors(request, form)
    return redirect("vendor:order_detail", order.order_id)

@require_POST
@vendor_required
def update_order_item_status(request, order_id, item_id):
    order = get_object_or_404(get_vendor_orders(request.user), order_id=order_id)
    item = get_object_or_404(store_models.OrderItem, order=order, vendor=request.user, item_id=item_id)

    form = vendor_forms.OrderItemStatusForm(request.POST, instance=item)
    if form.is_valid():
        form.save()
        messages.success(request, "Item status updated")
    else:
        add_form_errors(request, form)
    return redirect("vendor:order_item_detail", order.order_id, item.item_id)


@vendor_required
def coupons(request):
    coupons_list = store_models.Coupon.objects.filter(vendor=request.user)
    coupons = paginate_queryset(request, coupons_list, 10)

    context = {
        "coupons": coupons,
        "coupons_list": coupons_list,
    }
    return render(request, "vendor/coupons.html", context)

@require_POST
@vendor_required
def update_coupon(request, id):
    coupon = get_object_or_404(store_models.Coupon, vendor=request.user, id=id)

    form = vendor_forms.CouponUpdateForm(request.POST, instance=coupon)
    if form.is_valid():
        form.save()
        messages.success(request, "Coupon updated")
    else:
        add_form_errors(request, form)
    return redirect("vendor:coupons")


@require_POST
@vendor_required
def delete_coupon(request, id):
    coupon = get_object_or_404(store_models.Coupon, vendor=request.user, id=id)
    coupon.delete()
    messages.success(request, "Coupon deleted")
    return redirect("vendor:coupons")


@require_POST
@vendor_required
def create_coupon(request):
    form = vendor_forms.CouponForm(request.POST, instance=store_models.Coupon(vendor=request.user))
    if form.is_valid():
        form.save()
        messages.success(request, "Coupon created")
    else:
        add_form_errors(request, form)
    return redirect("vendor:coupons")


@vendor_required
def reviews(request):
    reviews_list = store_models.Review.objects.filter(product__vendor=request.user)

    # Giá trị không hợp lệ bị bỏ khỏi cleaned_data, nên coi như không lọc.
    filters = vendor_forms.ReviewFilterForm(request.GET)
    filters.is_valid()
    rating = filters.cleaned_data.get("rating")
    date = filters.cleaned_data.get("date")

    if rating:
        reviews_list = reviews_list.filter(rating=rating)

    if date:
        reviews_list = reviews_list.order_by(date)

    # Paginate after filtering and ordering
    reviews = paginate_queryset(request, reviews_list, 10)

    context = {
        "reviews": reviews,
        "reviews_list": reviews_list,
    }
    return render(request, "vendor/reviews.html", context)


@require_POST
@vendor_required
def update_reply(request, id):
    review = get_object_or_404(store_models.Review, product__vendor=request.user, id=id)

    form = vendor_forms.ReviewReplyForm(request.POST, instance=review)
    if form.is_valid():
        form.save()
        messages.success(request, "Reply added")
    else:
        add_form_errors(request, form)
    return redirect("vendor:reviews")



@vendor_required
def notis(request):
    notis_list = vendor_models.Notifications.objects.filter(user=request.user, seen=False)
    notis = paginate_queryset(request, notis_list, 10)

    context = {
        "notis": notis,
        "notis_list": notis_list,
    }
    return render(request, "vendor/notis.html", context)

@require_POST
@vendor_required
def mark_noti_seen(request, id):
    noti = get_object_or_404(vendor_models.Notifications, user=request.user, id=id)
    noti.seen = True
    noti.save()

    messages.success(request, "Notification marked as seen")
    return redirect("vendor:notis")

@vendor_required
def profile(request):
    profile = request.user.profile

    if request.method == "POST":
        form = ProfileForm(request.POST, request.FILES, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, "Profile Updated Successfully")
        else:
            add_form_errors(request, form)
        return redirect("vendor:profile")
    
    context = {
        'profile':profile,
    }
    return render(request, "vendor/profile.html", context)

@vendor_required
@rate_limit("change_password", identify=user_or_ip)
def change_password(request):
    return handle_change_password(
        request,
        template="vendor/change_password.html",
        form_url="vendor:change_password",
        success_url="vendor:profile",
    )


@vendor_required
def create_product(request):
    form = vendor_forms.ProductForm(request.POST or None, request.FILES or None)

    if request.method == "POST":
        if form.is_valid():
            product = form.save(commit=False)
            product.vendor = request.user
            product.save()
            return redirect("vendor:update_product", product.id)
        add_form_errors(request, form)

    context = {
        'form': form,
        'categories': store_models.Category.objects.all(),
    }
    return render(request, "vendor/create_product.html", context)


def find_by_posted_id(queryset, posted_id):
    """Tìm trong queryset đã lọc theo chủ sở hữu. Trả None nếu ID không thuộc queryset đó."""
    return queryset.filter(id__in=valid_ids([posted_id])).first()


def save_variants(product, post):
    """
    Cập nhật hoặc tạo variant và item của `product` từ các mảng trong form.

    ID không thuộc sản phẩm này bị bỏ qua: đó là variant vừa bị xóa bằng AJAX nhưng còn trong
    form, hoặc ID của shop khác. Trả về form lỗi đầu tiên, hoặc None nếu lưu được hết.
    """
    variants = store_models.Variant.objects.filter(product=product)
    posted_variants = zip(post.getlist('variant_id[]'), post.getlist('variant_title[]'), strict=False)

    for index, (variant_id, variant_name) in enumerate(posted_variants):
        variant = find_by_posted_id(variants, variant_id) if variant_id else store_models.Variant(product=product)
        if variant is None:
            continue

        form = vendor_forms.VariantForm({"name": variant_name}, instance=variant)
        if not form.is_valid():
            return form
        variant = form.save()

        error_form = save_variant_items(variant, post, index)
        if error_form:
            return error_form
    return None


def save_variant_items(variant, post, index):
    items = store_models.VariantItem.objects.filter(variant=variant)
    posted_items = zip(
        post.getlist(f'item_id_{index}[]'),
        post.getlist(f'item_title_{index}[]'),
        post.getlist(f'item_description_{index}[]'),
        strict=False,
    )

    for item_id, title, content in posted_items:
        item = find_by_posted_id(items, item_id) if item_id else store_models.VariantItem(variant=variant)
        if item is None:
            continue

        form = vendor_forms.VariantItemForm({"title": title, "content": content}, instance=item)
        if not form.is_valid():
            return form
        form.save()
    return None


def keep_sold_stock(product, initial_stock):
    """
    Kho có thể đã bị đơn hàng trừ trong lúc vendor mở form. Chỉ áp phần vendor thay đổi
    (giá trị gửi lên trừ giá trị lúc mở form) vào kho hiện tại.
    """
    if not product.pk or not (initial_stock or "").isdecimal():
        return
    current = store_models.Product.objects.select_for_update().values_list("stock", flat=True).get(pk=product.pk)
    product.stock = max(current + product.stock - int(initial_stock), 0)


def save_product_changes(product_form, gallery_forms, post):
    """Lưu tất cả hoặc không lưu gì. Trả về form lỗi đầu tiên, hoặc None nếu thành công."""
    for form in (product_form, *gallery_forms):
        if not form.is_valid():
            return form

    with transaction.atomic():
        keep_sold_stock(product_form.instance, post.get("initial_stock"))
        product = product_form.save()
        error_form = save_variants(product, post)
        if error_form:
            transaction.set_rollback(True)
            return error_form

        for form in gallery_forms:
            gallery = form.save(commit=False)
            gallery.product = product
            gallery.save()
    return None


@vendor_required
def update_product(request, id):
    # Retrieve the product by its ID and ensure it belongs to the current vendor
    product = get_object_or_404(store_models.Product, id=id, vendor=request.user)
    form = vendor_forms.ProductForm(request.POST or None, request.FILES or None, instance=product)

    if request.method == "POST":
        # Các ô ảnh được thêm động có tên image_<timestamp>
        gallery_forms = [
            vendor_forms.GalleryImageForm(files={"image": image})
            for key, image in request.FILES.items() if key.startswith('image_')
        ]
        error_form = save_product_changes(form, gallery_forms, request.POST)
        if error_form is None:
            return redirect("vendor:update_product", product.id)

        add_form_errors(request, error_form)
        # Form đã ghi giá trị chưa hợp lệ vào instance, nên đọc lại để hiển thị đúng ảnh đang lưu.
        product.refresh_from_db()

    context = {
        'form': form,
        'product': product,
        'categories': store_models.Category.objects.all(),
        'variants': store_models.Variant.objects.filter(product=product),
        'gallery_images': store_models.Gallery.objects.filter(product=product),  # Pass existing gallery images to the template
    }

    return render(request, "vendor/update_product.html", context)


@require_POST
@vendor_required
def delete_variants(request, product_id, variant_id):
    variant = get_object_or_404(
        store_models.Variant, id=variant_id, product_id=product_id, product__vendor=request.user
    )
    variant.delete()
    return JsonResponse({"message": "Variants deleted"})


@require_POST
@vendor_required
def delete_variants_items(request, variant_id, item_id):
    item = get_object_or_404(
        store_models.VariantItem, id=item_id, variant_id=variant_id, variant__product__vendor=request.user
    )
    item.delete()
    return JsonResponse({"message": "Variant Item deleted"})


@require_POST
@vendor_required
def delete_product_image(request, product_id, image_id):
    image = get_object_or_404(
        store_models.Gallery, id=image_id, product_id=product_id, product__vendor=request.user
    )
    image.delete()
    return JsonResponse({"message": "Product Image deleted"})


@require_POST
@vendor_required
def delete_product(request, product_id):
    product = get_object_or_404(store_models.Product, id=product_id, vendor=request.user)
    try:
        product.delete()
    except ProtectedError:
        # Đơn hàng cũ còn tham chiếu tới sản phẩm, nên chỉ ngừng bán.
        store_models.Product.objects.filter(pk=product.pk).update(status="Disabled")
        messages.warning(request, "This product has existing orders, so it was disabled instead of deleted")
    else:
        messages.success(request, "Product deleted")
    return redirect("vendor:products")
