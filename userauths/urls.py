from django.urls import path

from userauths import views

app_name = "userauths"

# Các URL đặt lại mật khẩu nằm ở ecom_web/urls.py, vì Django dùng tên không có namespace.
urlpatterns = [
    path("sign-up/", views.register_view, name="sign-up"),
    path("sign-up/verify/", views.sign_up_verify_view, name="sign-up-verify"),
    path("sign-up/resend/", views.sign_up_resend_view, name="sign-up-resend"),
    path("sign-in/", views.login_view, name="sign-in"),
    path("sign-out/", views.logout_view, name="sign-out"),
]
