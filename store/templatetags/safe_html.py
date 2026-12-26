from django import template
from django.utils.safestring import mark_safe

from plugin.html_sanitizer import sanitize_html

register = template.Library()


@register.filter(name="sanitize_html")
def sanitize_html_filter(value):
    """Dùng thay cho |safe. Lọc cả lúc hiển thị vì dữ liệu cũ được lưu trước khi có bộ lọc."""
    return mark_safe(sanitize_html(value))  # noqa: S308 - đã qua nh3
