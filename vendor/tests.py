from io import BytesIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from customer.models import Notifications as CustomerNotifications
from ecom_web.testing import image_upload, make_customer, make_order, make_product, make_vendor
from plugin.image_upload import process_uploaded_image
from store.models import Coupon, Gallery, OrderItem, Product, Review, Variant, VariantItem
from userauths.models import Profile, User
from vendor import views as vendor_views
from vendor.models import Notifications
from vendor.urls import urlpatterns


def vendor_url(name, *args):
    return reverse(f"vendor:{name}", args=args)


class VendorTestCase(TestCase):
    """Vendor A sở hữu dữ liệu, vendor B là kẻ tấn công."""

    def setUp(self):
        self.vendor_a = make_vendor("a@example.com")
        self.vendor_b = make_vendor("b@example.com")
        self.customer = make_customer()
        self.product = make_product(self.vendor_a)
        self.gallery = Gallery.objects.create(product=self.product, image="images/a.png")
        self.variant = Variant.objects.create(product=self.product, name="Color")
        self.item = VariantItem.objects.create(variant=self.variant, title="Red", content="red")

    def product_data(self, **overrides):
        data = {
            "name": "Phone", "category": self.product.category_id, "description": "<p>Good</p>",
            "price": "10.50", "regular_price": "20", "shipping": "1", "stock": "3",
        }
        return {**data, **overrides}

    def delete_urls(self):
        return [
            vendor_url("delete_product", self.product.id),
            vendor_url("delete_product_image", self.product.id, self.gallery.id),
            vendor_url("delete_variants", self.product.id, self.variant.id),
            vendor_url("delete_variants_items", self.variant.id, self.item.id),
        ]

    def assert_nothing_deleted(self):
        for obj in (self.product, self.gallery, self.variant, self.item):
            self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists(), obj._meta.label)


class VendorAccessTests(VendorTestCase):
    def all_vendor_urls(self):
        # Lấy từ urlpatterns để view mới thêm sau này cũng bị kiểm tra.
        for pattern in urlpatterns:
            kwargs = dict.fromkeys(pattern.pattern.converters, 1)
            yield reverse(f"vendor:{pattern.name}", kwargs=kwargs)

    def assert_blocked_everywhere(self, check):
        urls = list(self.all_vendor_urls())
        self.assertEqual(len(urls), 23)
        for url in urls:
            with self.subTest(url=url):
                check(self.client.post(url))

    def test_anonymous_is_sent_to_login_from_every_vendor_url(self):
        self.assert_blocked_everywhere(
            lambda response: self.assertRedirects(
                response, f"{reverse('userauths:sign-in')}?next={response.wsgi_request.path}"
            )
        )

    def test_customer_gets_403_from_every_vendor_url(self):
        self.client.force_login(self.customer)

        self.assert_blocked_everywhere(lambda response: self.assertEqual(response.status_code, 403))

    def test_user_without_profile_gets_403_instead_of_500(self):
        user = User.objects.create_user(username="x", email="noprofile@example.com", password="x")
        self.client.force_login(user)

        self.assertEqual(self.client.get(vendor_url("dashboard")).status_code, 403)

    def test_vendor_profile_without_vendor_record_gets_403(self):
        user = User.objects.create_user(username="x", email="norecord@example.com", password="x")
        Profile.objects.filter(user=user).update(user_type="Vendor")
        self.client.force_login(user)

        self.assertEqual(self.client.get(vendor_url("dashboard")).status_code, 403)

    def test_vendor_can_open_every_page(self):
        order = make_order(self.customer, self.product)
        Review.objects.create(product=self.product, user=self.customer, rating=5, review="Nice")
        Coupon.objects.create(vendor=self.vendor_a, code="TEN", discount=10)
        Notifications.objects.create(user=self.vendor_a, type="New Order", order=order.orderitem_set.get())
        self.client.force_login(self.vendor_a)
        urls = [vendor_url(name) for name in (
            "dashboard", "products", "orders", "coupons", "reviews", "notis", "profile",
            "change_password", "create_product",
        )]
        urls += [
            vendor_url("order_detail", order.order_id),
            vendor_url("order_item_detail", order.order_id, order.orderitem_set.get().item_id),
            vendor_url("update_product", self.product.id),
        ]

        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)


class DeleteTests(VendorTestCase):
    def test_get_returns_405_and_deletes_nothing(self):
        coupon = Coupon.objects.create(vendor=self.vendor_a, code="TEN", discount=10)
        noti = Notifications.objects.create(user=self.vendor_a, type="New Order")
        self.client.force_login(self.vendor_a)

        for url in [
            *self.delete_urls(), vendor_url("delete_coupon", coupon.id), vendor_url("mark_noti_seen", noti.id),
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405)
        self.assert_nothing_deleted()
        self.assertTrue(Coupon.objects.filter(pk=coupon.pk).exists())
        noti.refresh_from_db()
        self.assertFalse(noti.seen)

    def test_anonymous_and_customer_cannot_delete(self):
        for user in (None, self.customer):
            if user:
                self.client.force_login(user)
            for url in self.delete_urls():
                with self.subTest(user=user, url=url):
                    self.assertIn(self.client.post(url).status_code, (302, 403))
        self.assert_nothing_deleted()

    def test_other_vendor_gets_404(self):
        own_product = make_product(self.vendor_b)
        self.client.force_login(self.vendor_b)

        urls = [
            *self.delete_urls(),
            # Ghép sản phẩm của mình với ảnh, variant của người khác
            vendor_url("delete_product_image", own_product.id, self.gallery.id),
            vendor_url("delete_variants", own_product.id, self.variant.id),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 404)
        self.assert_nothing_deleted()

    def test_owner_can_delete(self):
        self.client.force_login(self.vendor_a)

        for url in reversed(self.delete_urls()):
            with self.subTest(url=url):
                self.assertIn(self.client.post(url).status_code, (200, 302))
        self.assertFalse(Product.objects.filter(pk=self.product.pk).exists())


class CrossVendorTests(VendorTestCase):
    def test_vendor_b_cannot_reply_to_review_of_vendor_a(self):
        review = Review.objects.create(product=self.product, user=self.customer, rating=5, reply="Thanks")
        self.client.force_login(self.vendor_b)

        response = self.client.post(vendor_url("update_reply", review.id), {"reply": "HACKED"})

        self.assertEqual(response.status_code, 404)
        review.refresh_from_db()
        self.assertEqual(review.reply, "Thanks")

    def test_update_product_ignores_variants_of_other_vendor(self):
        own_product = make_product(self.vendor_b)
        own_variant = Variant.objects.create(product=own_product, name="Size")
        self.client.force_login(self.vendor_b)

        response = self.client.post(vendor_url("update_product", own_product.id), self.product_data(**{
            "variant_id[]": [self.variant.id, own_variant.id, "9" * 30],
            "variant_title[]": ["HACKED", "Size 2", "HACKED"],
            "item_id_0[]": [""], "item_title_0[]": ["HACKED"], "item_description_0[]": ["HACKED"],
            "item_id_1[]": [self.item.id], "item_title_1[]": ["HACKED"], "item_description_1[]": ["HACKED"],
        }))

        self.assertEqual(response.status_code, 302)
        for obj in (self.variant, self.item, own_variant):
            obj.refresh_from_db()
        self.assertEqual((self.variant.name, self.item.title, own_variant.name), ("Color", "Red", "Size 2"))
        self.assertEqual(VariantItem.objects.count(), 1)

    def test_owner_can_update_and_add_variants(self):
        self.client.force_login(self.vendor_a)

        self.client.post(vendor_url("update_product", self.product.id), self.product_data(**{
            "variant_id[]": [self.variant.id, ""],
            "variant_title[]": ["Colour", "Size"],
            "item_id_0[]": [self.item.id], "item_title_0[]": ["Blue"], "item_description_0[]": ["blue"],
            "item_id_1[]": [""], "item_title_1[]": ["XL"], "item_description_1[]": ["Extra"],
        }))

        self.item.refresh_from_db()
        self.assertEqual(self.item.title, "Blue")
        self.assertEqual(
            list(VariantItem.objects.order_by("id").values_list("variant__name", "title")),
            [("Colour", "Blue"), ("Size", "XL")],
        )

    def test_other_vendor_cannot_update_product_or_coupon(self):
        coupon = Coupon.objects.create(vendor=self.vendor_a, code="TEN", discount=10)
        self.client.force_login(self.vendor_b)

        for url in (
            vendor_url("update_product", self.product.id),
            vendor_url("update_coupon", coupon.id),
            vendor_url("delete_coupon", coupon.id),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url, {"code": "HACKED"}).status_code, 404)

    def test_reviews_ignores_unknown_sort_and_filter(self):
        first = Review.objects.create(product=self.product, user=self.customer, rating=5)
        second = Review.objects.create(product=self.product, user=self.vendor_b, rating=1)
        self.client.force_login(self.vendor_a)

        with patch.object(vendor_views, "paginate_queryset", wraps=vendor_views.paginate_queryset) as paginate:
            for query in ("date=user__password", "date=-user__password", "date=bogus", "rating=abc"):
                with self.subTest(query=query):
                    response = self.client.get(f"{vendor_url('reviews')}?{query}")
                    self.assertEqual(response.status_code, 200)
                    self.assertNotIn("password", str(paginate.call_args.args[1].query))

        response = self.client.get(f"{vendor_url('reviews')}?date=-date")
        self.assertEqual(list(response.context["reviews"]), [second, first])
        response = self.client.get(f"{vendor_url('reviews')}?rating=5")
        self.assertEqual(list(response.context["reviews"]), [first])

    def test_monthly_sales_only_counts_own_items(self):
        make_order(self.customer, self.product, make_product(self.vendor_b))

        self.assertEqual([row["order_count"] for row in vendor_views.get_monthly_sales(self.vendor_a)], [1])

    def test_revenue_and_sales_only_count_paid_orders(self):
        for status in ("Paid", "Processing", "Failed"):
            make_order(self.customer, self.product, payment_status=status)
        self.client.force_login(self.vendor_a)

        dashboard = self.client.get(vendor_url("dashboard")).context
        [product] = self.client.get(vendor_url("products")).context["products"]

        self.assertEqual(dashboard["revenue"], self.product.price)
        self.assertEqual(dashboard["data"], "[1]")
        self.assertEqual(product.order_count, 1)

    def test_gig_logistics_can_be_selected(self):
        order = make_order(self.customer, self.product)
        item = order.order_items().get()
        self.client.force_login(self.vendor_a)

        page = self.client.get(vendor_url("order_item_detail", order.order_id, item.item_id))
        self.assertContains(page, 'value="GIG Logistics"')
        self.client.post(
            vendor_url("update_order_item_status", order.order_id, item.item_id),
            {"order_status": "Shipped", "shipping_service": "GIG Logistics", "tracking_id": "T1"},
        )
        item.refresh_from_db()
        self.assertEqual(item.shipping_service, "GIG Logistics")

    def test_mark_noti_seen_of_other_vendor_is_404(self):
        noti = Notifications.objects.create(user=self.vendor_a, type="New Order")
        CustomerNotifications.objects.create(user=self.vendor_b, type="New Order")
        self.client.force_login(self.vendor_b)

        self.assertEqual(self.client.post(vendor_url("mark_noti_seen", noti.id)).status_code, 404)


class SharedOrderTests(VendorTestCase):
    def setUp(self):
        super().setUp()
        self.product_b = make_product(self.vendor_b, name="Laptop B", price=700)
        self.order = make_order(self.customer, self.product, self.product_b)
        self.item_a = OrderItem.objects.get(order=self.order, vendor=self.vendor_a)
        self.item_b = OrderItem.objects.get(order=self.order, vendor=self.vendor_b)
        self.client.force_login(self.vendor_b)

    def test_vendor_only_sees_own_items_and_totals(self):
        for url in (vendor_url("orders"), vendor_url("order_detail", self.order.order_id)):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "Laptop B")
                self.assertContains(response, "$700.00")
                self.assertNotContains(response, "Phone</a>")

    def test_vendor_cannot_open_or_update_item_of_other_vendor(self):
        args = (self.order.order_id, self.item_a.item_id)

        self.assertEqual(self.client.get(vendor_url("order_item_detail", *args)).status_code, 404)
        response = self.client.post(
            vendor_url("update_order_item_status", *args), {"order_status": "Cancelled", "tracking_id": "FAKE"}
        )

        self.assertEqual(response.status_code, 404)
        self.item_a.refresh_from_db()
        self.assertEqual((self.item_a.order_status, self.item_a.tracking_id), ("Pending", None))

    def test_vendor_can_update_own_item(self):
        self.client.post(
            vendor_url("update_order_item_status", self.order.order_id, self.item_b.item_id),
            {"order_status": "Shipped", "shipping_service": "GIG Logistics", "tracking_id": "T1"},
        )

        self.item_b.refresh_from_db()
        self.assertEqual(
            (self.item_b.order_status, self.item_b.shipping_service, self.item_b.tracking_id),
            ("Shipped", "GIG Logistics", "T1"),
        )

    def test_status_outside_choices_is_rejected(self):
        self.client.post(
            vendor_url("update_order_item_status", self.order.order_id, self.item_b.item_id),
            {"order_status": "ANYTHING"},
        )

        self.item_b.refresh_from_db()
        self.assertEqual(self.item_b.order_status, "Pending")

    def test_shared_order_status_cannot_be_changed_by_one_vendor(self):
        self.client.post(vendor_url("update_order_status", self.order.order_id), {"order_status": "Cancelled"})

        self.order.refresh_from_db()
        self.assertEqual(self.order.order_status, "Pending")

    def test_sole_vendor_can_change_order_status_to_valid_choice_only(self):
        order = make_order(self.customer, self.product_b)
        url = vendor_url("update_order_status", order.order_id)

        for status, expected in (("ANYTHING", "Pending"), ("Shipped", "Shipped")):
            with self.subTest(status=status):
                self.client.post(url, {"order_status": status})
                order.refresh_from_db()
                self.assertEqual(order.order_status, expected)


class ProductFormTests(VendorTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendor_a)
        self.before = Product.objects.count()

    def create(self, **overrides):
        return self.client.post(vendor_url("create_product"), self.product_data(**overrides))

    def test_description_is_sanitized(self):
        self.create(name="XSS", description=(
            '<p onclick="alert(1)">Hi <strong>there</strong></p><script>alert(1)</script>'
            '<a href="javascript:alert(1)">x</a><iframe src="//evil.com"></iframe><img src=x onerror=alert(1)>'
        ))

        description = Product.objects.get(name="XSS").description
        self.assertIn("<p>Hi <strong>there</strong></p>", description)
        for bad in ("script", "onclick", "onerror", "alert", "iframe"):
            self.assertNotIn(bad, description)

    def test_negative_or_invalid_numbers_are_rejected(self):
        for field in ("price", "regular_price", "shipping", "stock"):
            for value in ("-1", "abc", "NaN"):
                with self.subTest(field=field, value=value):
                    response = self.create(**{field: value})
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(field, response.context["form"].errors)
        self.assertEqual(Product.objects.count(), self.before)

    def test_update_rejects_negative_price_and_keeps_old_value(self):
        response = self.client.post(
            vendor_url("update_product", self.product.id), self.product_data(price="-50")
        )

        self.assertEqual(response.status_code, 200)
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, 100)

    def test_product_without_image_uses_default(self):
        self.create(name="No image")

        self.assertEqual(Product.objects.get(name="No image").image.name, "product.jpg")

    def test_long_name_fits_slug_column(self):
        self.create(name="n" * 100)

        self.assertLessEqual(len(Product.objects.get(name="n" * 100).slug), 50)

    def test_coupon_discount_must_be_between_1_and_100(self):
        for discount in ("0", "-5", "101", "150"):
            with self.subTest(discount=discount):
                self.client.post(vendor_url("create_coupon"), {"code": "BAD", "discount": discount})
                self.assertFalse(Coupon.objects.exists())

        self.client.post(vendor_url("create_coupon"), {"code": "OK", "discount": "100"})
        self.assertEqual(Coupon.objects.get().vendor, self.vendor_a)


class UploadTests(VendorTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendor_a)

    def upload(self, image):
        return self.client.post(vendor_url("create_product"), self.product_data(name="Upload", image=image))

    def test_fake_images_are_rejected(self):
        html = b"<html><script>alert(1)</script></html>"
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>'
        uploads = {
            "html": SimpleUploadedFile("evil.html", html, content_type="text/html"),
            "html named png": SimpleUploadedFile("evil.png", html, content_type="image/png"),
            "svg": SimpleUploadedFile("evil.svg", svg, content_type="image/svg+xml"),
            "gif": image_upload("a.gif", "GIF"),
            "truncated png": SimpleUploadedFile("a.png", image_upload().read()[:40], content_type="image/png"),
        }
        for label, upload in uploads.items():
            with self.subTest(label):
                response = self.upload(upload)
                self.assertEqual(response.status_code, 200)
                self.assertIn("image", response.context["form"].errors)
        self.assertFalse(Product.objects.filter(name="Upload").exists())

    def test_file_over_5_mb_is_rejected(self):
        padded = SimpleUploadedFile("a.png", image_upload().read() + b"0" * (5 * 1024 * 1024))

        self.assertIn("5 MB", str(self.upload(padded).context["form"].errors["image"]))

    def test_decompression_bomb_is_rejected(self):
        with patch("plugin.image_upload.MAX_PIXELS", 100):
            response = self.upload(image_upload(size=(11, 10)))

        self.assertIn("image", response.context["form"].errors)

    def test_valid_image_is_reencoded_renamed_and_stripped(self):
        exif = Image.Exif()
        exif[0x010E] = "GPS SECRET"
        for image_format in ("JPEG", "PNG", "WEBP"):
            with self.subTest(image_format):
                source = image_upload("../../evil.html", image_format, exif=exif)
                source = SimpleUploadedFile("evil.html", source.read() + b"<script>alert(1)</script>")
                self.upload(source)

                image = Product.objects.filter(name="Upload").latest("id").image
                content = image.read()
                self.assertRegex(image.name, r"^images/[0-9a-f]{32}\.webp$")
                self.assertNotIn(b"<script>", content)
                self.assertNotIn(b"GPS SECRET", content)
                with Image.open(BytesIO(content)) as saved:
                    self.assertEqual((saved.format, saved.size), ("WEBP", (20, 10)))

    def test_large_image_is_shrunk_to_1600_px_wide_and_keeps_alpha(self):
        source = Image.effect_noise((2000, 500), 80).convert("RGBA")
        source.putalpha(128)
        output = BytesIO()
        source.save(output, format="PNG")

        clean = process_uploaded_image(SimpleUploadedFile("big.png", output.getvalue()))

        self.assertLess(clean.size, len(output.getvalue()))
        with Image.open(clean) as saved:
            self.assertEqual((saved.format, saved.size, saved.mode), ("WEBP", (1600, 400), "RGBA"))

    def test_gallery_and_profile_reject_fake_images(self):
        def fake():
            return SimpleUploadedFile("evil.png", b"<script>", content_type="image/png")

        response = self.client.post(
            vendor_url("update_product", self.product.id), self.product_data(name="Changed", image_1=fake())
        )
        self.client.post(vendor_url("profile"), {"full_name": "A", "mobile": "1", "image": fake()})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.product.gallery().count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.name, "Phone")
        self.assertEqual(Profile.objects.get(user=self.vendor_a).image.name, "default/default-user.jpg")

    def test_gallery_and_profile_accept_real_images(self):
        self.client.post(
            vendor_url("update_product", self.product.id), self.product_data(image_1=image_upload())
        )
        self.client.post(vendor_url("profile"), {"full_name": "A", "mobile": "1", "image": image_upload()})

        self.assertEqual(self.product.gallery().count(), 2)
        self.assertRegex(Profile.objects.get(user=self.vendor_a).image.name, r"^accounts/users/[0-9a-f]{32}\.webp$")
