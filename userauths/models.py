from django.db import models
from django.contrib.auth.models import AbstractUser, UserManager as DjangoUserManager
from django.utils import timezone

from plugin.image_url import image_url


USER_TYPE = (
    ("Vendor", "Vendor"),
    ("Customer", "Customer"),
)

class UserManager(DjangoUserManager):
    @classmethod
    def normalize_email(cls, email):
        return (email or "").strip().lower()

    def get_by_natural_key(self, email):
        """Đăng nhập không phân biệt hoa thường, kể cả với tài khoản cũ còn lưu email viết hoa."""
        matches = list(self.filter(email__iexact=self.normalize_email(email)))
        if len(matches) > 1:
            # Tài khoản trùng từ trước khi có chuẩn hóa: chỉ chấp nhận email khớp chính xác.
            return self.get(email=email)
        if not matches:
            raise self.model.DoesNotExist
        return matches[0]


class User(AbstractUser):
    username = models.CharField(max_length=255, null=True, blank=True)
    email = models.EmailField(unique=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['username']

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        self.email = User.objects.normalize_email(self.email)
        if not self.username:
             self.username = self.email.partition('@')[0]
        super(User, self).save(*args, **kwargs)
    

class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    image = models.ImageField(upload_to='accounts/users', default='default/default-user.jpg', null=True, blank=True)
    full_name = models.CharField(max_length=255, null=True, blank=True)
    mobile = models.CharField(max_length=255, null=True, blank=True)
    user_type = models.CharField(max_length=255, choices=USER_TYPE, null=True, blank=True, default=None)

    def __str__(self):
        return self.user.username

    def get_image_url(self):
        return image_url(self.image)
    
    def save(self, *args, **kwargs):
        if not self.full_name:
             self.full_name = self.user.get_full_name() or self.user.username or self.user.email
        super(Profile, self).save(*args, **kwargs)

    

class ContactMessage(models.Model):
    full_name = models.CharField(max_length=255, null=True, blank=True)
    email = models.EmailField(max_length=255, null=True, blank=True)
    subject = models.CharField(max_length=255, null=True, blank=True)
    message = models.TextField(null=True, blank=True)
    date = models.DateTimeField(default=timezone.now)
    def __str__(self):
        return self.full_name or "Contact message"
    
    class Meta:
        ordering = ['-date']
    