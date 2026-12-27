# syntax=docker/dockerfile:1

FROM ghcr.io/astral-sh/uv:0.13.13 AS uv

FROM python:3.12-slim AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# Dependency ở layer riêng: chỉ cài lại khi pyproject.toml hoặc uv.lock đổi.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --group prod --no-install-project

COPY . .
# Sinh sẵn manifest static. Các giá trị dưới đây chỉ dùng cho lệnh này, không nằm lại trong image.
RUN SECRET_KEY=build-only-placeholder-not-a-real-secret-0123456789 \
    DJANGO_SETTINGS_MODULE=ecom_web.settings.prod \
    .venv/bin/python -W ignore manage.py collectstatic --noinput


FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/app/.venv/bin:$PATH \
    DJANGO_SETTINGS_MODULE=ecom_web.settings.prod

RUN groupadd --system --gid 10001 appuser \
    && useradd --system --uid 10001 --gid appuser --no-create-home appuser

WORKDIR /app
# Mã nguồn thuộc root nên tiến trình app không tự sửa được. Chỉ media/ ghi được.
COPY --from=builder /app /app
RUN install -d -o appuser -g appuser /app/media

USER appuser
EXPOSE 8000
ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["web"]
