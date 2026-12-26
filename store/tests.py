from django.contrib.messages import get_messages
from django.test import Client, TestCase
from django.urls import reverse

from blog.models import Blog
from ecom_web.testing import make_customer, make_order, make_product, make_vendor
from store.models import Cart, Coupon, Order, Product
from userauths.models import ContactMessage


def store_url(name, *args):
    return reverse(f"store:{name}", args=args)


class StoreTestCase(TestCase):
    def setUp(self):
        self.vendor = make_vendor()
        self.customer = make_customer()
        self.other = make_customer("other@example.com")
        self.product = make_product(self.vendor)


class OrderPrivacyTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.order = make_order(self.customer, self.product, payment_status="Processing")

    def test_checkout_and_payment_status_are_owner_only(self):
        for name in ("checkout", "payment_status"):
            url = store_url(name, self.order.order_id)
            with self.subTest(name):
                self.client.logout()
                self.assertRedirects(self.client.get(url), f"{reverse('userauths:sign-in')}?next={url}")
                self.client.force_login(self.other)
                self.assertEqual(self.client.get(url).status_code, 404)
                self.client.force_login(self.customer)
                self.assertContains(self.client.get(url), "", status_code=200)

    def test_only_owner_can_apply_coupon(self):
        Coupon.objects.create(vendor=self.vendor, code="HALF", discount=50)
        url = store_url("coupon_apply", self.order.order_id)

        self.assertEqual(self.client.post(url, {"coupon_code": "HALF"}).status_code, 302)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url, {"coupon_code": "HALF"}).status_code, 404)
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, 100)

        self.client.force_login(self.customer)
        self.client.post(url, {"coupon_code": "HALF"})
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, 50)


    def test_same_code_from_another_vendor_does_not_break_coupon(self):
        Coupon.objects.create(vendor=make_vendor("b@example.com"), code="SAME", discount=90)
        Coupon.objects.create(vendor=self.vendor, code="SAME", discount=10)
        self.client.force_login(self.customer)

        self.client.post(store_url("coupon_apply", self.order.order_id), {"coupon_code": "SAME"})

        self.order.refresh_from_db()
        self.assertEqual(self.order.total, 90)

    def test_coupon_cannot_change_paid_order(self):
        Coupon.objects.create(vendor=self.vendor, code="HALF", discount=50)
        order = make_order(self.customer, self.product, payment_status="Paid")
        self.client.force_login(self.customer)

        self.client.post(store_url("coupon_apply", order.order_id), {"coupon_code": "HALF"})

        order.refresh_from_db()
        self.assertEqual(order.total, 100)


class OrderTrackerTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.item = make_order(self.customer, self.product).orderitem_set.get()
        self.detail_url = store_url("order_tracker_detail", self.item.item_id)
        self.page_url = store_url("order_tracker_page")

    def track(self, contact, item_id=None):
        return self.client.post(self.page_url, {"item_id": item_id or self.item.item_id, "contact": contact})

    def test_code_alone_reveals_nothing(self):
        self.assertRedirects(self.client.get(self.detail_url), self.page_url)

    def test_matching_email_or_phone_opens_detail(self):
        for contact in ("BUYER@example.com ", "customer@example.com", "84987654321", "+84 987-654-321"):
            with self.subTest(contact):
                self.client = Client()
                self.assertRedirects(self.track(contact), self.detail_url)

    def test_wrong_contact_and_unknown_code_give_same_answer(self):
        answers = set()
        for contact, code in (("evil@example.com", None), ("123", None), ("+", None), ("@", None),
                              ("buyer@example.com", "nope")):
            response = self.track(contact, code)
            self.assertEqual(response.status_code, 200)
            answers.add(str(list(get_messages(response.wsgi_request))[-1]))
        self.assertEqual(answers, {"No order matches these details"})
        self.assertRedirects(self.client.get(self.detail_url), self.page_url)

    def test_empty_or_short_phone_on_order_never_matches(self):
        for index, mobile in enumerate(("", "12345")):
            item = make_order(self.customer, self.product, mobile=mobile).orderitem_set.get()
            with self.subTest(index=index):
                self.assertEqual(self.track(mobile or "-", item.item_id).status_code, 200)

    def test_only_owner_sees_detail_without_contact(self):
        self.client.force_login(self.other)
        self.assertRedirects(self.client.get(self.detail_url), self.page_url)
        self.client.force_login(self.customer)
        self.assertEqual(self.client.get(self.detail_url).status_code, 200)


class PublishedOnlyTests(StoreTestCase):
    def test_drafts_are_hidden(self):
        make_product(self.vendor, name="Secret draft", status="Draft")
        make_product(self.vendor, name="Public sibling")

        self.assertNotIn("Secret draft", self.client.get(store_url("filter_products")).json()["html"])
        response = self.client.get(store_url("product_detail", self.product.slug))
        self.assertContains(response, "Public sibling")
        self.assertNotContains(response, "Secret draft")

    def test_draft_and_unknown_pages_are_404(self):
        draft = make_product(self.vendor, status="Draft")

        for url in (store_url("product_detail", draft.slug), store_url("product_detail", "nope"),
                    store_url("category", 999), "/category/abc/"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_invalid_filter_values_are_ignored(self):
        for query in ("categories[]=abc", "rating[]=abc", "display=abc", "display=-1", f"categories[]={10**30}"):
            with self.subTest(query):
                response = self.client.get(f"{store_url('filter_products')}?{query}")
                self.assertEqual(response.json()["product_count"], 1)

        response = self.client.get(f"{store_url('filter_products')}?categories[]=999")
        self.assertEqual(response.json()["product_count"], 0)

    def test_draft_blogs_are_hidden(self):
        draft = Blog.objects.create(title="Secret post", author=self.vendor, status="Draft", image="a.png")
        public = Blog.objects.create(title="Public post", author=self.vendor, image="a.png")
        comment = {"full_name": "A", "email": "a@example.com", "content": "Hi"}

        response = self.client.get(reverse("blog:blog_list"))
        self.assertContains(response, "Public post")
        self.assertNotContains(response, "Secret post")
        for name in ("blog_detail", "create_comment"):
            self.assertEqual(self.client.post(reverse(f"blog:{name}", args=[draft.slug]), comment).status_code, 404)

        self.client.post(reverse("blog:create_comment", args=[public.slug]), comment)
        self.client.post(reverse("blog:create_comment", args=[public.slug]), {**comment, "email": "bad"})
        self.assertEqual(public.comments.count(), 1)


class StoredXssTests(StoreTestCase):
    def test_description_saved_before_sanitizer_is_cleaned_on_display(self):
        # update() bỏ qua save(), giống dữ liệu đã có sẵn trong database.
        Product.objects.filter(pk=self.product.pk).update(
            description='<b>Bold</b><script>alert("pwned")</script><img src=x onerror=alert(1)>'
        )

        response = self.client.get(store_url("product_detail", self.product.slug))

        self.assertContains(response, "<b>Bold</b>")
        self.assertNotContains(response, "pwned")
        self.assertNotContains(response, "onerror")

    def test_blog_content_is_cleaned_on_display(self):
        blog = Blog.objects.create(
            title="Post", author=self.vendor, image="a.png", content='<b>Bold</b><img src=x onerror="pwned()">'
        )

        for url in (reverse("blog:blog_list"), reverse("blog:blog_detail", args=[blog.slug])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "Bold")
                self.assertNotContains(response, "pwned")


class CartTests(StoreTestCase):
    def add(self, **overrides):
        return self.client.post(store_url("add_to_cart"), {
            "id": self.product.id, "qty": 2, "cart_id": "1234567890", **overrides
        })

    def test_get_returns_405(self):
        for name in ("add_to_cart", "delete_cart_item", "create_order"):
            with self.subTest(name):
                self.assertEqual(self.client.get(store_url(name)).status_code, 405)

    def test_invalid_quantity_is_rejected(self):
        for qty in ("0", "-2", "abc", "", 10**30):
            with self.subTest(qty):
                self.assertEqual(self.add(qty=qty).status_code, 400)
        self.assertEqual(self.add(qty=11).status_code, 404)
        self.assertEqual(self.add(id=10**30).status_code, 400)
        self.assertFalse(Cart.objects.exists())

    def test_cart_item_of_another_session_cannot_be_deleted(self):
        self.add()
        item = Cart.objects.get()
        attacker = Client()
        data = {"id": self.product.id, "item_id": item.id, "cart_id": item.cart_id}

        self.assertEqual(attacker.post(store_url("delete_cart_item"), data).status_code, 404)
        self.assertEqual(self.client.post(store_url("delete_cart_item"), data).status_code, 200)
        self.assertFalse(Cart.objects.exists())

    def test_order_from_cart_to_checkout(self):
        self.add()
        address = make_order(self.customer, self.product).address
        stranger = make_order(self.other, self.product).address
        before = Order.objects.count()
        url = store_url("create_order")

        self.assertEqual(self.client.post(url, {"address": address.id}).status_code, 302)
        session_cart = Cart.objects.get().cart_id
        self.client.force_login(self.customer)
        self.assertEqual(self.client.session["cart_id"], session_cart)
        self.client.post(url, {"address": stranger.id})
        self.assertEqual(Order.objects.count(), before)

        response = self.client.post(url, {"address": address.id})
        order = Order.objects.latest("id")
        self.assertRedirects(response, store_url("checkout", order.order_id))
        self.assertEqual((order.customer, order.sub_total), (self.customer, 200))


class CsrfTests(StoreTestCase):
    def test_ajax_post_needs_token_from_cookie_set_by_any_page(self):
        client = Client(enforce_csrf_checks=True)
        data = {"id": self.product.id, "qty": 1, "cart_id": "1"}
        url = store_url("add_to_cart")

        self.assertEqual(client.post(url, data).status_code, 403)
        client.get(store_url("index"))
        token = client.cookies["csrftoken"].value
        self.assertEqual(client.post(url, data, headers={"X-CSRFToken": token}).status_code, 200)


class ContactTests(TestCase):
    def test_contact_form_validates_input(self):
        data = {"full_name": "A", "email": "a@example.com", "subject": "S", "message": "Hello"}
        url = store_url("contact")

        self.assertIn("email", self.client.post(url, {**data, "email": "bad"}).context["form"].errors)
        self.assertRedirects(self.client.post(url, data), url)
        self.assertEqual(ContactMessage.objects.get().message, "Hello")
