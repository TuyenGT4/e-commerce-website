"""Cấu hình theo môi trường. Chọn qua DJANGO_SETTINGS_MODULE:

- ecom_web.settings.dev   chạy local (mặc định của manage.py)
- ecom_web.settings.prod  production (mặc định của wsgi.py và asgi.py)
- ecom_web.settings.test  pytest

Package này cố ý không import gì: trỏ thẳng vào `ecom_web.settings` sẽ báo lỗi
thiếu SECRET_KEY thay vì chạy nhầm môi trường.
"""
