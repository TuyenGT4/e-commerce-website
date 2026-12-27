import re

from django import forms

from customer.models import Address
from userauths.models import ContactMessage


MAX_ID = 2_147_483_647  # Giới hạn của cột integer trong PostgreSQL


def valid_ids(values):
    """Đổi các giá trị trên URL thành số nguyên, bỏ qua giá trị không hợp lệ."""
    return [
        int(value) for value in values
        if value.isascii() and value.isdecimal() and len(value) <= 10 and int(value) <= MAX_ID
    ]


class CartItemForm(forms.Form):
    id = forms.IntegerField(min_value=1, max_value=MAX_ID)
    qty = forms.IntegerField(min_value=1, max_value=MAX_ID)
    color = forms.CharField(max_length=100, required=False)
    size = forms.CharField(max_length=100, required=False)


class UpdateCartItemForm(forms.Form):
    item_id = forms.IntegerField(min_value=1, max_value=MAX_ID)
    qty = forms.IntegerField(min_value=1, max_value=MAX_ID)


class DeleteCartItemForm(forms.Form):
    item_id = forms.IntegerField(min_value=1, max_value=MAX_ID)


class CreateOrderForm(forms.Form):
    address = forms.ModelChoiceField(
        queryset=Address.objects.none(),
        error_messages={
            "required": "Please select an address to continue",
            "invalid_choice": "Please select an address to continue",
        },
    )
    idempotency_key = forms.CharField(max_length=64, required=False)

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["address"].queryset = Address.objects.filter(user=user)


class CouponApplyForm(forms.Form):
    coupon_code = forms.CharField(max_length=100, error_messages={"required": "No coupon entered"})


class OrderTrackerForm(forms.Form):
    item_id = forms.CharField(label="Tracking or item ID", max_length=100)
    contact = forms.CharField(label="Email or phone number", max_length=254)


class ContactForm(forms.ModelForm):
    email = forms.EmailField(max_length=255)

    class Meta:
        model = ContactMessage
        fields = ["full_name", "email", "subject", "message"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["full_name"].required = True
        self.fields["message"].required = True


def contact_matches_order(contact, order):
    """True khi `contact` là email hoặc số điện thoại đã dùng để đặt đơn."""
    if "@" in contact:
        emails = {
            order.email.strip().lower(),
            order.customer.email.lower() if order.customer else "",
        }
        return contact.strip().lower() in emails - {""}

    digits = re.sub(r"\D", "", contact)
    phone = re.sub(r"\D", "", order.mobile)
    # Số quá ngắn dễ đoán, nên không được coi là yếu tố xác thực.
    return len(phone) >= 7 and digits == phone
