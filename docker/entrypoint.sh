#!/bin/sh
# Dùng chung cho mọi container: web | celery_worker | celery_beat | release | <lệnh bất kỳ>.
set -eu

migrate() {
    python manage.py migrate --noinput
}

role="${1:-web}"
[ "$#" -gt 0 ] && shift

case "$role" in
    web)
        # Mặc định không migrate khi khởi động, để nhiều container không migrate cùng lúc.
        # Chỉ bật RUN_MIGRATIONS=true khi chạy đúng một container web (một số PaaS).
        if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then
            migrate
        fi
        exec gunicorn ecom_web.wsgi:application \
            --config /app/docker/gunicorn.conf.py \
            --bind "0.0.0.0:${PORT:-8000}" \
            --workers "${WEB_CONCURRENCY:-3}" \
            --threads "${GUNICORN_THREADS:-4}" \
            --timeout 30 \
            --access-logfile - \
            "$@"
        ;;
    celery_worker)
        exec celery -A ecom_web worker --loglevel=info --concurrency "${CELERY_CONCURRENCY:-2}" "$@"
        ;;
    celery_beat)
        # Chỉ được chạy đúng MỘT container beat, nếu không các task định kỳ bị chạy trùng.
        exec celery -A ecom_web beat --loglevel=info --schedule /tmp/celerybeat-schedule "$@"
        ;;
    release)
        migrate
        ;;
    *)
        exec "$role" "$@"
        ;;
esac
