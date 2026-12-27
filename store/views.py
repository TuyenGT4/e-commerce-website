import json
import logging
from uuid import uuid4

import stripe
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import models
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from customer import models as customer_models
from plugin.form_errors import add_form_errors
from plugin.paginate_queryset import paginate_queryset
from plugin.rate_limit import rate_limit, user_or_ip
from store import forms as store_forms
from store import models as store_models
from store.services import cart as cart_service
from store.services import orders as order_service
from store.services import payments as payment_service
from store.services import pricing as pricing_service
from store.services import reviews as review_service
from store.services.errors import GatewayError, PaymentError, ServiceError

logger = logging.getLogger(__name__)

# Số mã tra cứu gần nhất được nhớ trong một phiên.
MAX_TRACKED_ITEMS = 20


def error_response(error):
    return JsonResponse({"error": str(error)}, status=error.status)


def get_own_order(request, order_id):
    return get_object_or_404(store_models.Order, order_id=order_id, customer=request.user)

HOME_PRODUCTS = 12


def published_products():
    products = store_models.Product.objects.filter(status="Published")
    return products.select_related("category").with_ratings().order_by("-id")

def index(request):
    # Chỉ sản phẩm mới nhất, để trang chủ không dài mãi. Xem hết ở /shop/.
    products = published_products()[:HOME_PRODUCTS]
    categories = store_models.Category.objects.all()
    
    context = {
        "products": products,
        "categories": categories,
    }
    return render(request, "store/index.html", context)

def shop(request):
    products_list = published_products()
    categories = store_models.Category.objects.annotate(
        product_count=models.Count("products", filter=models.Q(products__status="Published"))
    )
    colors = store_models.VariantItem.objects.filter(variant__name='Color').values('title', 'content').distinct()
    sizes = store_models.VariantItem.objects.filter(variant__name='Size').values('title', 'content').distinct()
    item_display = [
        {"id": "1", "value": 1},
        {"id": "2", "value": 2},
        {"id": "3", "value": 3},
        {"id": "40", "value": 40},
        {"id": "50", "value": 50},
        {"id": "100", "value": 100},
    ]

    ratings = [
        {"id": "1", "value": "★☆☆☆☆"},
        {"id": "2", "value": "★★☆☆☆"},
        {"id": "3", "value": "★★★☆☆"},
        {"id": "4", "value": "★★★★☆"},
        {"id": "5", "value": "★★★★★"},
    ]

    prices = [
        {"id": "lowest", "value": "Highest to Lowest"},
        {"id": "highest", "value": "Lowest to Highest"},
    ]


    logger.debug("Shop size options: %s", sizes)

    products = paginate_queryset(request, products_list, 10)

    context = {
        "products": products,
        "categories": categories,
         'colors': colors,
        'sizes': sizes,
        'item_display': item_display,
        'ratings': ratings,
        'prices': prices,
    }
    return render(request, "store/shop.html", context)

def category(request, id):
    category = get_object_or_404(store_models.Category, id=id)
    products_list = published_products().filter(category=category)

    query = request.GET.get("q")
    if query:
        products_list = products_list.filter(name__icontains=query)

    products = paginate_queryset(request, products_list, 10)

    context = {
        "products": products,
        "category": category,
    }
    return render(request, "store/category.html", context)

def product_detail(request, slug):
    return render_product_detail(request, get_object_or_404(published_products(), slug=slug))

def render_product_detail(request, product, review_form=None):
    """`review_form` là form vừa gửi bị lỗi, để khách không mất nội dung đã gõ."""
    product_stock_range = range(1, (product.stock or 0) + 1)

    related_products = published_products().filter(category=product.category).exclude(id=product.id)

    context = {
        "product": product,
        "product_stock_range": product_stock_range,
        "related_products": related_products,
        **review_context(request.user, product),
    }
    if review_form is None:
        return render(request, "store/product_detail.html", context)
    return render(request, "store/product_detail.html", {**context, "review_form": review_form}, status=400)

def review_context(user, product):
    own_review = None
    if user.is_authenticated:
        own_review = store_models.Review.objects.filter(user=user, product=product).first()
    return {
        "reviews": review_service.public_reviews(product),
        "own_review": own_review,
        "review_block_reason": "" if own_review else review_service.review_block_reason(user, product),
        "review_form": store_forms.ReviewForm(instance=own_review),
        "review_ratings": store_models.RATING,
    }

def redirect_to_reviews(product):
    return redirect(reverse("store:product_detail", args=[product.slug]) + "#reviews")

@require_POST
@login_required
@rate_limit("review", identify=user_or_ip)
def create_review(request, slug):
    product = get_object_or_404(published_products(), slug=slug)
    form = store_forms.ReviewForm(request.POST)
    if not form.is_valid():
        return render_product_detail(request, product, form)

    try:
        review_service.create_review(
            request.user, product, rating=form.cleaned_data["rating"], text=form.cleaned_data["review"]
        )
    except ServiceError as error:
        messages.warning(request, str(error))
    else:
        messages.success(request, "Thank you for your review")
    return redirect_to_reviews(product)

@require_POST
@login_required
@rate_limit("review", identify=user_or_ip)
def update_review(request, slug):
    product = get_object_or_404(published_products(), slug=slug)
    review = get_object_or_404(store_models.Review, user=request.user, product=product)
    form = store_forms.ReviewForm(request.POST, instance=review)
    if not form.is_valid():
        return render_product_detail(request, product, form)

    # Chỉ ghi hai cột này, để không đè lên reply của vendor hay active do admin vừa đổi.
    review.save(update_fields=["rating", "review"])
    messages.success(request, "Your review has been updated")
    return redirect_to_reviews(product)

def cart_response(message, cart_id, item=None):
    summary = cart_service.cart_summary(cart_id)
    data = {
        "message": message,
        "total_cart_items": summary["count"],
        "cart_sub_total": f"{summary['sub_total']:,.2f}",
    }
    if item is not None:
        data["item_sub_total"] = f"{item.sub_total:,.2f}"
    return JsonResponse(data)

@require_POST
def add_to_cart(request):
    form = store_forms.CartItemForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"error": "Invalid quantity or product"}, status=400)

    cart_id = cart_service.get_or_create_cart_id(request)
    try:
        item, created = cart_service.set_cart_item(
            cart_id=cart_id,
            product_id=form.cleaned_data["id"],
            qty=form.cleaned_data["qty"],
            size=form.cleaned_data["size"],
            color=form.cleaned_data["color"],
            user=request.user if request.user.is_authenticated else None,
        )
    except ServiceError as error:
        return error_response(error)
    return cart_response("Item added to cart" if created else "Cart updated", cart_id, item)

@require_POST
def update_cart_item(request):
    form = store_forms.UpdateCartItemForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"error": "Invalid quantity or item"}, status=400)

    cart_id = cart_service.get_cart_id(request)
    try:
        item = cart_service.update_item_quantity(cart_id=cart_id, **form.cleaned_data)
    except ServiceError as error:
        return error_response(error)
    return cart_response("Cart updated", cart_id, item)

@require_POST
def delete_cart_item(request):
    form = store_forms.DeleteCartItemForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"error": "Invalid item"}, status=400)

    cart_id = cart_service.get_cart_id(request)
    try:
        cart_service.delete_item(cart_id=cart_id, item_id=form.cleaned_data["item_id"])
    except ServiceError as error:
        return error_response(error)
    return cart_response("Item deleted", cart_id)

@never_cache  # Bấm Back phải lấy lại trang, nếu không form gửi idempotency_key của đơn cũ.
def cart(request):
    cart_id = cart_service.get_cart_id(request)
    items = cart_service.refresh_cart(cart_id)
    if not items:
        messages.warning(request, "No item in cart")
        return redirect("store:index")

    addresses = None
    if request.user.is_authenticated:
        addresses = customer_models.Address.objects.filter(user=request.user)

    context = {
        "items": items,
        "cart_sub_total": cart_service.cart_summary(cart_id)["sub_total"],
        "addresses": addresses,
        # Mỗi lần mở giỏ là một ý định đặt hàng mới, còn bấm đúp thì gửi cùng một khóa.
        "idempotency_key": uuid4().hex,
    }
    return render(request, "store/cart.html", context)

@require_POST
@login_required
def create_order(request):
    form = store_forms.CreateOrderForm(request.user, request.POST)
    if not form.is_valid():
        messages.warning(request, "Please select an address to continue")
        return redirect("store:cart")

    try:
        order = order_service.create_order(
            customer=request.user,
            cart_id=cart_service.get_cart_id(request),
            address=form.cleaned_data["address"],
            idempotency_key=form.cleaned_data["idempotency_key"],
        )
    except ServiceError as error:
        messages.warning(request, str(error))
        return redirect("store:cart")
    return redirect("store:checkout", order.order_id)

@require_POST
@login_required
def restore_cart(request, order_id):
    """Hủy đơn chưa trả tiền và đưa hàng về giỏ, dùng cho cả "sửa đơn" và "thanh toán lại"."""
    order = get_own_order(request, order_id)
    try:
        if order.payment_status != "Paid":
            payment_service.close_stripe_session(order)
        skipped = order_service.restore_cart(order, cart_id=cart_service.get_or_create_cart_id(request))
    except ServiceError as error:
        messages.warning(request, str(error))
        return redirect("store:payment_status", order.order_id)

    if skipped:
        messages.warning(request, "Some items are no longer available and were not added back to your cart")
    return redirect("store:cart")

@login_required
@rate_limit("coupon_apply", identify=user_or_ip)
def coupon_apply(request, order_id):
    order = get_own_order(request, order_id)
    if request.method != "POST":
        return redirect("store:checkout", order.order_id)

    form = store_forms.CouponApplyForm(request.POST)
    if not form.is_valid():
        add_form_errors(request, form)
        return redirect("store:checkout", order.order_id)

    try:
        if order.payment_status == "Processing":
            # Phiên Stripe đang mở mang số tiền cũ.
            payment_service.close_stripe_session(order)
        pricing_service.apply_coupon(
            order_id=order.order_id, customer=request.user, code=form.cleaned_data["coupon_code"]
        )
    except ServiceError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Coupon Activated")
    return redirect("store:checkout", order.order_id)

@login_required
def checkout(request, order_id):
    order = get_own_order(request, order_id)
    if order.payment_status != "Processing":
        return redirect("store:payment_status", order.order_id)

    context = {
        "order": order,
        "paypal_client_id": settings.PAYPAL_CLIENT_ID,
    }
    return render(request, "store/checkout.html", context)

@require_POST
@login_required
def stripe_payment(request, order_id):
    order = get_own_order(request, order_id)
    verify_url = request.build_absolute_uri(reverse("store:stripe_payment_verify", args=[order.order_id]))
    try:
        session = payment_service.create_stripe_session(
            order,
            success_url=verify_url + "?session_id={CHECKOUT_SESSION_ID}",
            cancel_url=request.build_absolute_uri(reverse("store:checkout", args=[order.order_id])),
        )
    except PaymentError as error:
        return error_response(error)
    return JsonResponse({"sessionId": session["id"], "url": session["url"]})

@login_required
def stripe_payment_verify(request, order_id):
    """Trang Stripe chuyển khách về. Webhook thường đã ghi kết quả, nếu chưa thì hỏi lại Stripe."""
    order = get_own_order(request, order_id)
    session_id = request.GET.get("session_id")
    if order.payment_status != "Paid" and session_id:
        try:
            payment_service.verify_stripe_session(order, session_id)
        except PaymentError as error:
            messages.error(request, str(error))
    return redirect("store:payment_status", order.order_id)

@require_POST
@login_required
def paypal_create_order(request, order_id):
    order = get_own_order(request, order_id)
    try:
        return JsonResponse({"paypal_order_id": payment_service.create_paypal_order(order)})
    except PaymentError as error:
        return error_response(error)

@require_POST
@login_required
def paypal_capture_order(request, order_id):
    order = get_own_order(request, order_id)
    try:
        order = payment_service.capture_paypal_order(order, request.POST.get("paypal_order_id", ""))
    except PaymentError as error:
        return error_response(error)
    return JsonResponse({
        "payment_status": order.payment_status,
        "redirect_url": reverse("store:payment_status", args=[order.order_id]),
    })

def handle_webhook(handler, event):
    """
    200 khi sự kiện đã được xử lý hoặc không thể khớp với đơn (gửi lại cũng vô ích).
    503 khi cổng thanh toán tạm thời không trả lời, để cổng gửi lại sau.
    """
    try:
        handler(event)
    except GatewayError:
        return HttpResponse(status=503)
    except PaymentError as error:
        logger.warning("Payment webhook ignored: %s", error)
    return HttpResponse(status=200)

# Webhook do máy chủ của cổng thanh toán gọi nên không có CSRF token. Chữ ký thay cho CSRF.
@csrf_exempt
@require_POST
def stripe_webhook(request):
    if not settings.STRIPE_WEBHOOK_SECRET:
        # Khóa rỗng thì ai cũng ký được, nên phải từ chối.
        logger.error("STRIPE_WEBHOOK_SECRET is not configured")
        return HttpResponse(status=503)
    try:
        event = stripe.Webhook.construct_event(
            request.body, request.headers.get("Stripe-Signature", ""), settings.STRIPE_WEBHOOK_SECRET
        )
    except (ValueError, stripe.SignatureVerificationError):
        return HttpResponse(status=400)
    return handle_webhook(payment_service.handle_stripe_event, payment_service.as_dict(event))

@csrf_exempt
@require_POST
def paypal_webhook(request):
    if not settings.PAYPAL_WEBHOOK_ID:
        logger.error("PAYPAL_WEBHOOK_ID is not configured")
        return HttpResponse(status=503)
    try:
        event = json.loads(request.body)
    except ValueError:
        return HttpResponse(status=400)
    try:
        if not isinstance(event, dict) or not payment_service.is_valid_paypal_webhook(request.headers, request.body):
            return HttpResponse(status=400)
    except GatewayError:
        return HttpResponse(status=503)
    return handle_webhook(payment_service.handle_paypal_event, event)

@login_required
def payment_status(request, order_id):
    # Trạng thái luôn đọc từ database, không nhận từ URL.
    return render(request, "store/payment_status.html", {"order": get_own_order(request, order_id)})

def products_with_variant(contents):
    return store_models.VariantItem.objects.filter(content__in=contents).values("variant__product")

def filter_products(request):
    products = published_products()

    # Get filters from the AJAX request
    categories = store_forms.valid_ids(request.GET.getlist('categories[]'))
    rating = store_forms.valid_ids(request.GET.getlist('rating[]'))
    sizes = request.GET.getlist('sizes[]')
    colors = request.GET.getlist('colors[]')
    price_order = request.GET.get('prices')
    search_filter = request.GET.get('searchFilter')
    display = store_forms.valid_ids([request.GET.get('display', '')])

    # Không log nội dung ô tìm kiếm vì người dùng có thể gõ thông tin cá nhân.
    logger.debug(
        "Filter products: categories=%r rating=%r sizes=%r colors=%r price_order=%r has_search=%s display=%r",
        categories, rating, sizes, colors, price_order, bool(search_filter), display,
    )

   
    # Apply category filtering
    if categories:
        products = products.filter(category__id__in=categories)

    # Apply rating filtering
    if rating:
        reviews = store_models.Review.objects.filter(rating__in=rating, active=True)
        products = products.filter(pk__in=reviews.values("product"))

    # Apply size filtering
    if sizes:
        products = products.filter(pk__in=products_with_variant(sizes))

    # Apply color filtering
    if colors:
        products = products.filter(pk__in=products_with_variant(colors))

    # Apply price ordering
    if price_order == 'lowest':
        products = products.order_by('-price')
    elif price_order == 'highest':
        products = products.order_by('price')

    # Apply search filter
    if search_filter:
        products = products.filter(name__icontains=search_filter)

    if display:
        products = products[:display[0]]

    products = list(products)

    # Render the filtered products as HTML using render_to_string
    html = render_to_string('partials/_store.html', {'products': products})

    return JsonResponse({'html': html, 'product_count': len(products)})

def find_tracked_items(code):
    """tracking_id do vendor tự nhập, nên một mã có thể khớp nhiều món."""
    return (
        store_models.OrderItem.objects
        .filter(models.Q(item_id=code) | models.Q(tracking_id=code))
        .select_related("order__customer", "product")
    )

@rate_limit("order_tracker")
def order_tracker_page(request):
    form = store_forms.OrderTrackerForm(request.POST or None)

    if request.method == "POST":
        if form.is_valid():
            contact = form.cleaned_data["contact"]
            for item in find_tracked_items(form.cleaned_data["item_id"]):
                if store_forms.contact_matches_order(contact, item.order):
                    # Lưu trong session để email/SĐT không phải nằm trên URL.
                    tracked = [pk for pk in request.session.get("tracked_items", []) if pk != item.pk]
                    request.session["tracked_items"] = [*tracked, item.pk][-MAX_TRACKED_ITEMS:]
                    return redirect("store:order_tracker_detail", item.item_id)
            # Cùng một thông báo cho mã sai và thông tin sai, để không lộ mã nào tồn tại.
            messages.error(request, "No order matches these details")
        else:
            add_form_errors(request, form)

    return render(request, "store/order_tracker_page.html", {"form": form})

def order_tracker_detail(request, item_id):
    """Chỉ hiện cho chủ đơn, hoặc phiên đã nhập đúng email/SĐT ở order_tracker_page."""
    tracked = request.session.get("tracked_items", [])
    for item in find_tracked_items(item_id):
        is_owner = request.user.is_authenticated and item.order.customer_id == request.user.pk
        if is_owner or item.pk in tracked:
            return render(request, "store/order_tracker.html", {"item": item})

    messages.error(request, "Enter the email or phone number used for this order to track it")
    return redirect("store:order_tracker_page")

def about(request):
    return render(request, "pages/about.html")

@rate_limit("contact")
def contact(request):
    form = store_forms.ContactForm(request.POST or None)

    if request.method == "POST":
        if form.is_valid():
            form.save()
            messages.success(request, "Message sent successfully")
            return redirect("store:contact")
        add_form_errors(request, form)
    return render(request, "pages/contact.html", {"form": form})

def faqs(request):
    return render(request, "pages/faqs.html")

def privacy_policy(request):
    return render(request, "pages/privacy_policy.html")

def terms_conditions(request):
    return render(request, "pages/terms_conditions.html")
