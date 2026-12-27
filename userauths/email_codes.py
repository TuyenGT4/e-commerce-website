"""Sinh, gửi và kiểm tra mã 6 số."""

import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db.models import F
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from userauths.models import EmailCode

EMAIL_SUBJECTS = {
    EmailCode.Purpose.SIGN_UP: "Your FastCart sign-up code",
    EmailCode.Purpose.PASSWORD_RESET: "Your FastCart password reset code",
}


class EmailCodeError(Exception):
    """Nội dung lỗi được hiển thị cho người dùng."""


def deliver_code(code_pk, requested_at):
    """
    Sinh mã, lưu hash rồi gửi email. Mã sinh ở đây, trong task, nên không bao giờ nằm trong hàng đợi Redis.

    requested_at khác với trong database nghĩa là người dùng đã bấm gửi lại: bỏ qua, để không đè mã mới hơn.
    """
    code = EmailCode.objects.select_related("user").filter(
        pk=code_pk, requested_at=requested_at, verified_at=None
    ).first()
    if code is None:
        return
    digits = f"{secrets.randbelow(10**6):06d}"
    code.code_hash = _hash(code.pk, digits)
    code.expires_at = timezone.now() + timedelta(minutes=settings.EMAIL_CODE_TTL_MINUTES)
    code.save(update_fields=["code_hash", "expires_at"])

    context = {"code": digits, "minutes": settings.EMAIL_CODE_TTL_MINUTES, "purpose": code.purpose}
    message = EmailMultiAlternatives(
        subject=EMAIL_SUBJECTS[code.purpose],
        body=render_to_string("email/auth/code.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        # Gửi tới địa chỉ đã lưu của tài khoản, không phải địa chỉ vừa được nhập.
        to=[code.user.email if code.user else code.email],
    )
    message.attach_alternative(render_to_string("email/auth/code.html", context), "text/html")
    message.send()


def _hash(code_pk, digits):
    return salted_hmac(f"userauths.EmailCode:{code_pk}", digits, algorithm="sha256").hexdigest()


def check_code(code, digits):
    """Báo lỗi nếu mã sai, hết hạn hoặc đã thử quá nhiều lần."""
    # Tính lượt thử trước khi so sánh, bằng một câu UPDATE, để gửi nhiều request song song không vượt được giới hạn.
    counted = EmailCode.objects.filter(
        pk=code.pk, verified_at=None, attempts__lt=settings.EMAIL_CODE_MAX_ATTEMPTS
    ).update(attempts=F("attempts") + 1)
    if not counted:
        raise EmailCodeError("Too many wrong attempts. Please request a new code.")

    code.refresh_from_db()
    is_live = code.code_hash and code.expires_at and code.expires_at > timezone.now()
    if not is_live or not constant_time_compare(code.code_hash, _hash(code.pk, digits)):
        raise EmailCodeError("This code is incorrect or has expired.")
