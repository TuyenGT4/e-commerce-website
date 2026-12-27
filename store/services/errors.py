class ServiceError(Exception):
    """Lỗi nghiệp vụ. Nội dung lỗi an toàn để hiển thị cho khách."""

    status = 400


class NotFoundError(ServiceError):
    status = 404


class OutOfStockError(ServiceError):
    status = 409


class CouponError(ServiceError):
    pass


class ReviewError(ServiceError):
    pass


class PaymentError(ServiceError):
    """Giao dịch không khớp với đơn, hoặc đơn không ở trạng thái thanh toán được."""


class GatewayError(PaymentError):
    """Không nhận được câu trả lời dùng được từ Stripe hoặc PayPal. Có thể thử lại."""

    status = 502
