"""
/healthz/ cho Docker, load balancer và uptime monitor.

Đây là middleware đứng đầu danh sách, trả lời trước SecurityMiddleware và CommonMiddleware. Nhờ vậy lời gọi
nội bộ (HTTP thuần, Host là 127.0.0.1 hay tên container) không bị SECURE_SSL_REDIRECT chuyển hướng và không
bị ALLOWED_HOSTS chặn. Response không phụ thuộc Host và không chứa chi tiết lỗi.
"""

import logging

from django.core.cache import cache
from django.db import connection
from django.http import HttpResponseNotAllowed, JsonResponse

HEALTH_PATH = "/healthz/"

logger = logging.getLogger(__name__)


def check_database():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()


def check_cache():
    cache.set("healthz", "ok", 10)
    if cache.get("healthz") != "ok":
        raise RuntimeError("Cache did not return the value that was just written")


def _status(name, check):
    try:
        check()
    except Exception as error:  # mọi lỗi đều nghĩa là dịch vụ không dùng được
        # Chỉ ghi loại lỗi: thông báo lỗi kết nối có thể chứa host, user hoặc mật khẩu.
        logger.error("Health check failed: %s (%s)", name, type(error).__name__)
        return "error"
    return "ok"


def health_response():
    results = {"db": _status("db", check_database), "cache": _status("cache", check_cache)}
    healthy = all(value == "ok" for value in results.values())
    response = JsonResponse({"status": "ok" if healthy else "error", **results}, status=200 if healthy else 503)
    response["Cache-Control"] = "no-store"
    return response


class HealthCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info != HEALTH_PATH:
            return self.get_response(request)
        if request.method not in ("GET", "HEAD"):
            return HttpResponseNotAllowed(["GET", "HEAD"])
        return health_response()
