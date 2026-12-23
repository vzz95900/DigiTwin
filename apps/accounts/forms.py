from __future__ import annotations

import re

from django import forms
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password

User = get_user_model()


def _unique_username_from_email(email: str) -> str:
    base = re.sub(r"[^a-z0-9_]", "", email.split("@", 1)[0].lower()) or "user"
    candidate = base[:24]
    counter = 1
    while User.objects.filter(username=candidate).exists():
        suffix = f"_{counter}"
        candidate = f"{base[: 24 - len(suffix)]}{suffix}"
        counter += 1
    return candidate


class EmailSignupForm(forms.Form):
    full_name = forms.CharField(max_length=80, required=False, label="Name")
    email = forms.EmailField(label="Email address")
    password = forms.CharField(widget=forms.PasswordInput, label="Password")
    password_confirm = forms.CharField(widget=forms.PasswordInput, label="Confirm password")

    def clean_email(self) -> str:
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists. Try signing in.")
        return email

    def clean(self):
        cleaned = super().clean()
        pw = cleaned.get("password") or ""
        pw2 = cleaned.get("password_confirm") or ""
        if pw and pw2 and pw != pw2:
            self.add_error("password_confirm", "Passwords do not match.")
        if pw:
            try:
                validate_password(pw)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        return cleaned

    def create_user(self):
        email = self.cleaned_data["email"]
        full_name = (self.cleaned_data.get("full_name") or "").strip()
        parts = full_name.split(" ", 1)
        user = User(
            username=_unique_username_from_email(email),
            email=email,
            first_name=parts[0] if parts else "",
            last_name=parts[1] if len(parts) > 1 else "",
            email_verified=False,
        )
        user.set_password(self.cleaned_data["password"])
        user.save()
        return user


class EmailLoginForm(forms.Form):
    identifier = forms.CharField(label="Email address or username")
    password = forms.CharField(widget=forms.PasswordInput, label="Password")

    def __init__(self, *args, request=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.request = request
        self.user = None

    def clean(self):
        cleaned = super().clean()
        identifier = (cleaned.get("identifier") or "").strip()
        password = cleaned.get("password") or ""
        if not identifier or not password:
            return cleaned

        lookup_user = (
            User.objects.filter(email__iexact=identifier).first()
            or User.objects.filter(username__iexact=identifier).first()
        )
        if not lookup_user:
            raise forms.ValidationError("Invalid email/username or password.")

        authed = authenticate(self.request, username=lookup_user.username, password=password)
        if authed is None:
            raise forms.ValidationError("Invalid email/username or password.")

        if not authed.email_verified and not authed.is_superuser:
            self.user = authed
            raise forms.ValidationError(
                "Please verify your email address before signing in. Check your inbox or resend the link below."
            )

        self.user = authed
        return cleaned
