"""Khởi tạo Sentry. Chỉ prod.py gọi, và chỉ khi có SENTRY_DSN."""

from ecom_web.logging_filters import redact


def _scrub(value):
    """Trả về bản sao đã che của mọi chuỗi lồng trong dict/list."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(item) for item in value]
    return value


def scrub_event(event, hint):
    # Sentry lấy log record trước khi handler chạy bộ lọc, nên phải che lại ở đây.
    return _scrub(event)


def init_sentry(dsn, *, environment, traces_sample_rate):
    # Import tại chỗ: sentry-sdk thuộc nhóm prod, máy dev không cần cài.
    import sentry_sdk

    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        traces_sample_rate=traces_sample_rate,
        send_default_pii=False,
        # Biến cục bộ và body request có thể chứa email, địa chỉ, mật khẩu.
        include_local_variables=False,
        max_request_body_size="never",
        before_send=scrub_event,
        before_send_transaction=scrub_event,
        before_breadcrumb=scrub_event,
    )
