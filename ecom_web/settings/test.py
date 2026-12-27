"""Cấu hình cho pytest. Không cần .env, không chạm database hay dịch vụ thật."""

import os

# base.py bắt buộc có SECRET_KEY, nên phải đặt trước khi import.
os.environ["SECRET_KEY"] = "test-only-secret-key-not-used-anywhere-else-0123456789"

from .base import *  # noqa: E402, F403

DEBUG = False
ALLOWED_HOSTS = ["testserver", "localhost"]
CSRF_TRUSTED_ORIGINS = []
ADMIN_URL = "admin/"

# Mặc định SQLite và cache trong bộ nhớ. CI đặt TEST_DB_HOST và TEST_REDIS_URL để chạy trên PostgreSQL
# và Redis thật. Tên biến riêng để không bao giờ vô tình dùng database hay Redis của .env.
if os.environ.get("TEST_DB_HOST"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": os.environ["TEST_DB_HOST"],
            "PORT": os.environ.get("TEST_DB_PORT", "5432"),
            "NAME": os.environ.get("TEST_DB_NAME", "fastcart"),
            "USER": os.environ.get("TEST_DB_USER", "fastcart"),
            "PASSWORD": os.environ.get("TEST_DB_PASSWORD", ""),
        }
    }
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}

# Test xóa toàn bộ cache, nên TEST_REDIS_URL phải trỏ tới Redis dùng riêng cho test.
if os.environ.get("TEST_REDIS_URL"):
    CACHES = {
        "default": {"BACKEND": "django_redis.cache.RedisCache", "LOCATION": os.environ["TEST_REDIS_URL"]}
    }
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

# Task chạy ngay trong test. Broker trong bộ nhớ để không bao giờ chạm tới Redis thật.
CELERY_TASK_ALWAYS_EAGER = True
CELERY_BROKER_URL = "memory://"
CELERY_RESULT_BACKEND = None
CELERY_TASK_IGNORE_RESULT = True

# Ảnh tải lên trong test chỉ nằm trong bộ nhớ, không ghi vào media/.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Không quét STATIC_ROOT lúc khởi động: test không chạy collectstatic nên thư mục này không có.
WHITENOISE_AUTOREFRESH = True

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
SECURE_SSL_REDIRECT = False

# Test về giới hạn tần suất tự bật lại bằng override_settings.
AXES_ENABLED = False
RATE_LIMIT_ENABLED = False
TRUSTED_PROXY_COUNT = 0
REVIEW_REQUIRE_DELIVERED = True

# Ghi đè khóa thật nếu máy dev có .env, để test không bao giờ gọi dịch vụ thật.
STRIPE_PUBLIC_KEY = "pk_test_dummy"
STRIPE_SECRET_KEY = "sk_test_dummy"
STRIPE_WEBHOOK_SECRET = "whsec_test_dummy"
PAYPAL_CLIENT_ID = "dummy"
PAYPAL_SECRET_ID = "dummy"
PAYPAL_WEBHOOK_ID = "dummy-webhook-id"
PAYPAL_MODE = "sandbox"
PAYPAL_API_BASE_URL = "https://api-m.sandbox.paypal.com"
RECAPTCHA_PUBLIC_KEY = "dummy"
RECAPTCHA_PRIVATE_KEY = "dummy"
ANYMAIL = {}
