#!/usr/bin/env bash
# Sao lưu PostgreSQL của stack production ra file .sql.gz. Chạy trên máy chủ, ở thư mục bất kỳ.
#
#   ./scripts/backup_db.sh
#
# Biến tùy chọn:
#   BACKUP_DIR             nơi lưu, mặc định <repo>/backups
#   BACKUP_KEEP            số bản gần nhất được giữ, mặc định 14 (chạy mỗi ngày là 14 ngày)
#   ENV_FILE               file biến môi trường của stack, mặc định <repo>/.env
#   BACKUP_S3_URI          ví dụ s3://my-bucket/fastcart, cần AWS CLI. Dùng được cho cả Cloudflare R2
#   BACKUP_S3_ENDPOINT_URL với R2: https://<account_id>.r2.cloudflarestorage.com
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
backup_dir="${BACKUP_DIR:-$repo_dir/backups}"
keep="${BACKUP_KEEP:-14}"
export ENV_FILE="${ENV_FILE:-$repo_dir/.env}"
compose=(docker compose --project-directory "$repo_dir" --env-file "$ENV_FILE" -f "$repo_dir/docker-compose.prod.yml")

if ! [[ "$keep" =~ ^[1-9][0-9]*$ ]]; then
    echo "BACKUP_KEEP phải là số nguyên dương" >&2
    exit 1
fi

umask 077 # bản sao lưu chứa dữ liệu khách hàng
mkdir -p "$backup_dir"
target="$backup_dir/fastcart-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
partial="$target.partial"
trap 'rm -f "$partial"' EXIT

# Biến trong dấu nháy đơn được mở bên trong container db.
# shellcheck disable=SC2016
"${compose[@]}" exec -T db sh -c 'pg_dump --clean --if-exists --no-owner -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
    | gzip -9 >"$partial"
gzip -t "$partial"
mv "$partial" "$target"
echo "Đã sao lưu: $target ($(du -h "$target" | cut -f1))"

# Chỉ xoay vòng sau khi bản mới đã ghi xong. Tên file theo thời gian nên sắp theo tên là theo tuổi.
find "$backup_dir" -maxdepth 1 -type f -name 'fastcart-*.sql.gz' | sort -r | tail -n "+$((keep + 1))" \
    | while IFS= read -r old; do
        rm -f -- "$old"
        echo "Đã xóa bản cũ: $old"
    done

if [[ -n "${BACKUP_S3_URI:-}" ]]; then
    s3_args=()
    [[ -n "${BACKUP_S3_ENDPOINT_URL:-}" ]] && s3_args+=(--endpoint-url "$BACKUP_S3_ENDPOINT_URL")
    aws "${s3_args[@]}" s3 cp "$target" "${BACKUP_S3_URI%/}/$(basename "$target")"
    echo "Đã đẩy lên $BACKUP_S3_URI"
fi
