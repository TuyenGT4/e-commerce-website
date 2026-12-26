import nh3

# Các thẻ mà trình soạn thảo CKEditor trong trang quản trị tạo ra, không gồm iframe/form/script.
ALLOWED_TAGS = {
    "p", "br", "hr", "span", "strong", "b", "em", "i", "u", "s", "mark", "sub", "sup", "code", "pre",
    "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "a", "img", "figure", "figcaption",
    "table", "thead", "tbody", "tfoot", "tr", "th", "td",
}
ALLOWED_ATTRIBUTES = {
    "a": {"href", "title"},
    "img": {"src", "alt", "width", "height"},
    "ol": {"start"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
    "*": {"style"},
}
# Không có position, z-index, background-image: chúng cho phép phủ giao diện giả lên trang.
ALLOWED_STYLES = {"color", "background-color", "font-family", "font-size", "text-align"}
ALLOWED_URL_SCHEMES = {"http", "https", "mailto"}


def sanitize_html(value):
    """Giữ lại các thẻ định dạng an toàn. Bỏ script, thuộc tính on*, javascript:, iframe..."""
    if not value:
        return ""
    return nh3.clean(
        str(value),
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        filter_style_properties=ALLOWED_STYLES,
        url_schemes=ALLOWED_URL_SCHEMES,
    )
