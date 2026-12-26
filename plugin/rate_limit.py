"""Giới hạn tần suất dựa trên cache. Đăng nhập còn được django-axes bảo vệ riêng."""

import ipaddress
import logging
from functools import wraps
from hashlib import sha256

from django.conf import settings
from django.core.cache import cache
from django.shortcuts import render
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


def client_ip(request):
    """
    IP của client. Chỉ đọc X-Forwarded-For khi TRUSTED_PROXY_COUNT > 0, và chỉ lấy phần do proxy
    tin cậy ghi, vì phần bên trái do client tự gửi nên giả được.
    """
    remote_addr = request.META.get("REMOTE_ADDR", "")
    proxy_count = settings.TRUSTED_PROXY_COUNT
    if proxy_count < 1:
        return remote_addr

    forwarded = [part.strip() for part in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")]
    if len(forwarded) < proxy_count:
        return remote_addr
    try:
        return str(ipaddress.ip_address(forwarded[-proxy_count]))
    except ValueError:
        return remote_addr


def user_or_ip(request):
    return f"user:{request.user.pk}" if request.user.is_authenticated else client_ip(request)


def posted_email(request):
    return request.POST.get("email", "").strip().lower()


def axes_username(request, credentials=None):
    """Trang đăng nhập và admin gửi tên trường khác nhau, nên gộp về cùng một email đã chuẩn hóa."""
    source = credentials or request.POST
    return (source.get("username") or source.get("email") or "").strip().lower()


def is_rate_limited(scope, identity):
    """Ghi nhận một lượt gọi và cho biết lượt đó có vượt ngưỡng RATE_LIMITS[scope] không."""
    limit, window = settings.RATE_LIMITS[scope]
    digest = sha256(str(identity).encode()).hexdigest()
    key = f"rate-limit:{scope}:{digest}"
    try:
        return _count_call(key, window) > limit
    except RedisError:
        # Redis hỏng thì cho qua: đăng nhập, liên hệ... vẫn dùng được, và django-axes vẫn chặn dò mật khẩu.
        logger.exception("Rate limit is not enforced for %s", scope)
        return False


def _count_call(key, window):
    cache.add(key, 0, window)
    try:
        return cache.incr(key)
    except ValueError:  # khóa vừa hết hạn giữa hai lệnh
        cache.set(key, 1, window)
        return 1


def rate_limit(scope, identify=client_ip):
    """Decorator: trả 429 khi số request POST của cùng một `identify(request)` vượt ngưỡng."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if (
                request.method == "POST"
                and settings.RATE_LIMIT_ENABLED
                and is_rate_limited(scope, identify(request))
            ):
                logger.warning("Rate limit exceeded: %s", scope)
                response = render(request, "429.html", status=429)
                response["Retry-After"] = settings.RATE_LIMITS[scope][1]
                return response
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
