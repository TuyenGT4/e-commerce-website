from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied


def is_vendor(user):
    """True khi user có Profile loại Vendor và có bản ghi Vendor. Thiếu một trong hai thì False."""
    try:
        return user.profile.user_type == "Vendor" and user.vendor is not None
    except ObjectDoesNotExist:
        return False


def vendor_required(view):
    """Chưa đăng nhập: chuyển tới trang đăng nhập. Không phải vendor: 403."""

    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not is_vendor(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper
