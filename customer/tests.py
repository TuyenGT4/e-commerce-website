from django.test import TestCase
from django.urls import reverse

from customer.models import Address, Notifications, Wishlist
from ecom_web.testing import PASSWORD, make_customer, make_order, make_product, make_vendor
from userauths.models import User

ADDRESS = {
    "full_name": "Buyer", "mobile": "0987654321", "email": "buyer@example.com", "country": "Vietnam",
    "state": "", "city": "Hanoi", "address": "1 Street", "zip_code": "",
}


def customer_url(name, *args):
    return reverse(f"customer:{name}", args=args)


class CustomerTestCase(TestCase):
    def setUp(self):
        self.owner = make_customer("owner@example.com")
        self.other = make_customer("other@example.com")
        self.product = make_product(make_vendor())
        self.address = Address.objects.create(user=self.owner, **ADDRESS)
        self.wish = Wishlist.objects.create(user=self.owner, product=self.product)
        self.noti = Notifications.objects.create(user=self.owner, type="New Order")
        self.write_urls = [
            customer_url("delete_address", self.address.id),
            customer_url("remove_from_wishlist", self.wish.id),
            customer_url("mark_noti_seen", self.noti.id),
        ]


class WriteActionTests(CustomerTestCase):
    def assert_unchanged(self):
        self.assertTrue(Address.objects.filter(pk=self.address.pk).exists())
        self.assertTrue(Wishlist.objects.filter(pk=self.wish.pk).exists())
        self.noti.refresh_from_db()
        self.assertFalse(self.noti.seen)

    def test_get_returns_405(self):
        self.client.force_login(self.owner)

        for url in [*self.write_urls, customer_url("add_to_wishlist", self.product.id)]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405)
        self.assert_unchanged()

    def test_other_customer_gets_404_and_anonymous_is_redirected(self):
        for user, status in ((None, 302), (self.other, 404)):
            if user:
                self.client.force_login(user)
            for url in self.write_urls:
                with self.subTest(user=user, url=url):
                    self.assertEqual(self.client.post(url).status_code, status)
        self.assert_unchanged()

    def test_owner_can_write(self):
        self.client.force_login(self.owner)

        for url in self.write_urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 302)
        self.assertFalse(Address.objects.filter(pk=self.address.pk).exists())
        self.assertFalse(Wishlist.objects.exists())

    def test_wishlist_has_no_duplicates_or_drafts(self):
        draft = make_product(self.product.vendor, status="Draft")
        self.client.force_login(self.owner)

        self.assertEqual(self.client.post(customer_url("add_to_wishlist", self.product.id)).status_code, 200)
        self.assertEqual(self.client.post(customer_url("add_to_wishlist", draft.id)).status_code, 404)

        self.assertEqual(Wishlist.objects.filter(user=self.owner).count(), 1)

    def test_every_page_renders(self):
        order = make_order(self.owner, self.product)
        self.client.force_login(self.owner)
        urls = [customer_url(name) for name in (
            "dashboard", "orders", "wishlist", "addresses", "address_create", "notis", "profile", "change_password",
        )]
        urls += [
            customer_url("address_detail", self.address.id),
            customer_url("order_detail", order.order_id),
            customer_url("order_item_detail", order.order_id, order.orderitem_set.get().item_id),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_profile_works_for_user_without_profile(self):
        user = User.objects.create_user(username="x", email="noprofile@example.com", password="x")
        self.client.force_login(user)

        self.assertEqual(self.client.get(customer_url("profile")).status_code, 200)


class AddressFormTests(CustomerTestCase):
    def test_invalid_address_is_rejected_and_input_kept(self):
        self.client.force_login(self.owner)

        response = self.client.post(customer_url("address_create"), {**ADDRESS, "email": "not-an-email", "city": ""})

        self.assertEqual(set(response.context["form"].errors), {"email", "city"})
        self.assertContains(response, 'value="not-an-email"')
        self.assertEqual(Address.objects.count(), 1)

    def test_create_and_update(self):
        self.client.force_login(self.owner)

        self.client.post(customer_url("address_create"), ADDRESS)
        self.client.post(customer_url("address_detail", self.address.id), {**ADDRESS, "city": "Hue"})

        self.assertEqual(Address.objects.filter(user=self.owner).count(), 2)
        self.address.refresh_from_db()
        self.assertEqual(self.address.city, "Hue")


class ChangePasswordTests(TestCase):
    """Cùng một form cho customer và vendor, nên chạy mọi ca cho cả hai."""

    NEW = "An0ther-Str0ng-Pass"

    def setUp(self):
        self.users = {"customer": make_customer(), "vendor": make_vendor()}

    def post(self, area, **overrides):
        data = {"old_password": PASSWORD, "new_password": self.NEW, "confirm_new_password": self.NEW, **overrides}
        return self.client.post(
            reverse(f"{area}:change_password"), {key: value for key, value in data.items() if value is not None}
        )

    def test_invalid_requests_keep_old_password(self):
        cases = {
            "weak": {"new_password": "1", "confirm_new_password": "1"},
            "missing new": {"new_password": None, "confirm_new_password": None},
            "missing confirm": {"confirm_new_password": None},
            "missing old": {"old_password": None},
            "wrong old": {"old_password": "wrong"},
            "mismatch": {"confirm_new_password": "Different-Pass-1"},
        }
        for area, user in self.users.items():
            self.client.force_login(user)
            for label, overrides in cases.items():
                with self.subTest(area=area, case=label):
                    self.assertRedirects(self.post(area, **overrides), reverse(f"{area}:change_password"))
                    user.refresh_from_db()
                    self.assertTrue(user.check_password(PASSWORD))

    def test_valid_change_keeps_session(self):
        for area, user in self.users.items():
            with self.subTest(area=area):
                self.client.force_login(user)
                # assertRedirects tải trang đích, nên cũng kiểm tra phiên còn đăng nhập.
                self.assertRedirects(self.post(area), reverse(f"{area}:profile"))
                user.refresh_from_db()
                self.assertTrue(user.check_password(self.NEW))

    def test_inputs_are_masked(self):
        for area, user in self.users.items():
            with self.subTest(area=area):
                self.client.force_login(user)
                self.assertContains(self.client.get(reverse(f"{area}:change_password")), 'type="password"', count=3)


class DashboardTests(CustomerTestCase):
    def test_total_spent_only_counts_paid_orders(self):
        for status in ("Paid", "Processing", "Failed"):
            make_order(self.owner, self.product, payment_status=status)
        self.client.force_login(self.owner)

        response = self.client.get(customer_url("dashboard"))

        self.assertEqual(response.context["total_spent"], 100)
        self.assertEqual(response.context["orders"].paginator.count, 3)
