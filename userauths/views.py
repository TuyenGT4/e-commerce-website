from urllib.parse import urlencode

from django.conf import settings
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from plugin.form_errors import add_form_errors
from plugin.rate_limit import rate_limit
from userauths import forms as userauths_forms
from userauths import services
from userauths.email_codes import EmailCodeError
from userauths.models import EmailCode

SIGN_UP = EmailCode.Purpose.SIGN_UP
PASSWORD_RESET = EmailCode.Purpose.PASSWORD_RESET
CODE_SESSION_KEYS = {SIGN_UP: "sign_up_code_id", PASSWORD_RESET: "password_reset_code_id"}


def get_safe_next_url(request, default='store:index'):
    """Chỉ chấp nhận `next` là đường dẫn trong chính site này."""
    next_url = request.GET.get("next", "")
    is_safe = url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    )
    # JS cũ có thể gửi chuỗi "undefined".
    if not is_safe or next_url.strip('/') == 'undefined':
        return default
    return next_url


def url_with_next(request, name):
    """URL của bước kế tiếp, giữ lại `next` để cuối cùng quay về đúng trang người dùng đang xem."""
    next_url = get_safe_next_url(request, default="")
    return reverse(name) + (f"?{urlencode({'next': next_url})}" if next_url else "")


def get_email_code(request, purpose):
    """Yêu cầu đang chờ của phiên này, hoặc None."""
    pk = request.session.get(CODE_SESSION_KEYS[purpose])
    return EmailCode.objects.select_related("user").filter(pk=pk, purpose=purpose).first() if pk else None


@rate_limit("sign_up")
def register_view(request):
    if request.user.is_authenticated:
        messages.warning(request, "You are already logged in")
        return redirect('/')

    form = userauths_forms.UserRegisterForm(request.POST or None)

    if request.method == 'POST':
        if form.is_valid():
            data = form.cleaned_data
            try:
                code = services.request_sign_up_code(
                    email=data['email'], password=data['password1'], full_name=data['full_name'],
                    mobile=data['mobile'], user_type=data['user_type'],
                )
            except EmailCodeError as error:
                messages.error(request, str(error))
            else:
                request.session[CODE_SESSION_KEYS[SIGN_UP]] = code.pk
                return redirect(url_with_next(request, 'userauths:sign-up-verify'))
        else:
            friendly_names = {
                'full_name': 'Full Name',
                'mobile': 'Mobile Number',
                'email': 'Email Address',
                'password1': 'Password',
                'password2': 'Confirm Password',
                'captcha': 'Captcha'
            }
            for field, errors in form.errors.items():
                for error in errors:
                    if field == '__all__':
                        messages.error(request, error)
                    else:
                        messages.error(request, f"{friendly_names.get(field, field.capitalize())}: {error}")

    context = {
        'form':form
    }
    return render(request, 'userauths/sign-up.html', context)


def render_code_page(request, code, form, *, resend_url, restart_url):
    return render(request, "userauths/verify_code.html", {
        "form": form,
        "email": code.email,
        "is_sign_up": code.purpose == SIGN_UP,
        "minutes": settings.EMAIL_CODE_TTL_MINUTES,
        "resend_url": resend_url,
        "restart_url": restart_url,
    })


@never_cache
@rate_limit("verify_code")
def sign_up_verify_view(request):
    code = get_email_code(request, SIGN_UP)
    if request.user.is_authenticated or code is None:
        return redirect(url_with_next(request, "userauths:sign-up"))

    form = userauths_forms.EmailCodeForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            user = services.complete_sign_up(code, form.cleaned_data["code"])
        except EmailCodeError as error:
            messages.error(request, str(error))
        else:
            del request.session[CODE_SESSION_KEYS[SIGN_UP]]
            # Email vừa được xác nhận nên không cần authenticate() lại.
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            messages.success(request, "Account was created successfully.")
            return redirect(get_safe_next_url(request))
    else:
        add_form_errors(request, form)

    return render_code_page(
        request, code, form,
        resend_url=url_with_next(request, "userauths:sign-up-resend"),
        restart_url=url_with_next(request, "userauths:sign-up"),
    )


def resend_and_redirect(request, purpose, *, verify_name, start_name):
    code = get_email_code(request, purpose)
    if code is None or code.verified_at:
        return redirect(url_with_next(request, start_name))
    try:
        services.resend_code(code)
    except EmailCodeError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "A new code is on its way. The previous code no longer works.")
    return redirect(url_with_next(request, verify_name))


@require_POST
def sign_up_resend_view(request):
    return resend_and_redirect(
        request, SIGN_UP, verify_name="userauths:sign-up-verify", start_name="userauths:sign-up"
    )


@rate_limit("login")
def login_view(request):
    if request.user.is_authenticated:
        messages.warning(request, "You are already logged in")
        return redirect('store:index')
    
    if request.method == 'POST':
        form = userauths_forms.LoginForm(request.POST)  
        if form.is_valid():
            email = form.cleaned_data.get('email')
            password = form.cleaned_data.get('password')
            
            # Nếu form valid (vượt qua cả captcha), tiến hành xác thực
            user_authenticate = authenticate(request, username=email, password=password)
            
            if user_authenticate is not None:
                login(request, user_authenticate)
                messages.success(request, "You are Logged In")
                return redirect(get_safe_next_url(request))
            else:
                messages.error(request, 'Email or password is incorrect')
        else:
            # captcha hoặc form không hợp lệ
            for field, errors in form.errors.items():
                for error in errors:
                    if field == 'captcha':
                        messages.error(request, 'Captcha verification failed. Please try again.')
                    else:
                        messages.error(request, error)
    else:
        form = userauths_forms.LoginForm()  

    return render(request, "userauths/sign-in.html", {'form': form})

@require_POST
def logout_view(request):
    if "cart_id" in request.session:
        cart_id = request.session['cart_id']
    else:
        cart_id = None
    logout(request)
    request.session['cart_id'] = cart_id
    messages.success(request, 'You have been logged out.')
    return redirect("userauths:sign-in")


def handle_change_password(request, *, template, form_url, success_url):
    """Phần chung của trang đổi mật khẩu bên customer và vendor."""
    if request.method != "POST":
        return render(request, template)

    form = userauths_forms.ChangePasswordForm(request.user, request.POST)
    if not form.is_valid():
        add_form_errors(request, form)
        return redirect(form_url)

    user = form.save()
    # Giữ phiên hiện tại, các phiên khác của user bị đăng xuất.
    update_session_auth_hash(request, user)
    messages.success(request, "Password Changed Successfully")
    return redirect(success_url)


@rate_limit("password_reset_ip")
def password_reset_view(request):
    form = PasswordResetForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            code = services.request_password_reset_code(form.cleaned_data["email"])
        except EmailCodeError as error:
            messages.error(request, str(error))
        else:
            request.session[CODE_SESSION_KEYS[PASSWORD_RESET]] = code.pk
            return redirect("password_reset_verify")
    else:
        add_form_errors(request, form)
    return render(request, "userauths/password/password_reset.html", {"form": form})


@never_cache
@rate_limit("verify_code")
def password_reset_verify_view(request):
    code = get_email_code(request, PASSWORD_RESET)
    if code is None:
        return redirect("password_reset")
    if code.verified_at:
        return redirect("password_reset_confirm")

    form = userauths_forms.EmailCodeForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            services.verify_password_reset(code, form.cleaned_data["code"])
        except EmailCodeError as error:
            messages.error(request, str(error))
        else:
            return redirect("password_reset_confirm")
    else:
        add_form_errors(request, form)

    return render_code_page(
        request, code, form,
        resend_url=reverse("password_reset_resend"), restart_url=reverse("password_reset"),
    )


@require_POST
def password_reset_resend_view(request):
    return resend_and_redirect(
        request, PASSWORD_RESET, verify_name="password_reset_verify", start_name="password_reset"
    )


@never_cache
def password_reset_confirm_view(request):
    """Đặt mật khẩu mới. Chỉ vào được sau khi phiên này đã nhập đúng mã."""
    code = get_email_code(request, PASSWORD_RESET)
    if code is None or not services.can_set_password(code):
        messages.error(request, "Please request a new code to reset your password.")
        return redirect("password_reset")

    form = SetPasswordForm(code.user, request.POST if request.method == "POST" else None)
    if form.is_valid():
        services.finish_password_reset(code, form)
        del request.session[CODE_SESSION_KEYS[PASSWORD_RESET]]
        messages.success(request, "Your password has been changed. You can now sign in.")
        return redirect("userauths:sign-in")
    add_form_errors(request, form)
    return render(request, "userauths/password/password_reset_confirmation.html")


def handler404(request, exception, *args, **kwargs):
    context = {}
    response = render(request, 'userauths/404.html', context)
    response.status_code = 404
    return response

def handler500(request, *args, **kwargs):
    context = {}
    response = render(request, 'userauths/500.html', context)
    response.status_code = 500
    return response
