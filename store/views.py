from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import models
from django.conf import settings
from django.urls import reverse
from django.template.loader import render_to_string
from django.core.mail import EmailMultiAlternatives

from decimal import Decimal
import logging

import requests
import stripe
from plugin.service_fee import calculate_service_fee

from plugin.form_errors import add_form_errors
from plugin.paginate_queryset import paginate_queryset
from plugin.rate_limit import rate_limit, user_or_ip
from store import forms as store_forms
from store import models as store_models
from customer import models as customer_models
from userauths import models as userauths_models
from plugin.tax_calculation import tax_calculation


logger = logging.getLogger(__name__)

stripe.api_key = settings.STRIPE_SECRET_KEY

# Số mã tra cứu gần nhất được nhớ trong một phiên.
MAX_TRACKED_ITEMS = 20

def clear_cart_items(request):
    cart_id = request.session.get('cart_id')
    if cart_id:
        store_models.Cart.objects.filter(cart_id=cart_id).delete()

def index(request):
    products = store_models.Product.objects.filter(status="Published")
    categories = store_models.Category.objects.all()
    
    context = {
        "products": products,
        "categories": categories,
    }
    return render(request, "store/index.html", context)

def shop(request):
    products_list = store_models.Product.objects.filter(status="Published")
    categories = store_models.Category.objects.all()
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
        "products_list": products_list,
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
    products_list = store_models.Product.objects.filter(status="Published", category=category)

    query = request.GET.get("q")
    if query:
        products_list = products_list.filter(name__icontains=query)

    products = paginate_queryset(request, products_list, 10)

    context = {
        "products": products,
        "products_list": products_list,
        "category": category,
    }
    return render(request, "store/category.html", context)

def vendors(request):
    vendors = userauths_models.Profile.objects.filter(user_type="Vendor")
    
    context = {
        "vendors": vendors
    }
    return render(request, "store/vendors.html", context)

def product_detail(request, slug):
    product = get_object_or_404(store_models.Product, status="Published", slug=slug)
    product_stock_range = range(1, (product.stock or 0) + 1)

    related_products = store_models.Product.objects.filter(status="Published", category=product.category).exclude(id=product.id)

    context = {
        "product": product,
        "product_stock_range": product_stock_range,
        "related_products": related_products,
    }
    return render(request, "store/product_detail.html", context)

@require_POST
def add_to_cart(request):
    form = store_forms.CartItemForm(request.POST)
    if not form.is_valid():
        missing = any(not request.POST.get(name) for name in ("id", "qty", "cart_id"))
        error = "No color or size selected" if missing else "Invalid quantity or product"
        return JsonResponse({"error": error}, status=400)

    id = form.cleaned_data["id"]
    qty = form.cleaned_data["qty"]
    color = form.cleaned_data["color"]
    size = form.cleaned_data["size"]
    cart_id = form.cleaned_data["cart_id"]

    request.session['cart_id'] = cart_id

    # Try to fetch the product, return an error if it doesn't exist
    try:
        product = store_models.Product.objects.get(status="Published", id=id)
    except store_models.Product.DoesNotExist:
        return JsonResponse({"error": "Product not found"}, status=404)

    # Check if the item is already in the cart
    existing_cart_item = store_models.Cart.objects.filter(cart_id=cart_id, product=product).first()

    # Check if quantity that user is adding exceed item stock qty
    if qty > (product.stock or 0):
        return JsonResponse({"error": "Qty exceed current stock amount"}, status=404)

    # If the item is not in the cart, create a new cart entry
    if not existing_cart_item:
        cart = store_models.Cart()
        cart.product = product
        cart.qty = qty
        cart.price = product.price
        cart.color = color
        cart.size = size
        cart.sub_total = Decimal(product.price) * Decimal(qty)
        cart.shipping = Decimal(product.shipping) * Decimal(qty)
        cart.total = cart.sub_total + cart.shipping
        cart.user = request.user if request.user.is_authenticated else None
        cart.cart_id = cart_id
        cart.save()

        message = "Item added to cart"
    else:
        # If the item exists in the cart, update the existing entry
        existing_cart_item.color = color
        existing_cart_item.size = size
        existing_cart_item.qty = qty
        existing_cart_item.price = product.price
        existing_cart_item.sub_total = Decimal(product.price) * Decimal(qty)
        existing_cart_item.shipping = Decimal(product.shipping) * Decimal(qty)
        existing_cart_item.total = existing_cart_item.sub_total +  existing_cart_item.shipping
        existing_cart_item.user = request.user if request.user.is_authenticated else None
        existing_cart_item.cart_id = cart_id
        existing_cart_item.save()

        message = "Cart updated"

    # Count the total number of items in the cart
    total_cart_items = store_models.Cart.objects.filter(cart_id=cart_id)
    cart_sub_total = store_models.Cart.objects.filter(cart_id=cart_id).aggregate(sub_total = models.Sum("sub_total"))['sub_total']

    # Return the response with the cart update message and total cart items
    return JsonResponse({
        "message": message ,
        "total_cart_items": total_cart_items.count(),
        "cart_sub_total": "{:,.2f}".format(cart_sub_total),
        "item_sub_total": "{:,.2f}".format(existing_cart_item.sub_total) if existing_cart_item else "{:,.2f}".format(cart.sub_total) 
    })

def cart(request):
    if "cart_id" in request.session:
        cart_id = request.session['cart_id']
    else:
        cart_id = None

    items = store_models.Cart.objects.filter(cart_id=cart_id)
    cart_sub_total = store_models.Cart.objects.filter(cart_id=cart_id).aggregate(sub_total = models.Sum("sub_total"))['sub_total']
    
    addresses = None
    if request.user.is_authenticated:
        addresses = customer_models.Address.objects.filter(user=request.user)

    if not items:
        messages.warning(request, "No item in cart")
        return redirect("store:index")

    context = {
        "items": items,
        "cart_sub_total": cart_sub_total,
        "addresses": addresses,
    }
    return render(request, "store/cart.html", context)

@require_POST
def delete_cart_item(request):
    form = store_forms.DeleteCartItemForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"error": "Item or Product id not found"}, status=400)

    # Chỉ xóa trong giỏ của phiên hiện tại, không tin cart_id do client gửi.
    cart_id = request.session.get("cart_id")
    item = store_models.Cart.objects.filter(id=form.cleaned_data["item_id"], cart_id=cart_id).first()
    if not cart_id or item is None:
        return JsonResponse({"error": "Item not found"}, status=404)
    item.delete()

    # Count the total number of items in the cart
    total_cart_items = store_models.Cart.objects.filter(cart_id=cart_id)
    cart_sub_total = store_models.Cart.objects.filter(cart_id=cart_id).aggregate(sub_total = models.Sum("sub_total"))['sub_total']

    return JsonResponse({
        "message": "Item deleted",
        "total_cart_items": total_cart_items.count(),
        "cart_sub_total": "{:,.2f}".format(cart_sub_total) if cart_sub_total else 0.00
    })

@require_POST
@login_required
def create_order(request):
    form = store_forms.CreateOrderForm(request.user, request.POST)
    if not form.is_valid():
        messages.warning(request, "Please select an address to continue")
        return redirect("store:cart")
    address = form.cleaned_data["address"]

    cart_id = request.session.get('cart_id')
    items = store_models.Cart.objects.filter(cart_id=cart_id)
    if not cart_id or not items:
        messages.warning(request, "No item in cart")
        return redirect("store:index")

    cart_sub_total = items.aggregate(sub_total = models.Sum("sub_total"))['sub_total']
    cart_shipping_total = items.aggregate(shipping = models.Sum("shipping"))['shipping']

    order = store_models.Order()
    order.sub_total = cart_sub_total
    order.customer = request.user
    order.address = address
    order.shipping = cart_shipping_total
    order.tax = tax_calculation(address.country, cart_sub_total)
    order.total = order.sub_total + order.shipping + Decimal(order.tax)
    order.service_fee = calculate_service_fee(order.total)
    order.total += order.service_fee
    order.save()

    for i in items:
        store_models.OrderItem.objects.create(
            order=order,
            product=i.product,
            qty=i.qty,
            color=i.color,
            size=i.size,
            price=i.price,
            sub_total=i.sub_total,
            shipping=i.shipping,
            tax=tax_calculation(address.country, i.sub_total),
            total=i.total,
            initial_total=i.total,
            vendor=i.product.vendor
        )

        order.vendors.add(i.product.vendor)

    return redirect("store:checkout", order.order_id)

@login_required
@rate_limit("coupon_apply", identify=user_or_ip)
def coupon_apply(request, order_id):
    logger.debug("Applying coupon to order %s", order_id)

    order = get_object_or_404(store_models.Order, order_id=order_id, customer=request.user)
    order_items = store_models.OrderItem.objects.filter(order=order)

    if request.method == 'POST':
        if order.payment_status == "Paid":
            messages.error(request, "This order has already been paid")
            return redirect("store:checkout", order.order_id)

        form = store_forms.CouponApplyForm(request.POST)
        if not form.is_valid():
            add_form_errors(request, form)
            return redirect("store:checkout", order.order_id)
        coupon_code = form.cleaned_data["coupon_code"]

        # Nhiều vendor có thể đặt trùng mã, nên chỉ tìm trong các vendor có hàng trong đơn.
        coupon = store_models.Coupon.objects.filter(
            code=coupon_code, vendor__in=order_items.values("product__vendor")
        ).order_by("id").first()
        if coupon is None:
            messages.error(request, "Coupon does not exist")
            return redirect("store:checkout", order.order_id)
        
        if coupon in order.coupons.all():
            messages.warning(request, "Coupon already activated")
            return redirect("store:checkout", order.order_id)
        else:
            # Assuming coupon applies to specific vendor items, not globally
            total_discount = 0
            for item in order_items:
                if coupon.vendor == item.product.vendor and coupon not in item.coupon.all():
                    item_discount = item.total * coupon.discount / 100  # Discount for this item
                    total_discount += item_discount

                    item.coupon.add(coupon) 
                    item.total -= item_discount
                    item.saved += item_discount
                    item.save()

            # Apply total discount to the order after processing all items
            if total_discount > 0:
                order.coupons.add(coupon)
                order.total -= total_discount
                order.sub_total -= total_discount
                order.saved += total_discount
                order.save()
        
        messages.success(request, "Coupon Activated")

    return redirect("store:checkout", order.order_id)

@login_required
def checkout(request, order_id):
    order = get_object_or_404(store_models.Order, order_id=order_id, customer=request.user)
    
    context = {
        "order": order,
        "stripe_public_key": settings.STRIPE_PUBLIC_KEY,
        "paypal_client_id": settings.PAYPAL_CLIENT_ID,
    }

    return render(request, "store/checkout.html", context)

@csrf_exempt
def stripe_payment(request, order_id):
    order = store_models.Order.objects.get(order_id=order_id)
    stripe.api_key = settings.STRIPE_SECRET_KEY

    checkout_session = stripe.checkout.Session.create(
        customer_email = order.address.email,
        payment_method_types=['card'],
        line_items = [
            {
                'price_data': {
                    'currency': 'USD',
                    'product_data': {
                        'name': order.address.full_name
                    },
                    'unit_amount': int(order.total * 100)
                },
                'quantity': 1
            }
        ],
        mode = 'payment',
        success_url = request.build_absolute_uri(reverse("store:stripe_payment_verify", args=[order.order_id])) + "?session_id={CHECKOUT_SESSION_ID}" + "&payment_method=Stripe",
        cancel_url = request.build_absolute_uri(reverse("store:stripe_payment_verify", args=[order.order_id]))
    )

    logger.info("Stripe checkout session created for order %s", order.order_id)
    return JsonResponse({"sessionId": checkout_session.id})

def stripe_payment_verify(request, order_id):
    order = store_models.Order.objects.get(order_id=order_id)

    session_id = request.GET.get("session_id")
    if not session_id:
        return redirect(f"/payment_status/{order.order_id}/?payment_status=failed")
    session = stripe.checkout.Session.retrieve(session_id)

    if session.payment_status == "paid":
        if order.payment_status == "Processing":
            order.payment_status = "Paid"
            order.payment_method = "Stripe"
            order.save()
            clear_cart_items(request)
            customer_models.Notifications.objects.create(type="New Order", user=request.user)
            customer_merge_data = {
                'order': order,
                'order_items': order.order_items(),
            }
            subject = "New Order!"
            text_body = render_to_string("email/order/customer/customer_new_order.txt", customer_merge_data)
            html_body = render_to_string("email/order/customer/customer_new_order.html", customer_merge_data)

            msg = EmailMultiAlternatives(
                subject=subject, from_email=settings.FROM_EMAIL,
                to=[order.address.email], body=text_body
            )
            msg.attach_alternative(html_body, "text/html")
            msg.send()

            # Send Order Emails to Vendors
            for item in order.order_items():
                
                vendor_merge_data = {
                    'item': item,
                }
                subject = "New Order!"
                text_body = render_to_string("email/order/vendor/vendor_new_order.txt", vendor_merge_data)
                html_body = render_to_string("email/order/vendor/vendor_new_order.html", vendor_merge_data)

                msg = EmailMultiAlternatives(
                    subject=subject, from_email=settings.FROM_EMAIL,
                    to=[item.vendor.email], body=text_body
                )
                msg.attach_alternative(html_body, "text/html")
                msg.send()

            return redirect(f"/payment_status/{order.order_id}/?payment_status=paid")
    
    return redirect(f"/payment_status/{order.order_id}/?payment_status=failed")
    
def get_paypal_access_token():
    token_url = 'https://api.sandbox.paypal.com/v1/oauth2/token'
    data = {'grant_type': 'client_credentials'}
    auth = (settings.PAYPAL_CLIENT_ID, settings.PAYPAL_SECRET_ID)
    response = requests.post(token_url, data=data, auth=auth)

    if response.status_code == 200:
        return response.json()['access_token']
    else:
        raise Exception(f'Failed to get access token from PayPal. Status code: {response.status_code}') 

def paypal_payment_verify(request, order_id):
    order = store_models.Order.objects.get(order_id=order_id)

    transaction_id = request.GET.get("transaction_id")
    if not transaction_id:
        return redirect(f"/payment_status/{order.order_id}/?payment_status=failed")
    paypal_api_url = f'https://api-m.sandbox.paypal.com/v2/checkout/orders/{transaction_id}'
    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {get_paypal_access_token()}',
    }
    response = requests.get(paypal_api_url, headers=headers)

    if response.status_code == 200:
        paypal_order_data = response.json()
        paypal_payment_status = paypal_order_data['status']
        if paypal_payment_status == 'COMPLETED':
            if order.payment_status == "Processing":
                order.payment_status = "Paid"
                payment_method = request.GET.get("payment_method")
                order.payment_method = payment_method
                order.save()
                clear_cart_items(request)
            return redirect(f"/payment_status/{order.order_id}/?payment_status=paid")
        return redirect(f"/payment_status/{order.order_id}/?payment_status=failed")
    else:
        return redirect(f"/payment_status/{order.order_id}/?payment_status=failed")

@login_required
def payment_status(request, order_id):
    order = get_object_or_404(store_models.Order, order_id=order_id, customer=request.user)
    payment_status = request.GET.get("payment_status")

    context = {
        "order": order,
        "payment_status": payment_status
    }
    return render(request, "store/payment_status.html", context)

def filter_products(request):
    products = store_models.Product.objects.filter(status="Published")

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
        products = products.filter(reviews__rating__in=rating).distinct()

    

    # Apply size filtering
    if sizes:
        products = products.filter(variant__variant_items__content__in=sizes).distinct()

    # Apply color filtering
    if colors:
        products = products.filter(variant__variant_items__content__in=colors).distinct()

    # Apply price ordering
    if price_order == 'lowest':
        products = products.order_by('-price')
    elif price_order == 'highest':
        products = products.order_by('price')

    # Apply search filter
    if search_filter:
        products = products.filter(name__icontains=search_filter)

    if display:
        products = products.filter()[:display[0]]


    # Render the filtered products as HTML using render_to_string
    html = render_to_string('partials/_store.html', {'products': products})

    return JsonResponse({'html': html, 'product_count': products.count()})

def find_tracked_items(code):
    """item_id không unique và tracking_id do vendor tự nhập, nên một mã có thể khớp nhiều món."""
    return (
        store_models.OrderItem.objects
        .filter(models.Q(item_id=code) | models.Q(tracking_id=code))
        .select_related("order__address", "order__customer", "product")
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