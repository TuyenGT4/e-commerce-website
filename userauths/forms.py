from django import forms
from django.contrib.auth.forms import BaseUserCreationForm, UserChangeForm, UserCreationForm
from django.contrib.auth.password_validation import validate_password
from django.core.validators import RegexValidator

from plugin.image_upload import SafeImageField
from userauths.models import Profile, User

from django_recaptcha.fields import ReCaptchaField
from django_recaptcha.widgets import ReCaptchaV2Checkbox

USER_TYPE = (
    ("Vendor", "Vendor"),
    ("Customer", "Customer"),
)


class UniqueEmailMixin:
    """Chuẩn hóa email và chặn trùng không phân biệt hoa thường."""

    def clean_email(self):
        email = User.objects.normalize_email(self.cleaned_data.get('email'))
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("This email address is already in use. Please choose a different one.")
        return email


class UserRegisterForm(UniqueEmailMixin, UserCreationForm):
    full_name = forms.CharField(widget=forms.TextInput(attrs={'class': 'form-control rounded', 'placeholder':'Full Name'}), required=True, max_length=100)
    mobile = forms.CharField(widget=forms.TextInput(attrs={'class': 'form-control rounded', 'placeholder':'Mobile Number'}), required=True, max_length=50)
    email = forms.EmailField(widget=forms.TextInput(attrs={'class': 'form-control rounded' , 'placeholder':'Email Address'}), required=True)
    password1 = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control rounded' , 'placeholder':'Password'}), strip=False, required=True)
    password2 = forms.CharField(widget=forms.PasswordInput(attrs={ 'class': 'form-control rounded' , 'placeholder':'Confirm Password'}), strip=False, required=True)
    captcha = ReCaptchaField(widget=ReCaptchaV2Checkbox())
    user_type = forms.ChoiceField(choices=USER_TYPE, initial="Customer", widget=forms.Select(attrs={"class": "form-select"}))

    class Meta:
        model = User
        fields = ['full_name', 'mobile', 'email', 'password1', 'password2', 'captcha', 'user_type']

    def validate_password_for_user(self, user, password_field_name="password1"):
        # Mặc định của Django gắn lỗi mật khẩu yếu vào ô xác nhận.
        super().validate_password_for_user(user, password_field_name)


class LoginForm(forms.Form):
    email = forms.EmailField(widget=forms.TextInput(attrs={'class': 'form-control rounded' , 'name': "email", 'placeholder':'Email Address'}), required=True)
    password = forms.CharField(widget=forms.PasswordInput(attrs={'class':'form-control rounded' , 'name': "password", 'placeholder':'Password'}), strip=False, required=True)
    captcha = ReCaptchaField(widget=ReCaptchaV2Checkbox())

    def clean_email(self):
        return User.objects.normalize_email(self.cleaned_data['email'])


class EmailCodeForm(forms.Form):
    code = forms.CharField(
        max_length=20,
        validators=[RegexValidator(r"^[0-9]{6}\Z", "Enter the 6-digit code from the email.")],
        widget=forms.TextInput(attrs={
            "class": "form-control form-control-lg rounded text-center", "placeholder": "123456",
            "inputmode": "numeric", "autocomplete": "one-time-code", "autofocus": True,
        }),
    )

    def __init__(self, data=None, *args, **kwargs):
        # Người dùng hay dán mã kèm dấu cách. Phải bỏ trước khi validator chạy.
        if data is not None:
            data = {**data.dict(), "code": "".join(data.get("code", "").split())}
        super().__init__(data, *args, **kwargs)


class AdminUserCreationForm(UniqueEmailMixin, BaseUserCreationForm):
    """Tạo user trong trang quản trị. Mật khẩu được hash trong save() của lớp cha."""

    class Meta:
        model = User
        fields = ['email', 'username']
        # UsernameField của Django báo lỗi khi username để trống.
        field_classes = {}


class AdminUserChangeForm(UniqueEmailMixin, UserChangeForm):
    class Meta:
        model = User
        fields = '__all__'
        field_classes = {}


class ChangePasswordForm(forms.Form):
    """Dùng chung cho customer và vendor."""

    old_password = forms.CharField(label="Current password", strip=False, widget=forms.PasswordInput)
    new_password = forms.CharField(label="New password", strip=False, widget=forms.PasswordInput)
    confirm_new_password = forms.CharField(label="Confirm new password", strip=False, widget=forms.PasswordInput)

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_old_password(self):
        old_password = self.cleaned_data['old_password']
        if not self.user.check_password(old_password):
            raise forms.ValidationError("Old password is not correct")
        return old_password

    def clean_new_password(self):
        new_password = self.cleaned_data['new_password']
        validate_password(new_password, self.user)
        return new_password

    def clean_confirm_new_password(self):
        confirmation = self.cleaned_data['confirm_new_password']
        new_password = self.cleaned_data.get('new_password')
        if new_password and confirmation != new_password:
            raise forms.ValidationError("Confirm Password and New Password Does Not Match")
        return confirmation

    def save(self):
        self.user.set_password(self.cleaned_data['new_password'])
        self.user.save(update_fields=['password'])
        return self.user


class ProfileForm(forms.ModelForm):
    """Dùng chung cho customer và vendor."""

    image = SafeImageField(required=False, widget=forms.FileInput)

    class Meta:
        model = Profile
        fields = ['image', 'full_name', 'mobile']
