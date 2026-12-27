from django.core.management.base import BaseCommand

from store.services.payments import expire_unpaid_orders


class Command(BaseCommand):
    help = "Đánh dấu Failed và hoàn kho cho các đơn quá hạn thanh toán. Celery Beat tự chạy việc này mỗi 5 phút."

    def handle(self, *args, **options):
        self.stdout.write(f"Expired {expire_unpaid_orders()} unpaid orders")
