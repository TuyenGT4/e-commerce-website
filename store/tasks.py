import logging

from anymail.exceptions import AnymailError
from celery import shared_task
from django.db import OperationalError
from kombu.exceptions import OperationalError as BrokerError

from store.services import notifications, payments

logger = logging.getLogger(__name__)

# SMTPException là một loại OSError. Lỗi khác (ví dụ template sai) thử lại cũng vô ích.
RETRY = {
    "autoretry_for": (AnymailError, OSError, OperationalError, BrokerError),
    "retry_backoff": True,
    "max_retries": 3,
}


@shared_task(**RETRY)
def send_order_confirmation_emails(order_pk):
    """
    Một email cho khách và một email gộp cho mỗi vendor.

    Mỗi người nhận là một task riêng: gửi lỗi một người thì chỉ thử lại người đó, không gửi trùng cho người khác.
    """
    vendor_ids = notifications.order_vendor_ids(order_pk)
    send_customer_order_email.delay(order_pk)
    for vendor_id in vendor_ids:
        send_vendor_order_email.delay(order_pk, vendor_id)


@shared_task(**RETRY)
def send_customer_order_email(order_pk):
    notifications.send_customer_order_email(order_pk)


@shared_task(**RETRY)
def send_vendor_order_email(order_pk, vendor_id):
    notifications.send_vendor_order_email(order_pk, vendor_id)


def queue_order_emails(order_pk):
    """Đơn đã trả tiền xong, nên hàng đợi hỏng chỉ được ghi log, không làm hỏng trang hay webhook thanh toán."""
    try:
        send_order_confirmation_emails.delay(order_pk)
    except BrokerError:
        logger.exception("Could not queue the emails of order id %s", order_pk)


@shared_task
def expire_unpaid_orders_task():
    """Chạy mỗi 5 phút theo CELERY_BEAT_SCHEDULE. Lỗi thì lượt sau tự làm lại."""
    return payments.expire_unpaid_orders()
