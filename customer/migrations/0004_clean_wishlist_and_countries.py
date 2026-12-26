from django.db import migrations
from django.db.models import Min

from plugin.countries import canonical_country


def clean(apps, schema_editor):
    Wishlist = apps.get_model('customer', 'Wishlist')
    Address = apps.get_model('customer', 'Address')

    # Các dòng trùng giống hệt nhau, nên chỉ giữ dòng đầu tiên.
    owned = Wishlist.objects.exclude(user__isnull=True)
    keep = owned.order_by().values('user', 'product').annotate(first=Min('id')).values_list('first', flat=True)
    owned.exclude(id__in=list(keep)).delete()

    # "india " -> "India". Tên không nhận ra được giữ nguyên, khách sẽ phải chọn lại khi đặt hàng.
    for address in Address.objects.exclude(country__isnull=True).iterator():
        country = canonical_country(address.country)
        if country and country != address.country:
            Address.objects.filter(pk=address.pk).update(country=country)


class Migration(migrations.Migration):

    dependencies = [
        ('customer', '0003_initial'),
    ]

    operations = [
        migrations.RunPython(clean, migrations.RunPython.noop),
    ]
