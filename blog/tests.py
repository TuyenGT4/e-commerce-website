from django.test import TestCase
from django.urls import reverse

from blog.models import Blog
from ecom_web.testing import make_customer


class LikeBlogTests(TestCase):
    url = "/blog/like_blog/"

    def setUp(self):
        self.user = make_customer()
        self.blog = Blog.objects.create(title="Post", author=self.user)
        self.client.force_login(self.user)

    def like(self, blog_id=None, **headers):
        return self.client.post(self.url, {"blog_id": self.blog.pk if blog_id is None else blog_id}, **headers)

    def test_ajax_toggles_like(self):
        for expected in ({"liked": True, "total_likes": 1}, {"liked": False, "total_likes": 0}):
            response = self.like(HTTP_X_REQUESTED_WITH="XMLHttpRequest")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), expected)

    def test_plain_form_returns_to_the_post(self):
        self.assertRedirects(self.like(), reverse("blog:blog_detail", args=[self.blog.slug]))
        self.assertEqual(self.blog.total_likes(), 1)

    def test_get_and_anonymous_are_refused(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.logout()
        self.assertIn(reverse("userauths:sign-in"), self.like().url)
        self.assertEqual(self.blog.total_likes(), 0)

    def test_unknown_or_unpublished_blog_is_404(self):
        draft = Blog.objects.create(title="Draft", author=self.user, status="Draft")
        for blog_id in ("", "abc", "999999", draft.pk):
            with self.subTest(blog_id):
                self.assertEqual(self.like(blog_id).status_code, 404)

    def test_pages_render_without_image(self):
        for url in (reverse("blog:blog_list"), reverse("blog:blog_detail", args=[self.blog.slug])):
            with self.subTest(url):
                self.assertEqual(self.client.get(url).status_code, 200)
