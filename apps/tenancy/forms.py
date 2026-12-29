from django import forms
from django.contrib.auth.forms import SetPasswordForm as DjangoSetPasswordForm

from apps.accounts.forms import PASSWORD_HELP

from .models import Organization, Role, Site


class SiteForm(forms.ModelForm):
    class Meta:
        model = Site
        fields = ["name", "city", "district", "address"]
        labels = {"city": "İl", "district": "İlçe"}
        widgets = {"address": forms.Textarea(attrs={"rows": 3})}

    def clean_name(self) -> str:
        name = " ".join(self.cleaned_data["name"].split())
        qs = Site.objects.filter(name__iexact=name)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("Bu adla bir siteniz zaten var.")
        return name


# Davet ve yetki ekranında rolün altında görünen kısa açıklama.
ROLE_HELP = {
    Role.ORG_ADMIN: "Her şeyi yapar: site açar, kullanıcı ekler, bütün siteleri yönetir.",
    Role.SITE_ADMIN: "Sitenin günlük işleri: daireler, kişiler, borçlandırma, tahsilat, gider.",
    Role.ACCOUNTANT: "Borçlandırma, tahsilat, gider ve raporlar. Daire ve kişi bilgisini değiştiremez.",
    Role.AUDITOR: "Hesapları ve raporları yalnızca görür, hiçbir şeyi değiştiremez.",
    Role.FIELD_STAFF: "Kapıcı, teknik personel: daire ve kişi listesini görür, para bilgisi görmez.",
}


class MemberForm(forms.Form):
    role = forms.ChoiceField(label="Yetki", choices=Role.choices, widget=forms.RadioSelect)
    site = forms.ModelChoiceField(
        Site.unscoped.none(), label="Hangi sitede", required=False, empty_label="Bütün siteler"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["site"].queryset = Site.objects.all()
        self.fields["site"].hide_optional = True

    @property
    def role_options(self) -> list[dict]:
        return [
            {"value": value, "label": label, "help": ROLE_HELP[value], "checked": self["role"].value() == value}
            for value, label in Role.choices
        ]


class InviteForm(MemberForm):
    full_name = forms.CharField(label="Ad soyad", max_length=150)
    email = forms.EmailField(label="E-posta", help_text="Bu adresle giriş yapacak.")


class JoinForm(DjangoSetPasswordForm):
    """Davetle gelen yeni kullanıcının hesabı."""

    full_name = forms.CharField(label="Ad soyad", max_length=150)
    field_order = ["full_name", "new_password1", "new_password2"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_password1"].label = "Şifre"
        self.fields["new_password1"].help_text = PASSWORD_HELP
        self.fields["new_password2"].label = "Şifre (tekrar)"
        self.fields["new_password2"].help_text = ""


ORG_KINDS = [
    (Organization.Kind.SINGLE_SITE, "Tek site ya da apartman"),
    (Organization.Kind.MANAGEMENT_COMPANY, "Birden çok site yöneten firma"),
]


class SignupEmailForm(forms.Form):
    email = forms.EmailField(
        label="E-posta",
        help_text="Bu adresle giriş yapacaksınız.",
        widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True}),
    )

    def clean_email(self) -> str:
        return self.cleaned_data["email"].lower()


class SignupCodeForm(forms.Form):
    code = forms.CharField(
        label="E-postadaki kod",
        max_length=12,
        widget=forms.TextInput(
            attrs={"autocomplete": "one-time-code", "inputmode": "numeric", "autofocus": True, "placeholder": "123456"}
        ),
    )

    def clean_code(self) -> str:
        return "".join(ch for ch in self.cleaned_data["code"] if ch in "0123456789")


class OrganizationForm(forms.Form):
    """Hesabı olan kullanıcının yeni yönetimi."""

    name = forms.CharField(label="Yönetimin adı", max_length=200, help_text="Örnek: Çınar Apartmanı Yönetimi")
    kind = forms.ChoiceField(label="Ne yönetiyorsunuz?", choices=ORG_KINDS)

    def clean_name(self) -> str:
        return " ".join(self.cleaned_data["name"].split())


class SignupForm(OrganizationForm, JoinForm):
    """Yeni yönetim ve ilk kullanıcısı birlikte."""

    field_order = ["name", "kind", "full_name", "new_password1", "new_password2"]

    def clean_full_name(self) -> str:
        return " ".join(self.cleaned_data["full_name"].split())
