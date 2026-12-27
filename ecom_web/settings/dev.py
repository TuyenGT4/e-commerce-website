"""Cấu hình chạy local. Mặc định của manage.py."""

from .base import *  # noqa: F403
from .base import ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, INSTALLED_APPS, env

DEBUG = env.bool("DEBUG", True)

ALLOWED_HOSTS = ALLOWED_HOSTS or ["localhost", "127.0.0.1", "[::1]"]
CSRF_TRUSTED_ORIGINS = CSRF_TRUSTED_ORIGINS or ["http://localhost", "http://127.0.0.1"]

# Chỉ có trong nhóm dependency `dev`, nên không được nạp ở base.py hay prod.py.
INSTALLED_APPS = [*INSTALLED_APPS, "django_extensions"]

GRAPH_MODELS = {
    "all_applications": True,
    "graph_models": True,
}

# In email ra terminal, trừ khi .env chỉ định backend khác.
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")

# Local luôn mở trang quản trị, kể cả khi .env có dòng ADMIN_URL để trống.
ADMIN_URL = env("ADMIN_URL", "") or "admin/"
