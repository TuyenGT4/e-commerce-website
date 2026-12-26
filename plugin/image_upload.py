"""Kiểm tra và làm sạch ảnh do người dùng tải lên."""

from io import BytesIO
from uuid import uuid4

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import models
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
# File nén nhỏ vẫn có thể bung ra hàng GB trong bộ nhớ, nên phải giới hạn cả số điểm ảnh.
MAX_PIXELS = 40_000_000

# Định dạng Pillow -> (đuôi file, content type, tùy chọn khi lưu)
IMAGE_FORMATS = {
    "JPEG": (".jpg", "image/jpeg", {"quality": 90}),
    "PNG": (".png", "image/png", {}),
    "WEBP": (".webp", "image/webp", {"quality": 90}),
}

INVALID_IMAGE = "Upload a valid JPEG, PNG or WEBP image."


def process_uploaded_image(upload):
    """
    Trả về file ảnh mới chỉ chứa điểm ảnh, với tên ngẫu nhiên.

    Định dạng được xác định từ nội dung, không dựa vào tên file hay Content-Type. Ảnh được
    mã hóa lại nên EXIF và dữ liệu nhúng thêm bị loại bỏ.
    """
    if upload.size > MAX_UPLOAD_BYTES:
        raise ValidationError("The image must not be larger than 5 MB.", code="too_large")

    content = upload.read()
    try:
        with Image.open(BytesIO(content), formats=list(IMAGE_FORMATS)) as image:
            image_format = image.format
            if image.width * image.height > MAX_PIXELS:
                raise ValidationError("The image dimensions are too large.", code="too_many_pixels")
            image.verify()

        # verify() làm hỏng đối tượng ảnh, nên phải mở lại để đọc điểm ảnh.
        with Image.open(BytesIO(content), formats=[image_format]) as image:
            clean = _pixels_only(image, image_format)
    except ValidationError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as error:
        raise ValidationError(INVALID_IMAGE, code="invalid_image") from error

    extension, content_type, options = IMAGE_FORMATS[image_format]
    output = BytesIO()
    clean.save(output, format=image_format, **options)
    return SimpleUploadedFile(f"{uuid4().hex}{extension}", output.getvalue(), content_type)


def _pixels_only(image, image_format):
    # Xoay theo EXIF trước, vì sau đó thông tin hướng ảnh sẽ bị xóa.
    upright = ImageOps.exif_transpose(image)
    keep_alpha = image_format != "JPEG" and upright.has_transparency_data
    clean = upright.convert("RGBA" if keep_alpha else "RGB")
    # Pillow có thể tự ghi lại comment, ICC, EXIF từ `info` khi lưu.
    clean.info = {}
    return clean


class SafeImageField(forms.ImageField):
    """ImageField của form, thay file gốc bằng ảnh đã làm sạch."""

    def to_python(self, data):
        # Bỏ qua ImageField.to_python: nó chấp nhận mọi định dạng Pillow đọc được.
        upload = super(forms.ImageField, self).to_python(data)
        return None if upload is None else process_uploaded_image(upload)


class SafeImageAdminMixin:
    """Áp dụng cùng quy tắc cho ảnh tải lên qua trang quản trị."""

    formfield_overrides = {models.ImageField: {"form_class": SafeImageField}}
