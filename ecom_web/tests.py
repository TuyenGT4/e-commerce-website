import json
import logging
import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from ecom_web.logging_filters import RedactSensitiveFilter
from userauths.models import User

SECRET_KEY = "test-only-0123456789abcdefghijklmnopqrstuvwxyz-0123456789"

ADMIN_ROUTES = (
    "[str(p.pattern) for p in __import__('ecom_web.urls').urls.urlpatterns"
    " if getattr(p, 'app_name', None) == 'admin']"
)


def load_settings(module, expression, **env):
    """Nạp settings trong tiến trình riêng và in `expression` dạng JSON (`s` là settings)."""
    code = (
        "import json, django; django.setup();"
        "from django.conf import settings as s;"
        f"print(json.dumps({expression}))"
    )
    return subprocess.run(
        [sys.executable, "-W", "ignore", "-c", code],
        cwd=settings.BASE_DIR,
        env={"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": module, "SECRET_KEY": SECRET_KEY, **env},
        capture_output=True,
        text=True,
        check=False,
    )


class RedactSensitiveFilterTests(SimpleTestCase):
    def redact(self, message, *args, exc_info=None):
        record = logging.LogRecord("store", logging.INFO, __file__, 1, message, args, exc_info)
        return record, RedactSensitiveFilter().filter(record)

    def test_redacts_sensitive_values_passed_as_args(self):
        _, result = self.redact(
            "%s | %s | %s | %s",
            "khach@example.com", "4242 4242 4242 4242", "sk_live_abc123", "Bearer abcdef123456",
        )

        self.assertEqual(result.getMessage(), "[EMAIL] | [CARD] | [STRIPE] | Bearer [TOKEN]")

    def test_keeps_order_id_and_original_record(self):
        record, result = self.redact("Order %s for %s", "123456", "khach@example.com")

        self.assertEqual(result.getMessage(), "Order 123456 for [EMAIL]")
        self.assertEqual(record.getMessage(), "Order 123456 for khach@example.com")

    def test_malformed_log_call_does_not_raise(self):
        _, result = self.redact("a %s %s", "b")

        self.assertEqual(result.getMessage(), "a %s %s [LOG ARGS INVALID]")

    def test_redacts_traceback(self):
        try:
            raise ValueError("khach@example.com")
        except ValueError:
            _, result = self.redact("failed", exc_info=sys.exc_info())

        output = logging.Formatter().format(result)
        self.assertIn("ValueError: [EMAIL]", output)
        self.assertNotIn("khach@example.com", output)


class ProdSettingsTests(SimpleTestCase):
    module = "ecom_web.settings.prod"

    def load(self, expression, **env):
        result = load_settings(self.module, expression, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_debug_stays_off_even_when_env_enables_it(self):
        self.assertIs(self.load("s.DEBUG", DEBUG="True"), False)

    def test_dev_only_app_is_not_loaded(self):
        self.assertNotIn("django_extensions", self.load("list(s.INSTALLED_APPS)"))

    def test_hosts_and_origins_come_from_env(self):
        value = self.load(
            "[s.ALLOWED_HOSTS, s.CSRF_TRUSTED_ORIGINS]",
            ALLOWED_HOSTS="a.com, b.com,", CSRF_TRUSTED_ORIGINS="https://a.com",
        )

        self.assertEqual(value, [["a.com", "b.com"], ["https://a.com"]])

    def test_wildcard_host_is_rejected(self):
        result = load_settings(self.module, "1", ALLOWED_HOSTS="*")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ALLOWED_HOSTS", result.stderr)

    def test_database_uses_ssl_and_persistent_connections(self):
        value = self.load(
            "[s.DATABASES['default'][k] for k in ('OPTIONS', 'CONN_MAX_AGE')]",
            DB_CONN_MAX_AGE="30", DB_SSLMODE="verify-full",
        )

        self.assertEqual(value, [{"sslmode": "verify-full"}, 30])

    def test_admin_is_mounted_only_at_configured_url(self):
        self.assertEqual(self.load(ADMIN_ROUTES, ADMIN_URL=""), [])
        self.assertEqual(self.load(ADMIN_ROUTES, ADMIN_URL="/secret-panel"), ["secret-panel/"])


class AdminImportExportTests(TestCase):
    """L-03: các trang Import/Export từng trả lỗi 500 vì thiếu app import_export."""

    def test_import_and_export_pages_render(self):
        admin_user = User.objects.create_superuser(
            email="admin@example.com", password="StrongPass123!", username="admin"
        )
        self.client.force_login(admin_user)

        for action in ("import", "export"):
            with self.subTest(action=action):
                response = self.client.get(reverse(f"admin:customer_address_{action}"))
                self.assertEqual(response.status_code, 200)
