"""Cấu hình production. Mặc định của wsgi.py và asgi.py."""

import warnings

from django.core.exceptions import ImproperlyConfigured

from ecom_web.sentry import init_sentry

from .base import *  # noqa: F403
from .base import DATABASES, LOGGING, STORAGES, env

DEBUG = False

# HTTPS
# Chỉ an toàn khi app đứng sau proxy luôn tự ghi đè header X-Forwarded-Proto.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
# Khớp với header Nginx đặt, để chạy không có Nginx (PaaS) vẫn như nhau.
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

DATABASES = {
    "default": {
        **DATABASES["default"],
        "CONN_MAX_AGE": env.int("DB_CONN_MAX_AGE", 60),
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {
            "sslmode": env("DB_SSLMODE", "require"),
            # Database không phản hồi thì /healthz/ và request báo lỗi sớm, không treo worker.
            "connect_timeout": env.int("DB_CONNECT_TIMEOUT", 5),
        },
    }
}

# Static: tên file kèm mã băm và nén sẵn. Bắt buộc chạy `collectstatic` trước khi khởi động.
STORAGES = {
    **STORAGES,
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# Media trên AWS S3 hoặc dịch vụ tương thích (Cloudflare R2). Static vẫn do WhiteNoise phục vụ.
if env.bool("USE_S3", False):
    bucket_name = env("AWS_STORAGE_BUCKET_NAME", "")
    if not bucket_name:
        raise ImproperlyConfigured("USE_S3=True thì phải đặt AWS_STORAGE_BUCKET_NAME.")
    # CKEditor ghi thẳng URL ảnh vào nội dung bài, nên URL phải công khai và không hết hạn.
    custom_domain = env("AWS_S3_CUSTOM_DOMAIN", "")
    if not custom_domain:
        raise ImproperlyConfigured("USE_S3=True thì phải đặt AWS_S3_CUSTOM_DOMAIN (domain công khai của bucket).")
    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": bucket_name,
            # Để None thì boto3 tự lấy khóa từ IAM role hoặc cấu hình AWS của máy.
            "access_key": env("AWS_ACCESS_KEY_ID", "") or None,
            "secret_key": env("AWS_SECRET_ACCESS_KEY", "") or None,
            "region_name": env("AWS_S3_REGION_NAME", "") or None,
            "endpoint_url": env("AWS_S3_ENDPOINT_URL", "") or None,
            "custom_domain": custom_domain,
            "signature_version": "s3v4",
            # Trùng tên thì thêm hậu tố, không ghi đè ảnh đã có.
            "file_overwrite": False,
            # Quyền đọc đặt ở bucket, R2 và bucket S3 mới không dùng ACL.
            "default_acl": None,
        },
    }

# Log JSON mỗi dòng một record, vẫn qua bộ lọc dữ liệu nhạy cảm của base.py.
LOGGING = {
    **LOGGING,
    "formatters": {**LOGGING["formatters"], "json": {"()": "ecom_web.logging_filters.JsonFormatter"}},
    "handlers": {"console": {**LOGGING["handlers"]["console"], "formatter": "json"}},
}

SENTRY_DSN = env("SENTRY_DSN", "")
if SENTRY_DSN:
    init_sentry(
        SENTRY_DSN,
        environment=env("SENTRY_ENVIRONMENT", "production"),
        traces_sample_rate=env.float("SENTRY_TRACES_SAMPLE_RATE", 0.0),
    )

# Không có giá trị mặc định: thiếu ADMIN_URL thì trang quản trị không được mở.
ADMIN_URL = env("ADMIN_URL", "")

# Cảnh báo thay vì dừng, để `check --deploy` và `collectstatic` vẫn chạy được
# trong bước build, nơi chưa có đủ bí mật.
REQUIRED_ENV = (
    "ALLOWED_HOSTS",
    "ADMIN_URL",
    "TRUSTED_PROXY_COUNT",
    "DB_NAME",
    "DB_USER",
    "DB_PASSWORD",
    "DB_HOST",
    "DB_PORT",
    "REDIS_URL",
    "STRIPE_PUBLIC_KEY",
    "STRIPE_SECRET_KEY",
    "STRIPE_WEBHOOK_SECRET",
    "PAYPAL_CLIENT_ID",
    "PAYPAL_SECRET_ID",
    "PAYPAL_MODE",
    "PAYPAL_WEBHOOK_ID",
    "EMAIL_BACKEND",
    "DEFAULT_FROM_EMAIL",
    "DJANGO_RECAPTCHA_PUBLIC_KEY",
    "DJANGO_RECAPTCHA_PRIVATE_KEY",
)
missing_env = [name for name in REQUIRED_ENV if not env(name, "")]
if missing_env:
    warnings.warn(f"Thiếu biến môi trường cho production: {', '.join(missing_env)}", stacklevel=1)
