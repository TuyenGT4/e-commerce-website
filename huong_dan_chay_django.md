# Hướng Dẫn Chạy Dự Án Django

Techstack: Bootstrap (FE), Django 4.2 trên Python 3.12 (BE), PostgreSQL (DB). Quản lý gói bằng [`uv`](https://docs.astral.sh/uv/).

## Bước 1: Cài công cụ

1. Cài `uv` theo [hướng dẫn chính thức](https://docs.astral.sh/uv/getting-started/installation/), rồi kiểm tra:

   ```bash
   uv --version
   ```

   Không cần tự cài Python 3.12. `uv` đọc `.python-version` và tự tải bản phù hợp nếu máy chưa có.

2. Cài PostgreSQL và đảm bảo dịch vụ đang chạy.

## Bước 2: Cài các gói phụ thuộc

Tại thư mục gốc của dự án (nơi có `pyproject.toml`):

```bash
uv sync
```

Lệnh này tạo `.venv/` và cài đúng phiên bản trong `uv.lock`, kèm nhóm công cụ `dev`. Không cần kích hoạt môi trường ảo, chỉ cần thêm `uv run` trước mỗi lệnh.

## Bước 3: Tạo database

```bash
sudo -u postgres createuser --pwprompt --createdb fastcart
```

```bash
sudo -u postgres createdb --owner=fastcart fastcart
```

## Bước 4: Cấu hình `.env`

1. Tạo file `.env` từ file mẫu:

   ```bash
   cp .env.example .env
   ```

2. Tạo `SECRET_KEY` và dán kết quả vào dòng `SECRET_KEY=` trong `.env`:

   ```bash
   uv run python -c "import secrets; print(secrets.token_urlsafe(50))"
   ```

3. Điền `DB_PASSWORD` là mật khẩu đã đặt ở bước 3.

4. Điền khóa reCAPTCHA để đăng nhập và đăng ký được. Điền khóa **test** của Stripe và PayPal nếu cần thử thanh toán.

Ý nghĩa của từng biến, và biến nào bắt buộc, được ghi ngay trong `.env.example`.

> Không ghi khóa hay mật khẩu vào mã nguồn, và không commit `.env`.

## Bước 5: Tạo bảng và tài khoản quản trị

```bash
uv run python manage.py migrate
```

```bash
uv run python manage.py createsuperuser
```

## Bước 6: Chạy server

```bash
uv run python manage.py runserver
```

- Trang web: <http://127.0.0.1:8000/>
- Trang quản trị: <http://127.0.0.1:8000/admin/> (đổi được bằng `ADMIN_URL`)

`media/` không nằm trong Git. Ảnh sản phẩm cần được upload lại qua trang quản trị, hoặc chép từ máy khác.

## Kiểm tra code

```bash
uv run pytest
```

```bash
uv run ruff check .
```

Test dùng SQLite trong bộ nhớ, không cần `.env` hay PostgreSQL.

## Các bộ cấu hình

| Module | Dùng khi | Được chọn bởi |
|---|---|---|
| `ecom_web.settings.dev` | Chạy local | `manage.py` (mặc định) |
| `ecom_web.settings.prod` | Production | `wsgi.py`, `asgi.py` (mặc định) |
| `ecom_web.settings.test` | Chạy test | `pytest` |

## Triển khai production

1. Cài gói, không kèm công cụ dev:

   ```bash
   uv sync --frozen --no-dev --group prod
   ```

2. Đặt các biến `[BẮT BUỘC]` và `[BẮT BUỘC PROD]` trong `.env.example` ở nền tảng triển khai, kèm theo:

   ```
   DJANGO_SETTINGS_MODULE=ecom_web.settings.prod
   ```

   Thiếu biến này thì `manage.py` dùng cấu hình `dev` và báo lỗi thiếu `django_extensions`.

3. Chuẩn bị rồi khởi động:

   ```bash
   uv run --no-sync python manage.py migrate
   ```

   ```bash
   uv run --no-sync python manage.py collectstatic --noinput
   ```

   ```bash
   uv run --no-sync gunicorn ecom_web.wsgi
   ```

Lưu ý:

- Django không phục vụ `media/` khi `DEBUG=False`. Cần Nginx hoặc dịch vụ lưu trữ như S3 cho ảnh upload.
- HSTS được bật 1 năm cho cả subdomain. Chỉ triển khai khi mọi subdomain đã chạy HTTPS.
- Proxy phía trước phải tự ghi đè header `X-Forwarded-Proto`.

## Xử lý sự cố

| Lỗi | Cách xử lý |
|---|---|
| `Environment variable "SECRET_KEY" not set` | Chưa có `.env`, xem bước 4 |
| `The SECRET_KEY setting must not be empty` | Điền `SECRET_KEY` trong `.env` |
| `connection refused` tới PostgreSQL | Kiểm tra dịch vụ PostgreSQL và các biến `DB_*` |
| `DisallowedHost` / lỗi 400 | Thêm domain vào `ALLOWED_HOSTS` |
| `server does not support SSL` ở production | Bật SSL cho PostgreSQL, hoặc đặt `DB_SSLMODE` nếu database nằm trong mạng riêng |
| Trang quản trị báo 404 ở production | Chưa đặt `ADMIN_URL` |
