from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.db import transaction
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from plugin.form_errors import add_form_errors
from plugin.rate_limit import posted_email, rate_limit
from userauths import models as userauths_models
from userauths import forms as userauths_forms
from vendor import models as vendor_models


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


@rate_limit("sign_up")
def register_view(request):
    if request.user.is_authenticated:
        messages.warning(request, "You are already logged in")
        return redirect('/')   

    form = userauths_forms.UserRegisterForm(request.POST or None)

    if request.method == 'POST':
        if form.is_valid():
            full_name = form.cleaned_data['full_name']
            user_type = form.cleaned_data['user_type']

            with transaction.atomic():
                user = form.save()
                # Profile được signal post_save tạo sẵn.
                userauths_models.Profile.objects.filter(user=user).update(
                    full_name=full_name,
                    mobile=form.cleaned_data['mobile'],
                    user_type=user_type,
                )
                if user_type == "Vendor":
                    vendor_models.Vendor.objects.create(user=user, store_name=full_name)

            # Vừa tạo tài khoản bằng chính mật khẩu này nên không cần authenticate() lại.
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')

            messages.success(request, "Account was created successfully.")
            return redirect(get_safe_next_url(request))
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


# Giới hạn theo IP và theo email nhận, để không ai bị dội email dù kẻ gửi đổi IP.
password_reset_view = rate_limit("password_reset_ip")(
    rate_limit("password_reset_email", identify=posted_email)(
        auth_views.PasswordResetView.as_view(template_name='userauths/password/password_reset.html')
    )
)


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
