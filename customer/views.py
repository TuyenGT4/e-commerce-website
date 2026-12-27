from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.contrib import messages
from django.db import models
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST

from plugin.form_errors import add_form_errors
from plugin.paginate_queryset import paginate_queryset
from plugin.rate_limit import rate_limit, user_or_ip
from store import models as store_models
from store.services.reviews import add_review_state
from customer import forms as customer_forms
from customer import models as customer_models
from userauths.forms import ProfileForm
from userauths.models import Profile
from userauths.views import handle_change_password

ORDERS_PER_PAGE = 10

def get_customer_orders(customer):
    items = store_models.OrderItem.objects.select_related("product__vendor__profile")
    return (
        store_models.Order.objects
        .filter(customer=customer)
        .prefetch_related(models.Prefetch("orderitem_set", queryset=items))
    )

@login_required
def dashboard(request):
    orders = paginate_queryset(request, get_customer_orders(request.user), ORDERS_PER_PAGE)
    paid_orders = store_models.Order.objects.filter(customer=request.user, payment_status="Paid")
    total_spent = paid_orders.aggregate(total=models.Sum("total"))["total"]
    notis = customer_models.Notifications.objects.filter(user=request.user, seen=False)

    context = {
        "orders": orders,
        "total_spent": total_spent,
        "notis": notis,
    }

    return render(request, "customer/dashboard.html", context)

@login_required
def orders(request):
    orders = paginate_queryset(request, get_customer_orders(request.user), ORDERS_PER_PAGE)

    context = {
        "orders": orders,
    }

    return render(request, "customer/orders.html", context)

@login_required
def order_detail(request, order_id):
    order = get_object_or_404(get_customer_orders(request.user), order_id=order_id)
    add_review_state(request.user, order.order_items())

    context = {
        "order": order,
    }

    return render(request, "customer/order_detail.html", context)

@login_required
def order_item_detail(request, order_id, item_id):
    order = get_object_or_404(store_models.Order, customer=request.user, order_id=order_id)
    item = get_object_or_404(store_models.OrderItem, order=order, item_id=item_id)
    add_review_state(request.user, [item])
    
    context = {
        "order": order,
        "item": item,
    }

    return render(request, "customer/order_item_detail.html", context)



@login_required
def wishlist(request):
    products = store_models.Product.objects.select_related("category").with_ratings()
    wishlist_list = (
        customer_models.Wishlist.objects
        .filter(user=request.user)
        .order_by("-id")
        .prefetch_related(models.Prefetch("product", queryset=products))
    )
    wishlist = paginate_queryset(request, wishlist_list, 6)

    context = {
        "wishlist": wishlist,
    }

    return render(request, "customer/wishlist.html", context)

@require_POST
@login_required
def remove_from_wishlist(request, id):
    wishlist = get_object_or_404(customer_models.Wishlist, user=request.user, id=id)
    wishlist.delete()
    
    messages.success(request, "item removed from wishlist")
    return redirect("customer:wishlist")


@require_POST
def add_to_wishlist(request, id):
    if request.user.is_authenticated:
        product = get_object_or_404(store_models.Product, id=id, status="Published")
        customer_models.Wishlist.objects.get_or_create(product=product, user=request.user)
        wishlist = customer_models.Wishlist.objects.filter(user=request.user)
        return JsonResponse({"message": "Item added to wishlist", "wishlist_count": wishlist.count()})
    else:
        return JsonResponse({"message": "User is not logged in", "wishlist_count": "0"})




@login_required
def notis(request):
    notis_list = customer_models.Notifications.objects.filter(user=request.user, seen=False).order_by("-id")
    notis = paginate_queryset(request, notis_list, 10)

    context = {
        "notis": notis,
        "notis_list": notis_list,
    }
    return render(request, "customer/notis.html", context)

@require_POST
@login_required
def mark_noti_seen(request, id):
    noti = get_object_or_404(customer_models.Notifications, user=request.user, id=id)
    noti.seen = True
    noti.save()

    messages.success(request, "Notification marked as seen")
    return redirect("customer:notis")


@login_required
def addresses(request):
    addresses = customer_models.Address.objects.filter(user=request.user)
    context = {
        "addresses": addresses,
    }

    return render(request, "customer/addresses.html", context)

@login_required
def address_detail(request, id):
    address = get_object_or_404(customer_models.Address, user=request.user, id=id)
    form = customer_forms.AddressForm(request.POST or None, instance=address)

    if request.method == "POST":
        if form.is_valid():
            form.save()
            messages.success(request, "Address updated")
            return redirect("customer:address_detail", address.id)
        add_form_errors(request, form)

    return render(request, "customer/address_detail.html", {"form": form})

@login_required
def address_create(request):
    form = customer_forms.AddressForm(request.POST or None)

    if request.method == "POST":
        if form.is_valid():
            address = form.save(commit=False)
            address.user = request.user
            address.save()
            messages.success(request, "Address created")
            return redirect("customer:addresses")
        add_form_errors(request, form)

    return render(request, "customer/address_create.html", {"form": form})

@require_POST
@login_required
def delete_address(request, id):
    address = get_object_or_404(customer_models.Address, user=request.user, id=id)
    address.delete()
    messages.success(request, "Address deleted")
    return redirect("customer:addresses")

@login_required
def profile(request):
    # Signal đã tạo Profile. get_or_create phòng trường hợp Profile bị xóa trong trang quản trị.
    profile, _ = Profile.objects.get_or_create(user=request.user)

    if request.method == "POST":
        form = ProfileForm(request.POST, request.FILES, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, "Profile Updated Successfully")
        else:
            add_form_errors(request, form)
        return redirect("customer:profile")
    
    context = {
        'profile':profile,
    }
    return render(request, "customer/profile.html", context)

@login_required
@rate_limit("change_password", identify=user_or_ip)
def change_password(request):
    return handle_change_password(
        request,
        template="customer/change_password.html",
        form_url="customer:change_password",
        success_url="customer:profile",
    )
