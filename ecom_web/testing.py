"""Hàm tạo dữ liệu dùng chung cho các file tests.py."""

from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from customer.models import Address
from store.models import Category, Order, OrderItem, Product
from userauths.models import Profile, User
from vendor.models import Vendor

PASSWORD = "StrongPass123!"


def make_customer(email="customer@example.com"):
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=PASSWORD)
    Profile.objects.create(user=user, user_type="Customer")
    return user


def make_vendor(email="vendor@example.com"):
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=PASSWORD)
    Profile.objects.create(user=user, user_type="Vendor")
    Vendor.objects.create(user=user, store_name=f"Shop {user.username}")
    return user


def make_product(vendor, **fields):
    category, _ = Category.objects.get_or_create(slug="phones", defaults={"title": "Phones"})
    defaults = {"name": "Phone", "description": "ok", "price": 100, "shipping": 5, "stock": 10, "category": category}
    return Product.objects.create(vendor=vendor, **{**defaults, **fields})


def make_order(customer, *products, payment_status="Paid", **address_fields):
    address = Address.objects.create(
        user=customer,
        **{"full_name": "Secret Buyer", "email": "buyer@example.com", "mobile": "+84 987 654 321",
           "address": "1 Secret Street", "city": "Hanoi", "country": "Vietnam", **address_fields},
    )
    order = Order.objects.create(customer=customer, address=address, payment_status=payment_status, total=100)
    for product in products:
        OrderItem.objects.create(
            order=order, product=product, vendor=product.vendor, qty=1, price=product.price,
            sub_total=product.price, total=product.price,
        )
        order.vendors.add(product.vendor)
    return order


def image_upload(name="photo.png", image_format="PNG", size=(20, 10), **save_options):
    output = BytesIO()
    Image.new("RGB", size, "red").save(output, format=image_format, **save_options)
    return SimpleUploadedFile(name, output.getvalue(), content_type=f"image/{image_format.lower()}")
