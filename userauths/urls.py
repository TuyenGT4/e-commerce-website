from django.urls import path

from userauths import views

app_name = "userauths"

# Các URL đặt lại mật khẩu nằm ở ecom_web/urls.py: Django và template email gọi chúng
# bằng tên không có namespace.
urlpatterns = [
    path("sign-up/", views.register_view, name="sign-up"),
    path("sign-in/", views.login_view, name="sign-in"),
    path("sign-out/", views.logout_view, name="sign-out"),
]
