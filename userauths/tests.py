from unittest.mock import patch
from urllib.parse import urlencode

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from redis.exceptions import ConnectionError as RedisConnectionError

from blog.models import Blog
from ecom_web.testing import PASSWORD, last_code, make_customer, make_order, make_product, make_vendor
from plugin.rate_limit import client_ip
from userauths.models import User, Profile


class ProfileModelTestCase(TestCase):
    def test_profile_without_full_name_uses_user_full_name(self):
        user = User.objects.create_user(
            email='profile@example.com',
            password='StrongPass123!',
            username='profile',
            first_name='Nguyen',
            last_name='Hung',
        )

        profile = Profile.objects.get(user=user)

        self.assertEqual(profile.full_name, 'Nguyen Hung')

    def test_profile_without_full_name_falls_back_to_username(self):
        user = User.objects.create_user(
            email='profile-fallback@example.com',
            password='StrongPass123!',
            username='profilefallback',
        )

        profile = Profile.objects.get(user=user)

        self.assertEqual(profile.full_name, 'profilefallback')


class UserRegistrationParetoTestCase(TestCase):
    def setUp(self):
        # Khởi tạo Client (trình duyệt ảo) và cấu hình URL
        self.client = Client()
        self.signup_url = reverse('userauths:sign-up') 

    # 1. CASE 1: Đăng ký thành công (Happy Path)
    @patch('django_recaptcha.fields.ReCaptchaField.clean')
    def test_signup_happy_path(self, mock_captcha_clean):
        # Giả lập Captcha hợp lệ
        mock_captcha_clean.return_value = 'PASSED'
        
        form_data = {
            'full_name': 'Nguyen Van Hung',
            'mobile': '0987654321', 
            'email': 'testuser@gmail.com',
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
            'user_type': 'Customer',
            'g-recaptcha-response': 'PASSED'
        }

        self.client.post(self.signup_url, data=form_data)
        response = self.client.post(reverse('userauths:sign-up-verify'), {'code': last_code()})

        # Trình duyệt phải được chuyển hướng (302) về trang chủ sau khi nhập đúng mã
        self.assertEqual(response.status_code, 302)
        
        # Kiểm tra Database: Phải có đúng 1 User và 1 Profile được tạo ra
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(Profile.objects.count(), 1)
        
        # Kiểm tra dữ liệu lưu chuẩn xác
        user = User.objects.get(email='testuser@gmail.com')
        profile = Profile.objects.get(user=user)
        self.assertEqual(profile.full_name, 'Nguyen Van Hung')
        self.assertEqual(profile.user_type, 'Customer')

    # 2. CASE 2: Bắt lỗi Email đã tồn tại (Data Integrity)
    @patch('django_recaptcha.fields.ReCaptchaField.clean')
    def test_signup_email_already_exists(self, mock_captcha_clean):
        mock_captcha_clean.return_value = 'PASSED'
        
        # TẠO SẴN 1 user có email là exist@gmail.com trong Database ảo
        User.objects.create_user(email='exist@gmail.com', password='OldPassword123!', username='exist')

        form_data = {
            'full_name': 'Hacker X',
            'mobile': '0111222333',
            'email': 'exist@gmail.com', # CỐ TÌNH DÙNG LẠI EMAIL NÀY
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
            'user_type': 'Customer',
            'g-recaptcha-response': 'PASSED'
        }

        response = self.client.post(self.signup_url, data=form_data)

        # Server phải chặn lại và trả về chính trang form hiện tại (200)
        self.assertEqual(response.status_code, 200)
        
        # Database KHÔNG ĐƯỢC PHÉP tạo thêm user mới (Vẫn chỉ có 1 user cũ)
        self.assertEqual(User.objects.count(), 1)
        
        # Form phải bắn ra lỗi ở trường 'email'
        form = response.context.get('form')
        self.assertIn('email', form.errors)

    # 3. CORE CASE 3: Bắt lỗi Mật khẩu không khớp (Business Logic)
    @patch('django_recaptcha.fields.ReCaptchaField.clean')
    def test_signup_password_mismatch(self, mock_captcha_clean):
        mock_captcha_clean.return_value = 'PASSED'
        
        form_data = {
            'full_name': 'Nguyen Van Hung',
            'mobile': '0987654321',
            'email': 'testmismatch@gmail.com',
            'password1': 'StrongPass123!',
            'password2': 'WrongPass000!', # CỐ TÌNH NHẬP SAI XÁC NHẬN
            'user_type': 'Customer',
            'g-recaptcha-response': 'PASSED'
        }

        response = self.client.post(self.signup_url, data=form_data)

        # Bị chặn lại ở trang form
        self.assertEqual(response.status_code, 200)
        
        # Database không có User nào được tạo ra
        self.assertEqual(User.objects.count(), 0)
        
        # Form phải bắn ra lỗi ở trường 'password2' (Xác nhận mật khẩu)
        form = response.context.get('form')
        self.assertIn('password2', form.errors)

class UserLoginTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.login_url = reverse('userauths:sign-in') # Đảm bảo url name của bạn đúng
        self.index_url = reverse('store:index')       # Giả định url name trang chủ
        
        # Tạo sẵn một User chuẩn trong Database ảo để test login
        self.test_user = User.objects.create_user(
            email='testlogin@gmail.com',
            password='CorrectPassword123!',
            username='testlogin'
        )

    # 1. CORE CASE 1: Đăng nhập thành công (Happy Path)
    @patch('django_recaptcha.fields.ReCaptchaField.clean')
    def test_login_successful(self, mock_captcha_clean):
        mock_captcha_clean.return_value = 'PASSED' # Giả lập vượt qua Captcha
        
        form_data = {
            'email': 'testlogin@gmail.com',
            'password': 'CorrectPassword123!',
            'g-recaptcha-response': 'PASSED'
        }

        response = self.client.post(self.login_url, data=form_data)

        # Trình duyệt chuyển hướng (302) về trang chủ
        self.assertEqual(response.status_code, 302)
        # Xác minh Session đã lưu ID của user (chứng tỏ đã đăng nhập)
        self.assertEqual(str(self.client.session['_auth_user_id']), str(self.test_user.id))

    # 2. CORE CASE 2: Sai mật khẩu / Sai Email
    @patch('django_recaptcha.fields.ReCaptchaField.clean')
    def test_login_wrong_credentials(self, mock_captcha_clean):
        mock_captcha_clean.return_value = 'PASSED'
        
        form_data = {
            'email': 'testlogin@gmail.com',
            'password': 'WrongPassword!!!', # Cố tình nhập sai pass
            'g-recaptcha-response': 'PASSED'
        }

        response = self.client.post(self.login_url, data=form_data)

        # Trả về lại trang đăng nhập (200) vì có lỗi
        self.assertEqual(response.status_code, 200)
        # Đảm bảo không có ai được lưu vào session (chưa đăng nhập)
        self.assertNotIn('_auth_user_id', self.client.session)
        
        # Kiểm tra Message hiển thị lỗi chuẩn bảo mật
        messages = list(response.context['messages'])
        self.assertEqual(str(messages[0]), 'Email or password is incorrect')

    # 3. CORE CASE 3: Không tick Captcha
    def test_login_missing_captcha(self):
        # Không dùng @patch để giả lập, để form tự động bắt lỗi thiếu Captcha
        form_data = {
            'email': 'testlogin@gmail.com',
            'password': 'CorrectPassword123!',
            # Cố tình không gửi 'g-recaptcha-response'
        }

        response = self.client.post(self.login_url, data=form_data)

        # Trả về lại trang đăng nhập (200)
        self.assertEqual(response.status_code, 200)
        # Chưa đăng nhập
        self.assertNotIn('_auth_user_id', self.client.session)
        
        # Đảm bảo có lỗi báo ra ngoài Message liên quan đến Captcha
        messages = list(response.context['messages'])
        self.assertTrue(any('Captcha verification failed' in str(m) for m in messages))

    # 4. CORE CASE 4: Đã đăng nhập rồi nhưng cố tình vào lại trang Login
    def test_login_already_authenticated(self):
        # Ép trình duyệt ảo (client) đăng nhập luôn từ đầu
        self.client.force_login(self.test_user)

        # Cố tình truy cập trang đăng nhập (bằng phương thức GET)
        response = self.client.get(self.login_url)

        # Hệ thống phải lập tức đẩy văng ra trang chủ (302)
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, self.index_url)


@patch('django_recaptcha.fields.ReCaptchaField.clean', return_value='PASSED')
class NextRedirectTests(TestCase):
    UNSAFE = ('//evil.com', 'https://evil.com', r'/\evil.com', 'javascript:alert(1)', 'store:index', 'undefined')

    def setUp(self):
        self.user = make_customer()

    def login(self, next_url):
        return self.client.post(
            reverse('userauths:sign-in') + '?' + urlencode({'next': next_url}),
            {'email': self.user.email, 'password': PASSWORD},
        )

    def test_login_ignores_unsafe_next(self, _captcha):
        for next_url in self.UNSAFE:
            with self.subTest(next_url):
                self.client.logout()
                self.assertRedirects(self.login(next_url), reverse('store:index'))

    def test_login_follows_internal_next(self, _captcha):
        self.assertRedirects(self.login('/customer/orders/'), '/customer/orders/')

    def test_signup_ignores_unsafe_next(self, _captcha):
        for index, next_url in enumerate(self.UNSAFE):
            with self.subTest(next_url):
                self.client.logout()
                response = self.client.post(
                    reverse('userauths:sign-up') + '?' + urlencode({'next': next_url}),
                    signup_data(email=f'new{index}@example.com'),
                )
                self.assertRedirects(response, reverse('userauths:sign-up-verify'))
                response = self.client.post(
                    reverse('userauths:sign-up-verify') + '?' + urlencode({'next': next_url}), {'code': last_code()}
                )
                self.assertRedirects(response, reverse('store:index'))


def signup_data(**overrides):
    return {
        'full_name': 'New User', 'mobile': '0987654321', 'email': 'new@example.com',
        'password1': PASSWORD, 'password2': PASSWORD, 'user_type': 'Customer', **overrides,
    }


@patch('django_recaptcha.fields.ReCaptchaField.clean', return_value='PASSED')
class EmailNormalizationTests(TestCase):
    def test_signup_lowercases_email_and_rejects_case_variant(self, _captcha):
        url = reverse('userauths:sign-up')

        self.client.post(url, signup_data(email=' New@Example.COM '))
        self.client.post(reverse('userauths:sign-up-verify'), {'code': last_code()})
        self.client.logout()
        response = self.client.post(url, signup_data(email='NEW@example.com'))

        self.assertIn('email', response.context['form'].errors)
        self.assertEqual(User.objects.get().email, 'new@example.com')

    def test_login_is_case_insensitive_even_for_legacy_uppercase_email(self, _captcha):
        user = make_customer()
        User.objects.filter(pk=user.pk).update(email='Customer@Example.com')

        self.client.post(reverse('userauths:sign-in'), {'email': 'CUSTOMER@example.com', 'password': PASSWORD})

        self.assertEqual(self.client.session['_auth_user_id'], str(user.pk))

    def test_vendor_signup_creates_vendor_that_can_open_dashboard(self, _captcha):
        self.client.post(reverse('userauths:sign-up'), signup_data(user_type='Vendor'))
        self.client.post(reverse('userauths:sign-up-verify'), {'code': last_code()})

        self.assertEqual(self.client.get(reverse('vendor:dashboard')).status_code, 200)


class LogoutTests(TestCase):
    def test_logout_requires_post(self):
        self.client.force_login(make_customer())
        url = reverse('userauths:sign-out')

        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertIn('_auth_user_id', self.client.session)
        self.client.post(url)
        self.assertNotIn('_auth_user_id', self.client.session)


class UserAdminTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser(username='admin', email='admin@example.com', password=PASSWORD)
        self.client.force_login(self.admin_user)
        self.add_url = reverse('admin:userauths_user_add')

    def test_created_user_has_hashed_password(self):
        self.assertEqual(self.client.get(self.add_url).status_code, 200)
        self.client.post(self.add_url, {
            'email': 'Staff@Example.com', 'username': '', 'password1': PASSWORD, 'password2': PASSWORD,
        })

        user = User.objects.get(email='staff@example.com')
        self.assertNotEqual(user.password, PASSWORD)
        self.assertTrue(user.check_password(PASSWORD))

    def test_weak_password_and_duplicate_email_are_rejected(self):
        response = self.client.post(self.add_url, {
            'email': 'ADMIN@example.com', 'username': 'x', 'password1': '1', 'password2': '1',
        })

        self.assertEqual(set(response.context['adminform'].form.errors), {'email', 'password2'})

    def test_change_page_never_overwrites_password(self):
        user = make_customer()
        url = reverse('admin:userauths_user_change', args=[user.pk])
        self.assertEqual(self.client.get(url).status_code, 200)

        self.client.post(url, {
            'email': user.email, 'username': 'renamed', 'password': 'plaintext', 'is_active': 'on',
            'date_joined_0': '2026-01-01', 'date_joined_1': '00:00:00',
        })

        user.refresh_from_db()
        self.assertEqual(user.username, 'renamed')
        self.assertTrue(user.check_password(PASSWORD))

    def test_admin_image_uploads_are_validated(self):
        profile = make_customer().profile
        response = self.client.post(reverse('admin:userauths_profile_change', args=[profile.pk]), {
            'user': profile.user_id, 'full_name': 'A', 'mobile': '1', 'user_type': 'Customer',
            'image': SimpleUploadedFile('evil.png', b'<script>', content_type='image/png'),
        })

        self.assertIn('image', response.context['adminform'].form.errors)


@override_settings(AXES_ENABLED=True, AXES_FAILURE_LIMIT=3)
@patch('django_recaptcha.fields.ReCaptchaField.clean', return_value='PASSED')
class LoginLockoutTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username='admin', email='admin@example.com', password=PASSWORD)
        self.site_login = reverse('userauths:sign-in')
        self.admin_login = reverse('admin:login')

    def fail(self, times, url=None, field='email', email='admin@example.com'):
        return [self.client.post(url or self.site_login, {field: email, 'password': 'bad'}) for _ in range(times)]

    def test_sign_in_locks_even_with_correct_password(self, _captcha):
        self.assertEqual(self.fail(3)[-1].status_code, 429)

        response = self.client.post(self.site_login, {'email': self.user.email, 'password': PASSWORD})

        self.assertEqual(response.status_code, 429)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_admin_login_is_locked(self, _captcha):
        self.fail(3, self.admin_login, 'username')

        response = self.client.post(self.admin_login, {'username': self.user.email, 'password': PASSWORD})

        self.assertEqual(response.status_code, 429)

    def test_site_and_admin_share_one_counter_for_any_email_case(self, _captcha):
        self.fail(2, email='ADMIN@example.com')
        self.assertEqual(self.fail(1, self.admin_login, 'username', 'Admin@example.com')[0].status_code, 429)

    def test_lock_does_not_affect_same_account_from_another_ip(self, _captcha):
        self.fail(3)

        response = self.client.post(
            self.site_login, {'email': self.user.email, 'password': PASSWORD}, REMOTE_ADDR='10.0.0.9'
        )

        self.assertEqual(response.status_code, 302)


@override_settings(RATE_LIMIT_ENABLED=True)
class RateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = make_customer()
        vendor = make_vendor()
        order = make_order(self.user, make_product(vendor))
        blog = Blog.objects.create(title='Post', author=vendor, image='a.png')
        self.endpoints = {
            'sign_up': (reverse('userauths:sign-up'), False),
            'login': (reverse('userauths:sign-in'), False),
            'password_reset_ip': (reverse('password_reset'), False),
            'verify_code': (reverse('userauths:sign-up-verify'), False),
            'contact': (reverse('store:contact'), False),
            'create_comment': (reverse('blog:create_comment', args=[blog.slug]), False),
            'order_tracker': (reverse('store:order_tracker_page'), False),
            'coupon_apply': (reverse('store:coupon_apply', args=[order.order_id]), True),
            'change_password': (reverse('customer:change_password'), True),
        }

    def test_every_endpoint_returns_429_above_limit(self):
        for scope, (url, needs_login) in self.endpoints.items():
            limits = {**settings.RATE_LIMITS, scope: (2, 60)}
            with self.subTest(scope), self.settings(RATE_LIMITS=limits):
                if needs_login:
                    self.client.force_login(self.user)
                statuses = [self.client.post(url, {}).status_code for _ in range(3)]
                self.assertNotIn(429, statuses[:2])
                self.assertEqual(statuses[2], 429)
                self.assertNotEqual(self.client.get(url).status_code, 429)
                self.client.logout()

    def test_cache_outage_does_not_block_the_page(self):
        with patch("plugin.rate_limit.cache.add", side_effect=RedisConnectionError), \
                self.assertLogs("plugin.rate_limit", "ERROR"):
            self.assertEqual(self.client.post(reverse('userauths:sign-in'), {}).status_code, 200)

    def test_admin_login_is_limited_per_ip_across_emails(self):
        with self.settings(RATE_LIMITS={**settings.RATE_LIMITS, 'login': (2, 60)}):
            statuses = [
                self.client.post(reverse('admin:login'), {'username': f'u{i}@example.com', 'password': 'x'}).status_code
                for i in range(3)
            ]

        self.assertEqual(statuses, [200, 200, 429])

    def test_password_reset_mails_to_one_address_are_limited_across_ips(self):
        limit = settings.RATE_LIMITS['email_code'][0]
        for i in range(limit + 2):
            self.client.post(reverse('password_reset'), {'email': 'Customer@example.com'}, REMOTE_ADDR=f'10.0.0.{i}')

        self.assertEqual(len(mail.outbox), limit)


class ClientIpTests(SimpleTestCase):
    def ip(self, forwarded, proxies):
        request = RequestFactory().get('/', HTTP_X_FORWARDED_FOR=forwarded, REMOTE_ADDR='10.0.0.1')
        with self.settings(TRUSTED_PROXY_COUNT=proxies):
            return client_ip(request)

    def test_forwarded_header_is_ignored_without_trusted_proxy(self):
        self.assertEqual(self.ip('1.2.3.4', 0), '10.0.0.1')

    def test_spoofed_entries_left_of_trusted_proxy_are_ignored(self):
        self.assertEqual(self.ip('6.6.6.6, 1.2.3.4', 1), '1.2.3.4')
        self.assertEqual(self.ip('6.6.6.6, 1.2.3.4, 10.0.0.2', 2), '1.2.3.4')

    def test_invalid_or_short_header_falls_back_to_remote_addr(self):
        self.assertEqual(self.ip('garbage', 1), '10.0.0.1')
        self.assertEqual(self.ip('1.2.3.4', 2), '10.0.0.1')
