import logging

from anymail.exceptions import AnymailError
from celery import shared_task
from celery.result import EagerResult
from django.db import OperationalError
from kombu.exceptions import OperationalError as BrokerError

from userauths.email_codes import deliver_code

logger = logging.getLogger(__name__)


# SMTPException là một loại OSError. Mỗi lần thử lại sinh mã mới, nên chỉ mã gửi được mới dùng được.
@shared_task(autoretry_for=(AnymailError, OSError, OperationalError), retry_backoff=True, max_retries=2)
def send_email_code(code_pk, requested_at):
    deliver_code(code_pk, requested_at)


def queue_email_code(code):
    """Trả về False nếu biết chắc email không gửi được."""
    try:
        result = send_email_code.delay(code.pk, code.requested_at.isoformat())
    except BrokerError:
        logger.exception("Could not queue email code %s", code.pk)
        return False
    # Không có broker thì task đã chạy xong ngay trong request, và Celery giữ lỗi trong kết quả.
    if isinstance(result, EagerResult) and result.failed():
        logger.error("Could not send email code %s: %r", code.pk, result.result)
        return False
    return True
