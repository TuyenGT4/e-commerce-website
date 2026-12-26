"""Cấu hình production. Mặc định của wsgi.py và asgi.py."""

import warnings

from .base import *  # noqa: F403
from .base import DATABASES, env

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

DATABASES = {
    "default": {
        **DATABASES["default"],
        "CONN_MAX_AGE": env.int("DB_CONN_MAX_AGE", 60),
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {"sslmode": env("DB_SSLMODE", "require")},
    }
}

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
