from django import forms

from customer.models import Address


class AddressForm(forms.ModelForm):
    email = forms.EmailField(max_length=100)

    class Meta:
        model = Address
        fields = ["full_name", "mobile", "email", "country", "state", "city", "address", "zip_code"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Model cho phép NULL, nhưng thiếu các trường này thì không giao hàng được.
        for name in ("full_name", "mobile", "country", "city", "address"):
            self.fields[name].required = True
