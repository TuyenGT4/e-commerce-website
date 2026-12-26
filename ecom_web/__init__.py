# Nạp app Celery cùng Django để @shared_task gắn vào đúng app.
from ecom_web.celery import app as celery_app

__all__ = ("celery_app",)
