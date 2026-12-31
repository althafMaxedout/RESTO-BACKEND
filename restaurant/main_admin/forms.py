from uuid import uuid4

from django import forms
from django.contrib.auth.password_validation import password_validators_help_text_html, validate_password
from django.core.exceptions import ValidationError

from ..models import Restaurant, User
from ..queries import staff_with_email


class RestaurantProvisionForm(forms.ModelForm):
    duplicate_email_message = "A restaurant admin already uses this email."

    owner_first_name = forms.CharField(label="Admin first name", max_length=150, required=False)
    owner_last_name = forms.CharField(label="Admin last name", max_length=150, required=False)
    owner_email = forms.EmailField(label="Restaurant admin email", max_length=254)
    owner_password = forms.CharField(
        label="Password", strip=False, max_length=256,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text=password_validators_help_text_html,
    )
    confirm_password = forms.CharField(
        label="Confirm password", strip=False, max_length=256,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    class Meta:
        model = Restaurant
        fields = ("name", "address", "contact_phone", "latitude", "longitude", "radius_m", "accepting_orders")
        labels = {
            "name": "Restaurant name",
            "contact_phone": "Restaurant phone",
            "radius_m": "Ordering radius (metres)",
        }

    def clean_owner_email(self):
        email = self.cleaned_data["owner_email"].lower()
        if self.email_taken(email):
            raise ValidationError(self.duplicate_email_message)
        return email

    def clean(self):
        data = super().clean()
        password = data.get("owner_password")
        email = data.get("owner_email")
        if password and email:
            try:
                validate_password(password, User(email=email))
            except ValidationError as error:
                self.add_error("owner_password", error)
        if password and data.get("confirm_password") and data["confirm_password"] != password:
            self.add_error("confirm_password", "The passwords do not match.")
        return data

    @staticmethod
    def email_taken(email):
        return staff_with_email(email, User.Role.ADMIN).exists()

    def build_owner(self):
        owner = User(
            username=f"owner-{uuid4().hex}",
            email=self.cleaned_data["owner_email"],
            first_name=self.cleaned_data["owner_first_name"],
            last_name=self.cleaned_data["owner_last_name"],
            role=User.Role.ADMIN,
        )
        owner.set_password(self.cleaned_data["owner_password"])
        return owner
