from django import forms
from django.contrib.auth.forms import SetPasswordForm as DjangoSetPasswordForm

from .models import Role, Site


class SiteForm(forms.ModelForm):
    class Meta:
        model = Site
        fields = ["name", "city", "district", "address"]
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
        self.fields["new_password2"].label = "Şifre (tekrar)"
        self.fields["new_password2"].help_text = ""
