"""Bộ lọc che dữ liệu nhạy cảm trước khi ghi log, và formatter JSON cho production."""

import copy
import json
import logging
import re

REDACTION_RULES = (
    # Email
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[EMAIL]"),
    # Khóa, webhook secret và checkout session của Stripe
    (re.compile(r"\b(?:sk|pk|rk|cs)_(?:test|live)_\w+|\bwhsec_\w+"), "[STRIPE]"),
    # Token đặt lại mật khẩu nằm trong đường dẫn
    (re.compile(r"(/password-reset/[^/\s]+/)[^/\s?\"']+"), r"\1[TOKEN]"),
    # Authorization header
    (re.compile(r"\b(Bearer|Basic)\s+[\w.~+/=-]{8,}", re.IGNORECASE), r"\1 [TOKEN]"),
    # Số thẻ: 13 đến 19 chữ số, có thể ngăn cách bằng dấu cách hoặc gạch ngang
    (re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)"), "[CARD]"),
)

_formatter = logging.Formatter()


def redact(text):
    for pattern, replacement in REDACTION_RULES:
        text = pattern.sub(replacement, text)
    return text


class RedactSensitiveFilter(logging.Filter):
    """Trả về bản sao đã che của log record (kể cả traceback), không sửa record gốc.

    Đây là lớp bảo vệ dự phòng. Code vẫn không được chủ động log dữ liệu khách hàng.
    """

    def filter(self, record):
        redacted = copy.copy(record)
        try:
            message = record.getMessage()
        except Exception:
            # Lỗi trong filter sẽ lan ra view và gây lỗi 500, nên một lệnh log
            # truyền sai tham số chỉ được làm mất tham số, không làm hỏng request.
            message = f"{record.msg} [LOG ARGS INVALID]"
        redacted.msg = redact(message)
        redacted.args = ()
        if record.exc_info:
            redacted.exc_text = redact(_formatter.formatException(record.exc_info))
        if record.stack_info:
            redacted.stack_info = redact(record.stack_info)
        return redacted


class JsonFormatter(logging.Formatter):
    """Mỗi record thành một dòng JSON. Dùng cùng RedactSensitiveFilter."""

    def format(self, record):
        entry = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "process": record.process,
            "message": record.getMessage(),
        }
        if record.exc_info:
            # exc_text do bộ lọc đặt là bản đã che. Không có bộ lọc thì tự che.
            entry["exception"] = record.exc_text or redact(self.formatException(record.exc_info))
        if record.stack_info:
            entry["stack"] = record.stack_info
        return json.dumps(entry, ensure_ascii=False, default=str)
