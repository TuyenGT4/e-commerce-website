from django import forms

from customer.models import Address
from plugin.countries import COUNTRY_CHOICES, canonical_country


class AddressForm(forms.ModelForm):
    email = forms.EmailField(max_length=100)
    country = forms.ChoiceField(
        choices=[("", "Select a country"), *COUNTRY_CHOICES],
        widget=forms.Select(attrs={"class": "form-select rounded"}),
    )

    class Meta:
        model = Address
        fields = ["full_name", "mobile", "email", "country", "state", "city", "address", "zip_code"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Địa chỉ cũ có thể lưu "india". Tên không nhận ra được thì để trống cho khách chọn lại.
        self.initial["country"] = canonical_country(self.initial.get("country")) or ""
        # Model cho phép NULL, nhưng thiếu các trường này thì không giao hàng được.
        for name in ("full_name", "mobile", "country", "city", "address"):
            self.fields[name].required = True
