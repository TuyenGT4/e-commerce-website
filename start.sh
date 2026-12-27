#!/usr/bin/env bash
# Khởi động FastCart bằng một lệnh.
#
#   ./start.sh          chạy stack production bằng Docker (build, migrate, up)
#   ./start.sh stop     tắt stack production, giữ nguyên dữ liệu
#   ./start.sh logs     xem log
#   ./start.sh dev      chạy server phát triển trên máy (cần PostgreSQL), ví dụ: ./start.sh dev 8001
#
# Lần đầu chưa có .env, script tạo sẵn .env với khóa ngẫu nhiên rồi dừng để bạn điền phần còn lại.
# ENV_FILE chỉ định file biến môi trường khác cho stack Docker.
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$repo_dir"
export ENV_FILE="${ENV_FILE:-$repo_dir/.env}"
compose=(docker compose --env-file "$ENV_FILE" -f "$repo_dir/docker-compose.prod.yml")

info() { printf '\n==> %s\n' "$*"; }
die() {
    printf 'Lỗi: %s\n' "$*" >&2
    exit 1
}

random_hex() { head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'; }

# Giá trị của biến $1 trong ENV_FILE, rỗng nếu chưa đặt.
env_value() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1; }

create_env_file() {
    (
        umask 077 # file chứa bí mật
        sed -e "s/^SECRET_KEY=$/SECRET_KEY=$(random_hex 32)/" \
            -e "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(random_hex 24)/" \
            -e "s/^REDIS_PASSWORD=$/REDIS_PASSWORD=$(random_hex 32)/" \
            -e "s|^# ADMIN_URL=admin/$|ADMIN_URL=panel-$(random_hex 6)/|" \
            "$repo_dir/.env.example" >"$ENV_FILE"
    )
    cat <<EOF
Đã tạo $ENV_FILE với SECRET_KEY, mật khẩu Postgres, Redis và đường dẫn admin ngẫu nhiên.
Mở file và điền tiếp:
  ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS   (bắt buộc, ví dụ shop.example.com và https://shop.example.com)
  Stripe, PayPal, email, reCAPTCHA       (thiếu thì tính năng tương ứng không chạy)
  DB_PASSWORD                            (chỉ cho chế độ dev)
Rồi chạy lại lệnh vừa rồi.
EOF
}

require_docker() {
    command -v docker >/dev/null || die "chưa cài Docker"
    docker compose version >/dev/null 2>&1 || die "chưa có Docker Compose v2"
    docker info >/dev/null 2>&1 || die "Docker chưa chạy, hoặc user này không có quyền dùng Docker"
}

# Sao lưu trước khi migrate, chỉ khi database đã có dữ liệu và có migration chưa áp dụng.
backup_before_migrate() {
    local has_tables
    # Biến trong dấu nháy đơn được mở bên trong container db.
    # shellcheck disable=SC2016
    has_tables="$("${compose[@]}" exec -T db sh -c \
        'echo "SELECT to_regclass('\''public.django_migrations'\'') IS NOT NULL" | psql -tA -U "$POSTGRES_USER" -d "$POSTGRES_DB"')"
    [[ "$has_tables" == "t" ]] || return 0
    if "${compose[@]}" run --rm -T web python -W ignore manage.py migrate --check >/dev/null 2>&1; then
        return 0
    fi
    info "Có migration mới: sao lưu database trước"
    "$repo_dir/scripts/backup_db.sh"
}

start_production() {
    require_docker
    local name missing=()
    for name in SECRET_KEY ALLOWED_HOSTS CSRF_TRUSTED_ORIGINS POSTGRES_DB POSTGRES_USER POSTGRES_PASSWORD REDIS_PASSWORD; do
        [[ -n "$(env_value "$name")" ]] || missing+=("$name")
    done
    [[ ${#missing[@]} -eq 0 ]] || die "chưa điền trong $ENV_FILE: ${missing[*]}"

    info "Build image"
    "${compose[@]}" build
    info "Khởi động database và Redis"
    "${compose[@]}" up -d --wait db redis
    backup_before_migrate
    info "Migrate"
    "${compose[@]}" run --rm -T web release
    info "Khởi động toàn bộ stack"
    "${compose[@]}" up -d --wait
    # Nạp lại file cấu hình Nginx được mount vào, `up` không tự làm việc này.
    "${compose[@]}" up -d --wait --force-recreate --no-deps nginx
    "${compose[@]}" ps
    info "Đã chạy. Mọi dịch vụ có healthcheck đều healthy."
    if [[ -z "$(env_value NGINX_CONF)" ]]; then
        echo "Lưu ý: chưa bật HTTPS. Trình duyệt vào bằng HTTP sẽ bị chuyển sang HTTPS, xem DEPLOY.md mục 4."
    fi
    echo "Tạo tài khoản quản trị (lần đầu): docker compose -f docker-compose.prod.yml run --rm web python manage.py createsuperuser"
}

start_dev() {
    command -v uv >/dev/null || die "chưa cài uv: https://docs.astral.sh/uv/"
    export DJANGO_SETTINGS_MODULE=ecom_web.settings.dev
    info "Migrate"
    uv run python manage.py migrate ||
        die "migrate thất bại. Kiểm tra PostgreSQL đang chạy và DB_* trong .env (xem huong_dan_chay_django.md)"
    info "Chạy server phát triển"
    exec uv run python manage.py runserver "$@"
}

command="${1:-prod}"
[[ $# -gt 0 ]] && shift

case "$command" in
    prod | stop | logs) ;;
    dev) ENV_FILE="$repo_dir/.env" ;; # Django chỉ đọc .env ở thư mục repo.
    *) die "không hiểu lệnh '$command'. Dùng: ./start.sh [prod|stop|logs|dev]" ;;
esac

if [[ ! -f "$ENV_FILE" ]]; then
    create_env_file
    exit 1
fi

case "$command" in
    prod) start_production ;;
    stop)
        require_docker
        "${compose[@]}" down
        ;;
    logs)
        require_docker
        "${compose[@]}" logs -f --tail 100 "$@"
        ;;
    dev) start_dev "$@" ;;
esac
