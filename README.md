# FastCart

Website thương mại điện tử nhiều nhà bán, viết bằng Django 5.2 LTS.

## Tính năng

- **Khách hàng**: xem và lọc sản phẩm, giỏ hàng, mã giảm giá, thanh toán Stripe hoặc PayPal, theo dõi đơn, địa chỉ,
  danh sách yêu thích, thông báo.
- **Nhà bán**: quản lý sản phẩm, biến thể và ảnh, đơn hàng, mã giảm giá, trả lời đánh giá.
- **Blog** có bình luận và lượt thích, trang quản trị Jazzmin.
- **Bảo mật**: phân quyền theo vai trò, giới hạn tần suất, khóa đăng nhập khi dò mật khẩu, lọc HTML, reCAPTCHA,
  webhook thanh toán có xác minh chữ ký.

## Công nghệ

Python 3.12, Django 5.2, PostgreSQL 17, Redis 7, Celery, Bootstrap, Gunicorn, Nginx, Docker Compose.
Quản lý gói bằng [uv](https://docs.astral.sh/uv/).

## Chạy trên máy (phát triển)

Cần `uv` và PostgreSQL đang chạy.

1. Tạo database (mật khẩu nhập ở đây điền vào `DB_PASSWORD`):

```bash
sudo -u postgres createuser --pwprompt --createdb fastcart
```

```bash
sudo -u postgres createdb --owner=fastcart fastcart
```

2. Chạy:

```bash
./start.sh dev
```

Chưa có `.env` thì script tạo sẵn rồi dừng; điền `DB_PASSWORD` và chạy lại. Trang web ở <http://127.0.0.1:8000/>.

3. Tạo tài khoản quản trị. Đường dẫn trang quản trị là giá trị `ADMIN_URL` trong `.env`.

```bash
uv run python manage.py createsuperuser
```

Không có `REDIS_URL` thì email và tác vụ nền chạy ngay trong request, email in ra terminal. Hướng dẫn chi tiết hơn:
[huong_dan_chay_django.md](huong_dan_chay_django.md).

## Chạy production bằng Docker

```bash
./start.sh
```

Lệnh này build image và bật 6 container: `nginx`, `web`, `celery_worker`, `celery_beat`, `db`, `redis`.
Cần cấu hình HTTPS trước khi dùng được từ trình duyệt. Xem [DEPLOY.md](DEPLOY.md): biến môi trường, HTTPS, webhook,
sao lưu, smoke test trước khi go-live.

| Lệnh | Việc làm |
|---|---|
| `./start.sh` | Build, sao lưu nếu có migration mới, migrate, khởi động |
| `./start.sh stop` | Tắt stack, giữ dữ liệu |
| `./start.sh logs` | Xem log |
| `./scripts/backup_db.sh` | Sao lưu database |

## Biến môi trường

Mọi biến được giải thích trong [.env.example](.env.example). Không commit `.env`.

## Kiểm tra

```bash
uv run pytest
```

```bash
uv run ruff check .
```

```bash
uv run bandit -r blog customer ecom_web plugin store userauths vendor -ll
```

Test mặc định chạy trên SQLite, không cần `.env`. CI (GitHub Actions) chạy trên PostgreSQL và Redis thật.

## Cấu trúc

| Thư mục | Nội dung |
|---|---|
| `store/` | Sản phẩm, giỏ hàng, đơn hàng, thanh toán (`store/services/`) |
| `vendor/` | Khu vực nhà bán |
| `customer/` | Khu vực khách hàng |
| `userauths/` | Đăng ký, đăng nhập, hồ sơ |
| `blog/` | Bài viết và bình luận |
| `ecom_web/` | Settings, URL gốc, Celery, healthcheck |
| `plugin/` | Hàm dùng chung |
| `templates/`, `static/` | Giao diện |
| `docker/`, `nginx/`, `scripts/` | Đóng gói và vận hành |
