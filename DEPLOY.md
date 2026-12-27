# Triển khai FastCart

Stack gồm 6 container: `nginx` (nhánh stable 1.30), `web` (Gunicorn), `celery_worker`, `celery_beat`, `db` (PostgreSQL 17), `redis`.

Đặt alias cho gọn, chạy trong thư mục repo:

```bash
alias dc='docker compose -f docker-compose.prod.yml'
```

## 1. Biến môi trường

`cp .env.example .env`, `chmod 600 .env`, rồi điền. Không commit `.env`.

- [ ] `SECRET_KEY` (ngẫu nhiên, từ 50 ký tự)
- [ ] `ALLOWED_HOSTS=shop.example.com` và `CSRF_TRUSTED_ORIGINS=https://shop.example.com`
- [ ] `ADMIN_URL` (chuỗi khó đoán, kết thúc bằng `/`)
- [ ] `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`
- [ ] `REDIS_PASSWORD` (chỉ chữ và số)
- [ ] `TRUSTED_PROXY_COUNT=1` (chỉ có Nginx phía trước)
- [ ] `STRIPE_PUBLIC_KEY`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`
- [ ] `PAYPAL_CLIENT_ID`, `PAYPAL_SECRET_ID`, `PAYPAL_WEBHOOK_ID`, `PAYPAL_MODE`
- [ ] `EMAIL_BACKEND`, `DEFAULT_FROM_EMAIL`, cùng nhóm `MAILGUN_*` hoặc `EMAIL_HOST*`
- [ ] `DJANGO_RECAPTCHA_PUBLIC_KEY`, `DJANGO_RECAPTCHA_PRIVATE_KEY`
- [ ] `SENTRY_DSN` (nên có)
- [ ] `USE_S3` và nhóm `AWS_*` (nếu lưu ảnh trên S3/R2)

Compose tự đặt `DB_*`, `REDIS_URL`, `CELERY_BROKER_URL`, `DB_SSLMODE=disable` cho các container.

## 2. Deploy lần đầu

Cách nhanh, một lệnh cho cả lần đầu lẫn các lần sau (build, sao lưu nếu có migration mới, migrate, up):

```bash
./start.sh
```

Chưa có `.env` thì script tạo sẵn với khóa ngẫu nhiên rồi dừng để bạn điền phần còn lại. `./start.sh stop` để tắt,
`./start.sh logs` để xem log. Script không `git pull` và không `docker compose pull`: khi nâng cấp, chạy `git pull` trước.
Sau lần đầu, tạo tài khoản quản trị bằng lệnh `createsuperuser` ở cuối khối dưới.

Làm từng bước bằng tay:

```bash
dc build
dc up -d db redis
dc run --rm web release
dc up -d
dc run --rm web python manage.py createsuperuser
dc ps
```

`celery_beat` chỉ được chạy **đúng 1 container**. Không dùng `--scale celery_beat=2`, không chạy thêm beat ở máy khác
trỏ cùng Redis, nếu không `expire_unpaid_orders_task` bị chạy trùng. Không cần cron cho task này.

## 3. Nâng cấp

```bash
./scripts/backup_db.sh
git pull
dc pull db redis nginx           # lấy bản vá bảo mật của image nền
dc build --pull
dc run --rm web release
dc up -d
dc up -d --force-recreate nginx   # để nhận cấu hình Nginx mới
curl -fsS https://shop.example.com/healthz/
```

Quay lại bản cũ: `git checkout <tag cũ>`, `dc build`, `dc up -d`. Nếu bản mới đã chạy migration không tương thích
ngược thì phải khôi phục database từ bản sao lưu.

## 4. HTTPS

App chuyển mọi request HTTP sang HTTPS (trừ `/healthz/`) và gửi HSTS kèm `includeSubDomains; preload`, nên
**mọi subdomain cũng phải có HTTPS**. Chọn một cách.

### A. Nginx + Certbot

1. Trỏ DNS A/AAAA về máy chủ, mở cổng 80 và 443.
2. Khi `.env` chưa đặt `NGINX_CONF`, khởi động stack rồi xin chứng chỉ. Cấu hình mặc định chưa phục vụ
   ACME challenge, nên lần đầu dùng chế độ standalone:

```bash
dc stop nginx
docker run --rm -p 80:80 -v "$PWD/certbot/conf:/etc/letsencrypt" certbot/certbot certonly --standalone -d shop.example.com
```

3. `cp nginx/tls.conf.example nginx/tls.conf`, thay `shop.example.com`, thêm `NGINX_CONF=./nginx/tls.conf` vào `.env`,
   rồi `dc up -d nginx`.
4. Gia hạn, thêm vào crontab (thay `/srv/fastcart` bằng thư mục repo; cron không tự `cd` vào đó):

```cron
30 3 * * * cd /srv/fastcart && docker run --rm -v "$PWD/certbot/conf:/etc/letsencrypt" -v "$PWD/certbot/www:/var/www/certbot" certbot/certbot renew --webroot -w /var/www/certbot && docker compose -f docker-compose.prod.yml exec -T nginx nginx -s reload
```

### B. Cloudflare Tunnel hoặc Proxy

Cloudflare giữ chứng chỉ và gọi Nginx qua HTTP, nên Nginx phải báo cho app biết khách đang dùng HTTPS:

- Trong `nginx/snippets/proxy.conf`, đổi `X-Forwarded-Proto $scheme` thành `X-Forwarded-Proto https`.
- **Chỉ làm vậy khi cổng 80 không mở ra internet.** Với Tunnel: đặt `HTTP_PORT=127.0.0.1:8080`,
  `HTTPS_PORT=127.0.0.1:8443` và trỏ `cloudflared` tới `http://127.0.0.1:8080`.
- Để app thấy IP thật của khách (giới hạn tần suất, khóa đăng nhập), thêm vào `nginx/snippets/http.conf`:

```nginx
set_real_ip_from 172.16.0.0/12;   # mạng Docker, nơi cloudflared trên máy chủ đi vào
real_ip_header CF-Connecting-IP;
```

  Giữ `TRUSTED_PROXY_COUNT=1`. Với Proxy (không Tunnel), thay dải trên bằng các dải IP của Cloudflare và
  chặn mọi nguồn khác bằng firewall của nhà cung cấp VPS hoặc chuỗi
  `DOCKER-USER` của iptables. Cổng do Docker mở **không** bị `ufw` chặn.

## 5. Webhook thanh toán

**Stripe** (Developers → Webhooks): URL `https://shop.example.com/webhooks/stripe/`, sự kiện
`checkout.session.completed`, `checkout.session.expired`, `payment_intent.payment_failed`.
Chép signing secret (`whsec_...`) vào `STRIPE_WEBHOOK_SECRET`.

**PayPal** (Developer Dashboard → app → Webhooks): URL `https://shop.example.com/webhooks/paypal/`, sự kiện
`CHECKOUT.ORDER.APPROVED`, `PAYMENT.CAPTURE.COMPLETED`, `PAYMENT.CAPTURE.DENIED`.
Chép Webhook ID vào `PAYPAL_WEBHOOK_ID`.

Sau khi sửa `.env`: `dc up -d` để container nhận giá trị mới.

## 6. Sao lưu và khôi phục

```bash
./scripts/backup_db.sh
```

Crontab mỗi ngày 2 giờ sáng:

```cron
0 2 * * * /srv/fastcart/scripts/backup_db.sh >> /var/log/fastcart-backup.log 2>&1
```

Giữ 14 bản gần nhất (`BACKUP_KEEP`). Nên đẩy ra ngoài máy chủ: cài AWS CLI, đặt `BACKUP_S3_URI` (và
`BACKUP_S3_ENDPOINT_URL` với R2) trong crontab, khóa truy cập đặt bằng `aws configure`.
Script không sao lưu ảnh: nếu `USE_S3=False`, sao lưu thêm volume `fastcart_media`.

Khôi phục (**xóa toàn bộ database hiện tại** rồi nạp bản sao lưu, chọn đúng file). Tạo lại database để bảng do
bản mới thêm vào không cản việc khôi phục:

```bash
./scripts/backup_db.sh
dc stop web celery_worker celery_beat
dc exec -T db sh -c 'dropdb --force -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
gunzip -c backups/fastcart-YYYYMMDDTHHMMSSZ.sql.gz | dc exec -T db sh -c 'psql -v ON_ERROR_STOP=1 --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
dc up -d
```

## 7. Smoke test bắt buộc trước khi Go-Live

Làm trên domain thật với HTTPS, khóa **test/sandbox** (`PAYPAL_MODE=sandbox`).

- [ ] `curl -i https://shop.example.com/healthz/` trả 200, `db` và `cache` đều `ok`
- [ ] `dc ps`: mọi container `running`/`healthy`, chỉ có 1 `celery_beat`
- [ ] `dc logs celery_beat` thấy `expire-unpaid-orders` mỗi 5 phút, `dc logs celery_worker` thấy task chạy xong
- [ ] **Stripe Test Mode**: đặt 1 đơn, trả bằng thẻ `4242 4242 4242 4242`. Kiểm tra riêng:
  - trang Stripe Checkout mở được (Stripe SDK v17 và `allowed_payment_method_types` được API chấp nhận)
  - Stripe Dashboard cho thấy webhook `checkout.session.completed` trả 200
  - đơn chuyển `Paid`, tồn kho giảm đúng một lần
- [ ] **PayPal Sandbox**: 1 thanh toán đến khi đơn `Paid`, webhook trả 200
- [ ] Email đơn hàng, mã xác nhận đăng ký và mã đặt lại mật khẩu đến được hộp thư (Mailgun hoặc SMTP)
- [ ] Vendor tải ảnh sản phẩm, ảnh hiển thị được từ S3/R2 hoặc `/media/`
- [ ] Đăng nhập, đăng ký (reCAPTCHA khóa thật), trang quản trị, trình soạn CKEditor
- [ ] Console trình duyệt không báo lỗi Content-Security-Policy ở trang checkout và vendor
- [ ] `./scripts/backup_db.sh` chạy được và đã thử khôi phục trên máy khác
- [ ] Sentry nhận được sự kiện: `dc exec web python -c "import django; django.setup(); import sentry_sdk; sentry_sdk.capture_message('smoke test'); sentry_sdk.flush()"`

Khi mọi mục đạt: đổi sang khóa live, `PAYPAL_MODE=live`, tạo lại webhook live, `dc up -d`, thử 1 giao dịch nhỏ thật.

## 8. PaaS (không dùng Compose)

Dùng cùng `Dockerfile`. Tạo 3 tiến trình từ một image: `web`, `celery_worker`, `celery_beat` (1 instance).
Lệnh release: `release`. Cần PostgreSQL và Redis do PaaS cấp.

- Đặt `DB_*` (app không đọc `DATABASE_URL`), `REDIS_URL`, `ALLOWED_HOSTS`, `TRUSTED_PROXY_COUNT` theo số proxy
  của nền tảng. Gunicorn tự nghe cổng `$PORT`.
- Không có Nginx thì ảnh tải lên không được phục vụ và ổ đĩa thường bị xóa khi deploy: **bắt buộc `USE_S3=True`**.
  Cũng không có Content-Security-Policy và Permissions-Policy của Nginx.
- Proxy của nền tảng phải tự ghi đè `X-Forwarded-Proto`.
