"""
URL configuration for ecom_prj project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

from plugin.rate_limit import rate_limit
from userauths import views as auth_views


urlpatterns = [
    path('', include("store.urls")),
    path('auth/', include("userauths.urls")),
    path('customer/', include("customer.urls")),
    path('vendor/', include("vendor.urls")),
    path('blog/', include("blog.urls")),

    path('password-reset/', auth_views.password_reset_view, name='password_reset'),
    path('password-reset/verify/', auth_views.password_reset_verify_view, name='password_reset_verify'),
    path('password-reset/resend/', auth_views.password_reset_resend_view, name='password_reset_resend'),
    path('password-reset/new-password/', auth_views.password_reset_confirm_view, name='password_reset_confirm'),

    path("ckeditor5/", include('django_ckeditor_5.urls')),

]

handler404 = "django.views.defaults.page_not_found"  # templates/404.html
handler500 = "django.views.defaults.server_error"  # templates/500.html

# ADMIN_URL rỗng (prod chưa cấu hình) thì không mở trang quản trị.
admin_path = settings.ADMIN_URL.strip('/')
if admin_path:
    # django-axes khóa theo email + IP. Giới hạn này chặn thêm việc một IP dò nhiều email.
    admin.site.login = rate_limit("login")(admin.site.login)
    urlpatterns.insert(0, path(f'{admin_path}/', admin.site.urls))

urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
