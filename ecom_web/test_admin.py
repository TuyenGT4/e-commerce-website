"""Trang quản trị phải render được với django-jazzmin trên phiên bản Django đang dùng."""

from django.contrib import admin
from django.test import RequestFactory
from django.urls import reverse

from ecom_web.testing import PASSWORD
from store.models import Coupon, Order, Product
from store.tests import CheckoutTestCase
from userauths.models import User


class AdminPagesRenderTests(CheckoutTestCase):
    def setUp(self):
        super().setUp()
        self.order = self.place_order()
        self.coupon = Coupon.objects.create(vendor=self.vendor, code="HALF", discount=50)
        self.superuser = User.objects.create_superuser(
            username="root", email="root@example.com", password=PASSWORD
        )
        self.client.force_login(self.superuser)

    def assert_renders(self, url):
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200, url)
        self.assertTemplateUsed(response, "admin/base_site.html")

    def test_index_and_main_changelists(self):
        self.assert_renders(reverse("admin:index"))
        for name in ("userauths_user", "store_product", "store_order", "store_coupon"):
            self.assert_renders(reverse(f"admin:{name}_changelist"))

    def test_main_change_pages(self):
        for obj in (self.customer, self.product, self.order, self.coupon):
            name = f"{obj._meta.app_label}_{obj._meta.model_name}"
            self.assert_renders(reverse(f"admin:{name}_change", args=[obj.pk]))
        self.assertTrue(Product.objects.exists() and Order.objects.exists())

    def test_every_registered_model_has_working_list_and_add_pages(self):
        request = RequestFactory().get("/")
        request.user = self.superuser
        for model, model_admin in admin.site._registry.items():
            name = f"{model._meta.app_label}_{model._meta.model_name}"
            with self.subTest(model=name):
                self.assert_renders(reverse(f"admin:{name}_changelist"))
                # django-axes chỉ cho xem log đăng nhập, không cho thêm.
                if model_admin.has_add_permission(request):
                    self.assert_renders(reverse(f"admin:{name}_add"))

    def test_import_export_pages_keep_spreadsheet_formats(self):
        for name in ("customer_address", "customer_wishlist", "customer_notifications"):
            with self.subTest(model=name):
                for action in ("export", "import"):
                    response = self.client.get(reverse(f"admin:{name}_{action}"))

                    self.assertEqual(response.status_code, 200)
                    for label in ("csv", "xlsx", "xls", "ods", "yaml", "json"):
                        self.assertContains(response, f">{label}</option>")
