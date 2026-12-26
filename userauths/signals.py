from django.db.models.signals import post_save
from django.dispatch import receiver

from userauths.models import Profile, User


@receiver(post_save, sender=User, dispatch_uid="create_profile_for_new_user")
def create_profile_for_new_user(sender, instance, created, raw, **kwargs):
    """Mọi User mới đều có Profile, kể cả tạo bằng createsuperuser hoặc trang quản trị."""
    # raw: loaddata tự nạp Profile từ fixture.
    if created and not raw:
        Profile.objects.get_or_create(user=instance)
