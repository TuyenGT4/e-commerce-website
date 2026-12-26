"""Healthcheck, log JSON và lọc dữ liệu gửi Sentry."""

import json
import logging
import sys
from importlib.util import find_spec
from unittest import skipUnless
from unittest.mock import patch

from django.db import DatabaseError
from django.test import SimpleTestCase, TestCase, override_settings

from ecom_web import healthcheck
from ecom_web.logging_filters import JsonFormatter, RedactSensitiveFilter
from ecom_web.sentry import scrub_event
from ecom_web.tests import load_settings


class HealthcheckTests(TestCase):
    def get(self, **extra):
        return self.client.get("/healthz/", **extra)

    def test_healthy_returns_200(self):
        response = self.get()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "db": "ok", "cache": "ok"})
        self.assertIn("no-store", response["Cache-Control"])

    def test_database_failure_returns_503_without_details(self):
        with patch.object(healthcheck, "check_database", side_effect=DatabaseError("password=hunter2")):
            with self.assertLogs("ecom_web.healthcheck", "ERROR") as logs:
                response = self.get()

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "error", "db": "error", "cache": "ok"})
        self.assertNotIn("hunter2", " ".join(logs.output))

    def test_cache_failure_returns_503(self):
        with patch.object(healthcheck.cache, "set", side_effect=ConnectionError("redis://:secret@redis")):
            with self.assertLogs("ecom_web.healthcheck", "ERROR"):
                response = self.get()

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "error", "db": "ok", "cache": "error"})

    def test_cache_that_loses_writes_is_unhealthy(self):
        with patch.object(healthcheck.cache, "get", return_value=None):
            with self.assertLogs("ecom_web.healthcheck", "ERROR"):
                response = self.get()

        self.assertEqual(response.status_code, 503)

    @override_settings(SECURE_SSL_REDIRECT=True, ALLOWED_HOSTS=["shop.example.com"])
    def test_internal_call_is_neither_redirected_nor_blocked_by_host(self):
        response = self.get(HTTP_HOST="127.0.0.1:8000")

        self.assertEqual(response.status_code, 200)

    @override_settings(SECURE_SSL_REDIRECT=True)
    def test_other_pages_are_still_redirected(self):
        self.assertEqual(self.client.get("/").status_code, 301)

    def test_post_is_not_allowed(self):
        self.assertEqual(self.client.post("/healthz/").status_code, 405)


class JsonLoggingTests(SimpleTestCase):
    def format(self, message, *args, exc_info=None):
        record = logging.LogRecord("store", logging.ERROR, __file__, 1, message, args, exc_info)
        return JsonFormatter().format(RedactSensitiveFilter().filter(record))

    def test_output_is_one_json_line_with_redacted_message_and_traceback(self):
        try:
            raise ValueError("khach@example.com")
        except ValueError:
            output = self.format('Order "%s"\nfor %s', "1", "khach@example.com", exc_info=sys.exc_info())

        self.assertNotIn("\n", output)
        self.assertNotIn("khach@example.com", output)
        data = json.loads(output)
        self.assertEqual((data["level"], data["logger"]), ("ERROR", "store"))
        self.assertEqual(data["message"], 'Order "1"\nfor [EMAIL]')
        self.assertIn("ValueError: [EMAIL]", data["exception"])

    def test_password_reset_token_is_redacted(self):
        output = self.format("Not Found: %s", "/password-reset/MQ/abc123-def456/")

        self.assertNotIn("abc123-def456", output)


class SentryTests(SimpleTestCase):
    def test_scrub_event_redacts_nested_strings(self):
        event = {
            "logentry": {"message": "Mail to %s", "params": ["khach@example.com"]},
            "request": {"url": "https://shop.test/password-reset/MQ/abc123-def456/"},
            "level": "error",
        }

        result = scrub_event(event, {})

        self.assertNotIn("khach@example.com", json.dumps(result))
        self.assertNotIn("abc123-def456", json.dumps(result))
        self.assertEqual(result["level"], "error")
        self.assertEqual(event["logentry"]["params"], ["khach@example.com"])


def load_prod(case, expression, **env):
    result = load_settings("ecom_web.settings.prod", expression, **env)
    case.assertEqual(result.returncode, 0, result.stderr)
    return json.loads(result.stdout)


class ProdLoggingTests(SimpleTestCase):
    def test_logs_are_json(self):
        self.assertEqual(load_prod(self, "s.LOGGING['handlers']['console']['formatter']"), "json")


@skipUnless(find_spec("sentry_sdk"), "sentry-sdk thuộc nhóm prod: uv sync --all-groups")
class ProdSentryTests(SimpleTestCase):
    expression = (
        "(lambda c: [c.is_active(), c.options.get('send_default_pii'), c.options.get('include_local_variables')])"
        "(__import__('sentry_sdk').get_client())"
    )

    def test_sentry_is_off_without_dsn(self):
        self.assertIs(load_prod(self, self.expression)[0], False)

    def test_sentry_starts_with_dsn_and_without_pii(self):
        value = load_prod(self, self.expression, SENTRY_DSN="https://key@o1.ingest.sentry.io/1")

        self.assertEqual(value, [True, False, False])
