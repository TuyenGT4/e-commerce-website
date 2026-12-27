"""
App Celery. Chạy worker và lịch định kỳ:

    celery -A ecom_web worker
    celery -A ecom_web beat
"""

import logging.config
import os

from celery import Celery
from celery.signals import setup_logging

# Giống wsgi.py. Chạy local thì đặt DJANGO_SETTINGS_MODULE=ecom_web.settings.dev.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ecom_web.settings.prod")

app = Celery("ecom_web")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@setup_logging.connect
def use_django_logging(**kwargs):
    """Mặc định Celery thay handler của root logger, làm mất bộ lọc dữ liệu nhạy cảm."""
    from django.conf import settings

    logging.config.dictConfig(settings.LOGGING)
