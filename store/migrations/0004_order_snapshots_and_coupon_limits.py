"""Thêm cột mới và đổi các cột chưa cần dữ liệu sạch. Ràng buộc được đặt ở 0006, sau khi 0005 dọn dữ liệu."""

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


def text(max_length):
    return models.CharField(blank=True, default='', max_length=max_length)


class Migration(migrations.Migration):

    dependencies = [
        ('customer', '0003_initial'),
        ('store', '0003_image_fields_and_value_limits'),
    ]

    operations = [
        # Tên `address` được dành cho bản chụp địa chỉ, nên khóa ngoại cũ đổi tên và giữ nguyên dữ liệu.
        migrations.RenameField('order', 'address', 'customer_address'),
        migrations.AlterField(
            'order', 'customer_address',
            models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='customer.address'),
        ),
        migrations.AddField('order', 'full_name', text(200)),
        migrations.AddField('order', 'email', models.EmailField(blank=True, default='', max_length=254)),
        migrations.AddField('order', 'mobile', text(50)),
        migrations.AddField('order', 'country', text(100)),
        migrations.AddField('order', 'state', text(100)),
        migrations.AddField('order', 'town_city', text(100)),
        migrations.AddField('order', 'address', text(100)),
        migrations.AddField('order', 'zip_code', text(100)),
        migrations.AddField('order', 'stripe_session_id', models.CharField(blank=True, editable=False, max_length=255, null=True)),
        migrations.AddField('order', 'paypal_order_id', models.CharField(blank=True, editable=False, max_length=64, null=True)),
        migrations.AddField('order', 'idempotency_key', models.CharField(blank=True, editable=False, max_length=64, null=True, unique=True)),
        migrations.AddField('order', 'inventory_reserved', models.BooleanField(default=False, editable=False)),
        migrations.AddField('order', 'payment_hold_until', models.DateTimeField(blank=True, editable=False, null=True)),
        migrations.AddField('orderitem', 'product_title', text(100)),
        migrations.AddField('orderitem', 'product_sku', text(50)),
        migrations.AlterField(
            'orderitem', 'product',
            models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='store.product'),
        ),
        migrations.AddField('coupon', 'is_active', models.BooleanField(default=True)),
        migrations.AddField('coupon', 'valid_from', models.DateTimeField(blank=True, help_text='Leave empty to start immediately', null=True)),
        migrations.AddField('coupon', 'valid_to', models.DateTimeField(blank=True, help_text='Leave empty for no expiry', null=True)),
        migrations.AddField('coupon', 'max_uses', models.PositiveIntegerField(blank=True, help_text='Leave empty for unlimited uses', null=True)),
        migrations.AddField('coupon', 'used_count', models.PositiveIntegerField(default=0, editable=False)),
    ]
