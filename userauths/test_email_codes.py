from datetime import timedelta
from smtplib import SMTPServerDisconnected
from unittest.mock import patch

from axes.models import AccessAttempt
from django.contrib.auth.hashers import check_password
from django.core import mail
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from kombu.exceptions import OperationalError as BrokerError

from ecom_web.testing import PASSWORD, last_code, make_customer
from userauths.models import EmailCode, User
from userauths.tasks import send_email_code
from vendor.models import Vendor

SIGN_UP = "/auth/sign-up/"
SIGN_UP_VERIFY = "/auth/sign-up/verify/"
SIGN_UP_RESEND = "/auth/sign-up/resend/"
RESET = "/password-reset/"
RESET_VERIFY = "/password-reset/verify/"
RESET_RESEND = "/password-reset/resend/"
RESET_CONFIRM = "/password-reset/new-password/"
NEW_PASSWORD = "Another-Pass-456"
EMAIL = "new@example.com"


def signup_data(**overrides):
    return {
        "full_name": "New User", "mobile": "0987654321", "email": EMAIL,
        "password1": PASSWORD, "password2": PASSWORD, "user_type": "Customer", **overrides,
    }


def wrong_code():
    return "000000" if last_code() != "000000" else "111111"


def shown_messages(response):
    return " ".join(str(message) for message in response.context["messages"])


def allow_resend():
    EmailCode.objects.update(requested_at=timezone.now() - timedelta(minutes=2))


def expire_codes():
    EmailCode.objects.update(expires_at=timezone.now() - timedelta(seconds=1))


class CaptchaPassedTestCase(TestCase):
    def setUp(self):
        captcha = patch("django_recaptcha.fields.ReCaptchaField.clean", return_value="PASSED")
        captcha.start()
        self.addCleanup(captcha.stop)


class SignUpCodeTests(CaptchaPassedTestCase):
    def sign_up(self, client=None, **overrides):
        return (client or self.client).post(SIGN_UP, signup_data(**overrides))

    def enter(self, code, client=None):
        return (client or self.client).post(SIGN_UP_VERIFY, {"code": code}, follow=True)

    def test_account_is_created_only_after_the_correct_code(self):
        self.assertRedirects(self.sign_up(), SIGN_UP_VERIFY)
        self.assertEqual(mail.outbox[0].to, [EMAIL])
        self.assertFalse(User.objects.exists())

        response = self.enter(wrong_code())
        self.assertIn("incorrect or has expired", shown_messages(response))
        self.assertFalse(User.objects.exists())

        self.enter(last_code())
        user = User.objects.get(email=EMAIL)
        self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual((user.profile.full_name, user.profile.mobile), ("New User", "0987654321"))
        self.assertFalse(EmailCode.objects.exists())

    def test_code_with_spaces_is_accepted(self):
        self.sign_up()
        code = last_code()
        self.enter(f" {code[:3]} {code[3:]} ")
        self.assertTrue(User.objects.exists())

    def test_malformed_code_does_not_use_up_an_attempt(self):
        self.sign_up()
        for code in ("", "12345", "abcdef", "１２３４５６"):
            self.assertIn("ode", shown_messages(self.enter(code)))
        self.assertEqual(EmailCode.objects.get().attempts, 0)

    def test_expired_code_is_rejected(self):
        self.sign_up()
        expire_codes()
        self.assertIn("has expired", shown_messages(self.enter(last_code())))
        self.assertFalse(User.objects.exists())

    def test_correct_code_is_rejected_after_too_many_wrong_attempts(self):
        self.sign_up()
        for _ in range(5):
            self.enter(wrong_code())
        self.assertIn("Too many wrong attempts", shown_messages(self.enter(last_code())))
        self.assertFalse(User.objects.exists())

    def test_resend_replaces_the_code_and_attempts(self):
        self.sign_up()
        old_code = last_code()
        response = self.client.post(SIGN_UP_RESEND, follow=True)
        self.assertIn("Please wait", shown_messages(response))
        self.assertEqual(len(mail.outbox), 1)

        allow_resend()
        EmailCode.objects.update(attempts=5)
        with patch("userauths.email_codes.secrets.randbelow", return_value=(int(old_code) + 1) % 10**6):
            self.client.post(SIGN_UP_RESEND)
        self.assertEqual(len(mail.outbox), 2)
        self.enter(old_code)
        self.assertFalse(User.objects.exists())
        self.enter(last_code())
        self.assertTrue(User.objects.exists())

    def test_late_task_does_not_replace_a_newer_code(self):
        self.sign_up()
        row = EmailCode.objects.get()
        send_email_code.delay(row.pk, (row.requested_at - timedelta(minutes=2)).isoformat())
        self.assertEqual(len(mail.outbox), 1)
        self.enter(last_code())
        self.assertTrue(User.objects.exists())

    def test_code_from_another_browser_is_useless(self):
        """Kẻ khác đăng ký cùng email với mật khẩu của họ thì mã đó không dùng được trong phiên của chủ email."""
        attacker = Client()
        self.sign_up()
        victim_code = last_code()
        self.sign_up(attacker, password1=NEW_PASSWORD, password2=NEW_PASSWORD)
        attacker_code = last_code()
        if victim_code != attacker_code:
            self.enter(attacker_code)
            self.assertFalse(User.objects.exists())
        self.enter(victim_code)
        self.assertTrue(User.objects.get().check_password(PASSWORD))

        # Phiên còn lại không tạo được tài khoản thứ hai với cùng email.
        response = self.enter(attacker_code, attacker)
        self.assertIn("already in use", shown_messages(response))
        self.assertEqual(User.objects.count(), 1)

    def test_code_and_password_are_stored_hashed(self):
        self.sign_up()
        row = EmailCode.objects.get()
        self.assertNotIn(last_code(), row.code_hash)
        self.assertTrue(check_password(PASSWORD, row.payload["password"]))
        self.assertNotIn(PASSWORD, str(row.payload))

    def test_failed_email_is_reported_and_nothing_is_kept(self):
        failures = (
            patch.object(EmailMultiAlternatives, "send", side_effect=SMTPServerDisconnected("down")),
            patch.object(send_email_code, "delay", side_effect=BrokerError("down")),
        )
        for failure in failures:
            with self.subTest(failure), failure, self.assertLogs("userauths.tasks", "ERROR"):
                response = self.sign_up()
                self.assertEqual(response.status_code, 200)
                self.assertIn("could not send the email", shown_messages(response))
                self.assertFalse(EmailCode.objects.exists())

    def test_next_survives_the_code_step(self):
        response = self.client.post(f"{SIGN_UP}?next=/cart/", signup_data())
        self.assertRedirects(response, f"{SIGN_UP_VERIFY}?next=%2Fcart%2F")
        self.assertContains(self.client.get(response.url), f"{SIGN_UP_RESEND}?next=%2Fcart%2F")
        self.assertEqual(self.client.post(response.url, {"code": last_code()}).url, "/cart/")

    def test_verify_page_without_pending_sign_up_goes_back(self):
        self.assertRedirects(self.client.get(SIGN_UP_VERIFY), SIGN_UP)
        self.assertRedirects(self.client.post(SIGN_UP_RESEND), SIGN_UP)
        self.assertEqual(self.client.get(SIGN_UP_RESEND).status_code, 405)

    def test_missing_confirmation_and_weak_password_are_rejected(self):
        response = self.sign_up(password2="")
        self.assertEqual(set(response.context["form"].errors), {"password2"})
        # Mỗi lỗi chỉ báo một lần, ở ô mật khẩu.
        response = self.sign_up(password1="123", password2="123")
        self.assertEqual(set(response.context["form"].errors), {"password1"})
        self.assertFalse(EmailCode.objects.exists())

    def test_vendor_with_a_long_name_gets_a_slug_that_fits(self):
        self.sign_up(user_type="Vendor", full_name="a" * 100)
        self.enter(last_code())
        self.assertEqual(len(Vendor.objects.get().slug), 50)

    def test_old_rows_are_deleted(self):
        self.sign_up()
        EmailCode.objects.update(created_at=timezone.now() - timedelta(days=2))
        self.sign_up(email="other@example.com")
        self.assertEqual(EmailCode.objects.get().email, "other@example.com")


class PasswordResetCodeTests(CaptchaPassedTestCase):
    def setUp(self):
        super().setUp()
        self.user = make_customer()

    def request_code(self, email=None):
        return self.client.post(RESET, {"email": email or self.user.email})

    def enter(self, code):
        return self.client.post(RESET_VERIFY, {"code": code}, follow=True)

    def set_password(self, password=NEW_PASSWORD, confirm=None):
        return self.client.post(
            RESET_CONFIRM, {"new_password1": password, "new_password2": confirm or password}, follow=True
        )

    def assert_password(self, password):
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(password))

    def test_full_flow_changes_password_and_logs_out_other_sessions(self):
        other_browser = Client()
        other_browser.force_login(self.user)

        self.assertRedirects(self.request_code("CUSTOMER@example.com"), RESET_VERIFY)
        self.assertEqual(self.enter(last_code()).redirect_chain, [(RESET_CONFIRM, 302)])
        response = self.set_password()

        self.assertRedirects(response, reverse("userauths:sign-in"))
        self.assert_password(NEW_PASSWORD)
        self.assertEqual(other_browser.get(reverse("customer:dashboard")).status_code, 302)
        self.assertFalse(EmailCode.objects.exists())
        self.assertRedirects(self.client.get(RESET_CONFIRM), RESET)

    def test_new_password_page_needs_the_correct_code(self):
        self.request_code()
        self.set_password()
        self.enter(wrong_code())
        self.set_password()
        self.assert_password(PASSWORD)

    def test_expired_code_and_too_many_attempts_are_rejected(self):
        self.request_code()
        expire_codes()
        self.assertIn("has expired", shown_messages(self.enter(last_code())))
        self.request_code()
        for _ in range(5):
            self.enter(wrong_code())
        self.assertIn("Too many wrong attempts", shown_messages(self.enter(last_code())))
        self.set_password()
        self.assert_password(PASSWORD)

    def test_time_to_choose_a_password_is_limited(self):
        self.request_code()
        self.enter(last_code())
        EmailCode.objects.update(verified_at=timezone.now() - timedelta(minutes=11))
        self.set_password()
        self.assert_password(PASSWORD)

    def test_password_errors_are_shown(self):
        self.request_code()
        self.enter(last_code())
        self.assertIn("too short", shown_messages(self.set_password("123")))
        self.assertIn("didn", shown_messages(self.set_password(NEW_PASSWORD, "Different-789")))
        self.assert_password(PASSWORD)
        self.set_password()
        self.assert_password(NEW_PASSWORD)

    def test_unknown_or_inactive_email_looks_the_same_but_gets_no_mail(self):
        make_customer("off@example.com")
        User.objects.filter(email="off@example.com").update(is_active=False)
        for email in ("nobody@example.com", "off@example.com"):
            with self.subTest(email):
                self.assertRedirects(self.request_code(email), RESET_VERIFY)
                self.assertContains(self.client.get(RESET_VERIFY), "If an account exists")
                self.assertIn("incorrect or has expired", shown_messages(self.enter("123456")))
                for _ in range(4):
                    self.enter("123456")
                self.assertIn("Too many wrong attempts", shown_messages(self.enter("123456")))
        self.assertEqual(mail.outbox, [])

    def test_mail_failure_does_not_reveal_that_the_account_exists(self):
        with patch.object(EmailMultiAlternatives, "send", side_effect=OSError("down")), \
                self.assertLogs("userauths.tasks", "ERROR"):
            self.assertRedirects(self.request_code(), RESET_VERIFY)

    def test_resend_sends_a_new_code(self):
        self.request_code()
        allow_resend()
        self.assertRedirects(self.client.post(RESET_RESEND), RESET_VERIFY)
        self.assertEqual(len(mail.outbox), 2)
        self.enter(last_code())
        self.set_password()
        self.assert_password(NEW_PASSWORD)

    def test_sign_up_code_cannot_reset_a_password(self):
        self.client.post(SIGN_UP, signup_data())
        self.assertRedirects(self.client.post(RESET_VERIFY, {"code": last_code()}), RESET)

    @override_settings(AXES_ENABLED=True, AXES_FAILURE_LIMIT=2)
    def test_reset_unlocks_login(self):
        sign_in = reverse("userauths:sign-in")
        for _ in range(2):
            self.client.post(sign_in, {"email": self.user.email, "password": "bad"})
        self.assertTrue(AccessAttempt.objects.exists())
        self.request_code()
        self.enter(last_code())
        self.set_password()

        self.assertEqual(
            self.client.post(sign_in, {"email": self.user.email, "password": NEW_PASSWORD}).status_code, 302
        )

    def test_password_with_surrounding_spaces_works_at_login(self):
        self.request_code()
        self.enter(last_code())
        self.set_password(" Spaced-Pass-99 ")
        self.client.post(reverse("userauths:sign-in"), {"email": self.user.email, "password": " Spaced-Pass-99 "})
        self.assertIn("_auth_user_id", self.client.session)


@override_settings(RATE_LIMIT_ENABLED=True)
class EmailCodeLimitTests(CaptchaPassedTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def test_resends_count_towards_the_limit_per_address(self):
        self.client.post(SIGN_UP, signup_data())
        for _ in range(6):
            allow_resend()
            response = self.client.post(SIGN_UP_RESEND, follow=True)
        self.assertEqual(len(mail.outbox), 5)
        self.assertIn("Too many codes", shown_messages(response))
