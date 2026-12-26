"""
Thanh toán qua Stripe Checkout và PayPal Orders v2.

Mọi con đường (webhook, khách quay lại trang, capture) đều đi qua `mark_order_paid`. Số tiền gửi sang cổng
luôn lấy từ database.
"""

import json
import logging
import re
import time
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

import requests
import stripe
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from customer.models import Notifications as CustomerNotification
from store.models import Coupon, Order, OrderItem
from store.services.errors import GatewayError, PaymentError
from store.services.orders import fail_order, reserve_order_inventory
from vendor.models import Notifications as VendorNotification

logger = logging.getLogger(__name__)

CURRENCY = "USD"
REQUEST_TIMEOUT = 10
# Stripe từ chối giao dịch USD dưới mức này.
MIN_PAYMENT = Decimal("0.50")
# Thời gian giữ đơn khi đang capture, đủ cho hai lần gọi PayPal có timeout.
CAPTURE_HOLD = timedelta(minutes=2)
# PayPal giữ giao dịch PENDING (ví dụ chờ xét duyệt) tối đa khoảng 30 ngày.
PENDING_HOLD = timedelta(days=30)
PAYPAL_ORDER_ID = re.compile(r"[A-Z0-9-]{1,64}")
PAYPAL_SIGNATURE_HEADERS = {
    "auth_algo": "PAYPAL-AUTH-ALGO",
    "cert_url": "PAYPAL-CERT-URL",
    "transmission_id": "PAYPAL-TRANSMISSION-ID",
    "transmission_sig": "PAYPAL-TRANSMISSION-SIG",
    "transmission_time": "PAYPAL-TRANSMISSION-TIME",
}

stripe.default_http_client = stripe.RequestsClient(timeout=REQUEST_TIMEOUT)
# SDK mới tự thử lại 2 lần, một lời gọi có thể kéo hơn 30 giây và bị gunicorn giết giữa chừng.
stripe.max_network_retries = 0


def to_cents(amount):
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def check_payable(order):
    if order.payment_status != "Processing":
        raise PaymentError("This order can no longer be paid")
    if order.total < MIN_PAYMENT:
        raise PaymentError(f"Online payment requires an order total of at least ${MIN_PAYMENT}")


# --- Ghi nhận kết quả ------------------------------------------------------


def check_can_start_payment(order):
    check_payable(order)
    if order.has_payment_in_progress():
        raise PaymentError("A payment for this order is being processed")


def _hold_order(order, duration):
    """Khi tiền đang trên đường về, đơn không được đổi tổng tiền, bị hủy hay mở thêm thanh toán."""
    until = timezone.now() + duration if duration else None
    Order.objects.filter(pk=order.pk).update(payment_hold_until=until)
    order.payment_hold_until = until


def mark_order_paid(order_id, *, method, payment_id, currency, amount_matches):
    """
    Chuyển đơn sang Paid nếu giao dịch khớp với đơn. Gọi lại với cùng giao dịch thì không làm gì.

    `amount_matches(order)` được gọi khi đơn đã bị khóa, nên so với tổng tiền mới nhất.
    """
    if not payment_id:
        raise PaymentError("Payment has no transaction id")
    try:
        with transaction.atomic():
            order = Order.objects.select_for_update().filter(order_id=order_id).first()
            if order is None:
                raise PaymentError("Payment does not match any order")
            if order.payment_status == "Paid":
                if order.payment_id != payment_id:
                    # Tiền đã về hai lần. Không tự hoàn tiền, cần người xử lý.
                    logger.error("Order %s was paid twice, second %s payment needs a refund", order_id, method)
                return order
            if Order.objects.filter(payment_id=payment_id).exclude(pk=order.pk).exists():
                raise PaymentError("Payment was already used for another order")
            if (currency or "").upper() != CURRENCY or not amount_matches(order):
                logger.error("%s payment for order %s has a wrong amount or currency", method, order_id)
                raise PaymentError("Payment amount does not match the order")

            _record_payment(order, method, payment_id)
            return order
    except IntegrityError as error:
        # Hai đơn cùng nhận một giao dịch đồng thời: UNIQUE của payment_id chặn đơn thứ hai.
        raise PaymentError("Payment was already used for another order") from error


def _record_payment(order, method, payment_id):
    was_failed = order.payment_status == "Failed"
    if not reserve_order_inventory(order):
        logger.error("Order %s is paid but its stock was already sold, needs manual handling", order.order_id)
    if was_failed:
        # Khách trả tiền sau khi đơn đã bị đánh dấu thất bại. Khóa sản phẩm trước coupon, giống fail_order.
        Coupon.objects.filter(order=order).update(used_count=F("used_count") + 1)
        order.order_status = "Pending"

    order.payment_status = "Paid"
    order.payment_method = method
    order.payment_id = payment_id
    order.save(update_fields=[
        "payment_status", "payment_method", "payment_id", "order_status", "inventory_reserved",
    ])

    CustomerNotification.objects.create(type="New Order", user=order.customer)
    VendorNotification.objects.bulk_create(
        VendorNotification(type="New Order", user_id=item.vendor_id, order=item)
        for item in OrderItem.objects.filter(order=order, vendor__isnull=False)
    )
    logger.info("Order %s paid with %s", order.order_id, method)
    # store.tasks gọi lại module này, nên phải import ở đây.
    from store.tasks import queue_order_emails

    transaction.on_commit(lambda: queue_order_emails(order.pk))


# --- Stripe ----------------------------------------------------------------


def as_dict(value):
    """StripeObject không phải dict (không có .get), nên đổi sang dict ngay khi nhận từ SDK."""
    return value.to_dict() if isinstance(value, stripe.StripeObject) else value


def _stripe_call(function, *args, **kwargs):
    stripe.api_key = settings.STRIPE_SECRET_KEY
    try:
        return as_dict(function(*args, **kwargs))
    except stripe.StripeError as error:
        logger.warning("Stripe request failed: %s", type(error).__name__)
        raise GatewayError("Stripe is not available right now, please try again") from error


def create_stripe_session(order, *, success_url, cancel_url):
    check_can_start_payment(order)
    close_stripe_session(order)

    titles = ", ".join(f"{item.product_title} x {item.qty}" for item in order.order_items().order_by("id"))
    metadata = {"order_id": order.order_id, "customer_id": str(order.customer_id)}
    session = _stripe_call(
        stripe.checkout.Session.create,
        mode="payment",
        allowed_payment_method_types=["card"],
        customer_email=order.email or None,
        client_reference_id=order.order_id,
        metadata=metadata,
        # payment_intent.payment_failed không chứa metadata của session, phải gắn riêng để log được mã đơn.
        payment_intent_data={"metadata": metadata},
        line_items=[{
            "price_data": {
                "currency": CURRENCY.lower(),
                "product_data": {"name": f"Order #{order.order_id}", "description": titles[:500]},
                "unit_amount": to_cents(order.total),
            },
            "quantity": 1,
        }],
        expires_at=int(time.time()) + settings.ORDER_PAYMENT_TIMEOUT_MINUTES * 60 + 60,
        success_url=success_url,
        cancel_url=cancel_url,
    )
    # Chỉ một cổng được mở mỗi lúc, nên đơn PayPal đang chờ bị bỏ. Hai lần bấm song song thì chỉ
    # phiên đầu tiên được lưu, phiên còn lại bị hủy ngay.
    saved = Order.objects.filter(
        pk=order.pk, payment_status="Processing", total=order.total, stripe_session_id__isnull=True
    ).update(stripe_session_id=session["id"], paypal_order_id=None)
    if not saved:
        _expire_stripe_session(session["id"])
        raise PaymentError("This order has changed, please reload the page")
    return session


def close_stripe_session(order):
    """
    Hủy phiên Stripe đang mở để không ai trả tiền theo số tiền cũ được nữa.

    Báo PaymentError nếu khách đã trả tiền trong phiên đó.
    """
    session_id = order.stripe_session_id
    if not session_id:
        return
    # Bỏ liên kết trước khi hủy: webhook hết hạn của phiên này không được làm đơn thành Failed.
    Order.objects.filter(pk=order.pk, stripe_session_id=session_id).update(stripe_session_id=None)
    order.stripe_session_id = None
    try:
        _expire_stripe_session(session_id)
    except PaymentError:
        Order.objects.filter(pk=order.pk, stripe_session_id__isnull=True).update(stripe_session_id=session_id)
        order.stripe_session_id = session_id
        raise


def _expire_stripe_session(session_id):
    try:
        _stripe_call(stripe.checkout.Session.expire, session_id)
    except GatewayError:
        # Stripe từ chối hủy phiên đã hoàn tất hoặc đã hết hạn, nên phải hỏi lại trạng thái.
        status = _stripe_call(stripe.checkout.Session.retrieve, session_id).get("status")
        if status == "complete":
            raise PaymentError("A payment for this order is being processed") from None
        if status != "expired":
            raise


def is_stripe_session_open(order):
    """Khách có thể vẫn đang nhập thẻ: phiên còn mở và chưa tới hạn của chính nó."""
    if not order.stripe_session_id:
        return False
    session = _stripe_call(stripe.checkout.Session.retrieve, order.stripe_session_id)
    return session.get("status") == "open" and (session.get("expires_at") or 0) > time.time()


def confirm_stripe_session(session, *, expected_order_id=None):
    """Ghi nhận Checkout Session đã trả tiền. Trả về đơn, hoặc None nếu phiên chưa trả tiền."""
    order_id = (session.get("metadata") or {}).get("order_id")
    if not order_id or (expected_order_id is not None and order_id != expected_order_id):
        raise PaymentError("Payment does not belong to this order")
    if session.get("payment_status") != "paid":
        return None
    amount = session.get("amount_total")
    return mark_order_paid(
        order_id, method="Stripe", payment_id=session.get("id"), currency=session.get("currency"),
        amount_matches=lambda order: amount == to_cents(order.total),
    )


def verify_stripe_session(order, session_id):
    """Dự phòng khi khách quay lại trước lúc webhook tới."""
    session = _stripe_call(stripe.checkout.Session.retrieve, session_id)
    return confirm_stripe_session(session, expected_order_id=order.order_id)


def handle_stripe_event(event):
    data = event["data"]["object"]
    if event["type"] == "checkout.session.completed":
        confirm_stripe_session(data)
        return

    if event["type"] not in ("checkout.session.expired", "payment_intent.payment_failed"):
        return
    order_id = (data.get("metadata") or {}).get("order_id")
    order = Order.objects.filter(order_id=order_id).first() if order_id else None
    if order is None:
        logger.warning("Stripe event %s does not match any order", event["type"])
        return
    if event["type"] == "payment_intent.payment_failed":
        # Stripe cho khách thử thẻ khác trên cùng phiên, nên đơn và kho giữ nguyên cho đến khi phiên
        # hết hạn. Không ghi dữ liệu thẻ hay thông tin khách vào log.
        logger.warning("Stripe declined a payment attempt for order %s", order.order_id)
        return
    fail_order(order.pk, stripe_session_id=data.get("id"))


# --- PayPal ----------------------------------------------------------------


def _paypal_request(method, path, **kwargs):
    try:
        response = requests.request(
            method, f"{settings.PAYPAL_API_BASE_URL}{path}", timeout=REQUEST_TIMEOUT, **kwargs
        )
        body = response.json()
    except (requests.RequestException, ValueError) as error:
        logger.warning("PayPal request failed: %s", type(error).__name__)
        raise GatewayError("PayPal is not available right now, please try again") from error
    return response.status_code, body if isinstance(body, dict) else {}


def _paypal_api(method, path, *, headers=None, **kwargs):
    status, body = _paypal_request(
        "POST", "/v1/oauth2/token",
        data={"grant_type": "client_credentials"},
        auth=(settings.PAYPAL_CLIENT_ID, settings.PAYPAL_SECRET_ID),
    )
    token = body.get("access_token")
    if status != 200 or not token:
        logger.error("PayPal rejected the API credentials, status %s", status)
        raise GatewayError("PayPal is not available right now, please try again")
    return _paypal_request(method, path, headers={"Authorization": f"Bearer {token}", **(headers or {})}, **kwargs)


def is_valid_paypal_id(value):
    # fullmatch thay cho ^...$, vì $ vẫn chấp nhận một ký tự xuống dòng ở cuối.
    return bool(PAYPAL_ORDER_ID.fullmatch(value or ""))


def create_paypal_order(order):
    """Tạo đơn bên PayPal với số tiền lấy từ database. Trả về mã đơn PayPal."""
    check_can_start_payment(order)
    close_stripe_session(order)
    status, body = _paypal_api(
        "POST", "/v2/checkout/orders",
        json={
            "intent": "CAPTURE",
            "purchase_units": [{
                "reference_id": order.order_id,
                "custom_id": order.order_id,
                "description": f"Order #{order.order_id}",
                "amount": {"currency_code": CURRENCY, "value": f"{order.total:.2f}"},
            }],
            "application_context": {"shipping_preference": "NO_SHIPPING", "user_action": "PAY_NOW"},
        },
    )
    paypal_order_id = body.get("id")
    if status not in (200, 201) or not is_valid_paypal_id(paypal_order_id):
        logger.error("PayPal refused to create a payment for order %s, status %s", order.order_id, status)
        raise GatewayError("PayPal could not start this payment, please try again")

    saved = Order.objects.filter(
        pk=order.pk, payment_status="Processing", total=order.total, stripe_session_id__isnull=True
    ).update(paypal_order_id=paypal_order_id)
    if not saved:
        raise PaymentError("This order has changed, please reload the page")
    return paypal_order_id


def capture_paypal_order(order, paypal_order_id):
    """Thu tiền rồi đối chiếu kết quả với đơn. Trả về đơn sau khi cập nhật."""
    if not is_valid_paypal_id(paypal_order_id):
        raise PaymentError("Invalid PayPal order id")
    if order.payment_status == "Paid":
        return order
    check_payable(order)
    # Chỉ nhận đúng giao dịch do server tạo gần nhất cho đơn này, nên không thu tiền theo số tiền khác.
    if paypal_order_id != order.paypal_order_id:
        raise PaymentError("Payment does not belong to this order")

    # Kiểm tra lại dưới khóa rồi giữ đơn, để coupon hay "sửa đơn" không chen vào giữa lúc thu tiền.
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if locked.paypal_order_id != paypal_order_id or locked.total != order.total:
            raise PaymentError("This order has changed, please reload the page")
        _hold_order(order, CAPTURE_HOLD)

    status, body = _paypal_api(
        "POST", f"/v2/checkout/orders/{paypal_order_id}/capture",
        # Webhook và trình duyệt có thể cùng capture: PayPal trả cùng một kết quả cho cùng một mã.
        headers={"PayPal-Request-Id": f"capture-{paypal_order_id}", "Prefer": "return=representation"},
        json={},
    )
    issues = {detail.get("issue") for detail in body.get("details") or []}
    if status == 422 and "ORDER_ALREADY_CAPTURED" in issues:
        status, body = _paypal_api("GET", f"/v2/checkout/orders/{paypal_order_id}")
    if status == 422:
        _hold_order(order, None)
        raise PaymentError("PayPal declined this payment, please try another payment method")
    if status not in (200, 201):
        logger.error("PayPal capture for order %s failed, status %s", order.order_id, status)
        raise GatewayError("PayPal is not available right now, please try again")

    return _confirm_paypal_order(order, body)


def _confirm_paypal_order(order, body):
    try:
        unit = body["purchase_units"][0]
        capture = unit["payments"]["captures"][0]
    except (KeyError, IndexError, TypeError):
        raise PaymentError("PayPal has not completed this payment") from None
    if capture.get("status") == "PENDING":
        _hold_order(order, PENDING_HOLD)
        raise PaymentError("PayPal is still processing this payment, please do not pay again")
    if body.get("status") != "COMPLETED":
        raise PaymentError("PayPal has not completed this payment")
    return confirm_paypal_capture(
        {**capture, "custom_id": capture.get("custom_id") or unit.get("custom_id")}, expected_order_id=order.order_id
    )


def confirm_paypal_capture(capture, *, expected_order_id=None):
    order_id = capture.get("custom_id")
    if not order_id or (expected_order_id is not None and order_id != expected_order_id):
        logger.error("PayPal payment does not belong to order %s", expected_order_id)
        raise PaymentError("Payment does not belong to this order")
    if capture.get("status") != "COMPLETED":
        # PENDING: tiền chưa về, PAYMENT.CAPTURE.COMPLETED sẽ tới sau.
        raise PaymentError("PayPal has not completed this payment")
    amount = capture.get("amount") or {}
    return mark_order_paid(
        order_id, method="PayPal", payment_id=capture.get("id"), currency=amount.get("currency_code"),
        amount_matches=lambda order: amount.get("value") == f"{order.total:.2f}",
    )


def is_valid_paypal_webhook(headers, raw_event):
    """Hỏi PayPal xem chữ ký của webhook có đúng không."""
    signature = {field: headers.get(header) for field, header in PAYPAL_SIGNATURE_HEADERS.items()}
    if not settings.PAYPAL_WEBHOOK_ID or not all(signature.values()):
        return False
    # Ghép nguyên văn body nhận được: parse rồi ghi lại JSON có thể làm PayPal báo sai chữ ký.
    head = json.dumps({**signature, "webhook_id": settings.PAYPAL_WEBHOOK_ID})
    status, body = _paypal_api(
        "POST", "/v1/notifications/verify-webhook-signature",
        headers={"Content-Type": "application/json"},
        data=head[:-1].encode() + b', "webhook_event": ' + raw_event + b"}",
    )
    if status >= 500:
        raise GatewayError("PayPal could not verify the webhook")
    return status == 200 and body.get("verification_status") == "SUCCESS"


def handle_paypal_event(event):
    resource = event.get("resource") or {}
    event_type = event.get("event_type")

    if event_type == "PAYMENT.CAPTURE.COMPLETED":
        confirm_paypal_capture(resource)
    elif event_type == "CHECKOUT.ORDER.APPROVED":
        # Khách đã đồng ý trả tiền nhưng có thể đã đóng tab trước khi trình duyệt gọi capture.
        order = Order.objects.filter(paypal_order_id=resource.get("id")).first() if resource.get("id") else None
        if order:
            capture_paypal_order(order, order.paypal_order_id)
    elif event_type in ("PAYMENT.CAPTURE.DENIED", "PAYMENT.CAPTURE.DECLINED"):
        order = Order.objects.filter(order_id=resource.get("custom_id")).first()
        if order:
            fail_order(order.pk)


# --- Đơn quá hạn -----------------------------------------------------------


def expire_unpaid_orders():
    """Chuyển các đơn quá hạn thanh toán sang Failed và hoàn kho. Trả về số đơn đã xử lý."""
    cutoff = timezone.now() - timedelta(minutes=settings.ORDER_PAYMENT_TIMEOUT_MINUTES)
    overdue = Order.objects.filter(payment_status="Processing", date__lt=cutoff).exclude(
        payment_hold_until__gt=timezone.now()
    )
    expired = 0
    for order in overdue.order_by("id"):
        try:
            if is_stripe_session_open(order):
                continue
            close_stripe_session(order)
        except PaymentError:
            # Khách vừa trả tiền, hoặc Stripe không trả lời. Lần chạy sau sẽ thử lại.
            logger.warning("Order %s was not expired because its payment is still open", order.order_id)
            continue
        expired += fail_order(order.pk)
    return expired
