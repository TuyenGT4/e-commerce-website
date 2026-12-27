from django.templatetags.static import static

PLACEHOLDER = "assets/img/placeholder.webp"


def image_url(image):
    """
    URL của ảnh, hoặc ảnh thay thế khi chưa có ảnh. `image.url` báo lỗi khi cột rỗng.

    Tên mặc định của model (ví dụ "product.jpg") cũng tính là chưa có ảnh, vì không có file nào như vậy.
    """
    if not image or image.name == image.field.default:
        return static(PLACEHOLDER)
    return image.url
