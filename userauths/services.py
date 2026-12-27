"""Đăng ký và đặt lại mật khẩu có xác nhận bằng mã gửi qua email."""

from datetime import timedelta

from axes.utils import reset as reset_login_lockout
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.utils import timezone

from plugin.rate_limit import is_rate_limited
from userauths.email_codes import EmailCodeError, check_code
from userauths.models import EmailCode, Profile, User
from userauths.tasks import queue_email_code
from vendor.models import Vendor

KEEP_CODES_FOR = timedelta(days=1)


# --- Cấp và gửi mã ---


def request_sign_up_code(*, email, password, full_name, mobile, user_type):
    """Lưu thông tin đăng ký và gửi mã. Tài khoản chỉ được tạo khi mã đúng."""
    _check_send_limit(email)
    code = _create(
        purpose=EmailCode.Purpose.SIGN_UP,
        email=email,
        payload={
            "password": make_password(password), "full_name": full_name, "mobile": mobile, "user_type": user_type,
        },
    )
    try:
        _send(code)
    except EmailCodeError:
        code.delete()
        raise
    return code


def request_password_reset_code(email):
    """
    Luôn trả về một EmailCode, kể cả khi email không thuộc tài khoản nào, để trang web không làm lộ
    email nào đã đăng ký.
    """
    email = User.objects.normalize_email(email)
    _check_send_limit(email)
    code = _create(purpose=EmailCode.Purpose.PASSWORD_RESET, email=email, user=_find_resettable_user(email))
    _send(code)
    return code


def resend_code(code):
    """Gửi mã mới, mã cũ hết tác dụng ngay."""
    now = timezone.now()
    wait_until = code.requested_at + timedelta(seconds=settings.EMAIL_CODE_RESEND_SECONDS)
    if wait_until > now:
        seconds = int((wait_until - now).total_seconds()) + 1
        raise EmailCodeError(f"Please wait {seconds} seconds before requesting another code.")
    _check_send_limit(code.email)
    # Điều kiện requested_at: bấm gửi lại hai lần cùng lúc chỉ gửi một email.
    is_first = EmailCode.objects.filter(pk=code.pk, requested_at=code.requested_at, verified_at=None).update(
        requested_at=now, attempts=0, code_hash="", expires_at=None
    )
    if is_first:
        code.requested_at = now
        _send(code)


def _create(**fields):
    EmailCode.objects.filter(created_at__lt=timezone.now() - KEEP_CODES_FOR).delete()
    return EmailCode.objects.create(**fields)


def _send(code):
    is_password_reset = code.purpose == EmailCode.Purpose.PASSWORD_RESET
    if is_password_reset and code.user_id is None:
        return
    # Quên mật khẩu: lỗi gửi chỉ được ghi log, vì báo ra sẽ cho biết email này có tài khoản.
    if not queue_email_code(code) and not is_password_reset:
        raise EmailCodeError("We could not send the email right now. Please try again in a few minutes.")


def _check_send_limit(email):
    if settings.RATE_LIMIT_ENABLED and is_rate_limited("email_code", email):
        raise EmailCodeError("Too many codes were requested for this email. Please try again later.")


def _find_resettable_user(email):
    try:
        user = User.objects.get_by_natural_key(email)
    except User.DoesNotExist:
        return None
    return user if user.is_active and user.has_usable_password() else None


# --- Dùng mã ---


def complete_sign_up(code, digits):
    """Mã đúng thì tạo User, Profile và Vendor từ thông tin đã lưu."""
    check_code(code, digits)
    data = code.payload
    with transaction.atomic():
        deleted, _ = EmailCode.objects.filter(pk=code.pk).delete()
        if not deleted:  # Bấm nút hai lần: request kia đã tạo tài khoản.
            raise EmailCodeError("This code has already been used. Please sign in.")
        user = _create_user(code.email, data["password"])
        # Profile được signal post_save tạo sẵn.
        Profile.objects.filter(user=user).update(
            full_name=data["full_name"], mobile=data["mobile"], user_type=data["user_type"]
        )
        if data["user_type"] == "Vendor":
            Vendor.objects.create(user=user, store_name=data["full_name"])
    return user


def _create_user(email, password_hash):
    """Email có thể đã được người khác đăng ký xong trong lúc chờ nhập mã."""
    email_taken = EmailCodeError("This email address is already in use. Please sign in instead.")
    if User.objects.filter(email__iexact=email).exists():
        raise email_taken
    try:
        return User.objects.create(email=email, password=password_hash)
    except IntegrityError as error:
        raise email_taken from error


def verify_password_reset(code, digits):
    check_code(code, digits)
    # code_hash="": mã chỉ dùng được một lần.
    EmailCode.objects.filter(pk=code.pk).update(verified_at=timezone.now(), code_hash="")


def can_set_password(code):
    """Sau khi nhập đúng mã, người dùng có thêm một khoảng thời gian như vậy để đặt mật khẩu mới."""
    return bool(
        code.verified_at
        and code.user
        and code.user.is_active
        and code.verified_at + timedelta(minutes=settings.EMAIL_CODE_TTL_MINUTES) > timezone.now()
    )


def finish_password_reset(code, form):
    """`form` là SetPasswordForm đã hợp lệ. Đổi mật khẩu cũng đăng xuất mọi phiên cũ của tài khoản."""
    with transaction.atomic():
        form.save()
        EmailCode.objects.filter(user=code.user, purpose=EmailCode.Purpose.PASSWORD_RESET).delete()
    # Người vừa quên mật khẩu thường đang bị khóa vì nhập sai nhiều lần.
    reset_login_lockout(username=User.objects.normalize_email(code.user.email))
