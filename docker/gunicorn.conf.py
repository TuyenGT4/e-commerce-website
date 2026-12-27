"""Cấu hình Gunicorn. Số worker, thread, timeout do entrypoint.sh truyền vào."""

from gunicorn.glogging import Logger

from ecom_web.logging_filters import redact

# File heartbeat của worker đặt trên RAM, tránh treo khi ổ đĩa container chậm.
worker_tmp_dir = "/dev/shm"
control_socket_disable = True

# Không ghi query string và Referer: có thể chứa session_id thanh toán hoặc token đặt lại mật khẩu.
access_log_format = '%({x-real-ip}i)s "%(m)s %(U)s %(H)s" %(s)s %(b)s %(M)sms "%(a)s"'


class RedactingLogger(Logger):
    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        atoms["U"] = redact(atoms["U"])
        return atoms


logger_class = RedactingLogger
