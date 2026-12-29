from datetime import date

from django import template

register = template.Library()


@register.filter
def add_class(field, css: str):
    """Form alanını verilen sınıflarla çizer; hatalıysa hata sınıfını da ekler."""
    classes = css + (" input-error" if field.errors else "")
    attrs = {"class": classes}
    if field.errors:
        attrs["aria-invalid"] = "true"
        attrs["aria-describedby"] = f"{field.auto_id}_error"
    return field.as_widget(attrs=attrs)


@register.filter
def tl(kurus):
    """Kuruş → '1.234,56 ₺'. Boş değer için tire."""
    if kurus is None or kurus == "":
        return "—"
    from domain.money import format_try

    return format_try(int(kurus))


@register.filter
def tl_plain(kurus):
    from domain.money import format_try

    return "" if kurus is None else format_try(int(kurus), symbol=False)


@register.filter
def quantity(value):
    """Decimal('1234.500') → '1.234,5'; boş değer için tire."""
    from domain.heating import format_quantity

    return format_quantity(value) if value is not None else "—"


@register.filter
def tr_date(value):
    return value.strftime("%d.%m.%Y") if value else "—"


MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


@register.filter
def period(value):
    """date(2026, 11, 1) → 'Kasım 2026'."""
    return f"{MONTHS[value.month - 1]} {value.year}" if value else "—"


@register.simple_tag(takes_context=True)
def site_can(context, perm):
    from apps.tenancy.permissions import has_perm

    site = context.get("site")
    return has_perm(context["request"], perm, site.pk if site else None)


@register.filter
def absval(value):
    return abs(value) if value is not None else value


# Site menüsü: (etiket, simge, [(sekme etiketi, url adı, yetki, etkin sayılan görünümler)])
# Tek sekmeli maddede sekme çubuğu çizilmez. Madde, kullanıcının görebildiği ilk sekmeyi açar.
# Etkin görünüm ":" ya da "_" ile bitiyorsa onunla başlayan bütün görünümler sayılır.
SITE_MENU = [
    ("Özet", "home", [("Özet", "tenancy:site_detail", "site.view", ("tenancy:site_detail",))]),
    (
        "Daireler",
        "door",
        [
            (
                "Daireler",
                "property:unit_list",
                "site.view",
                ("property:unit_", "people:occupancy_", "billing:agreement_", "reports:unit_statement"),
            ),
            ("Bloklar", "property:block_list", "site.view", ("property:block_",)),
            ("Kişiler", "people:person_list", "people.view", ("people:person_",)),
        ],
    ),
    ("Borçlandırma", "receipt", [("Borçlandırma", "billing:batch_list", "finance.view", ("billing:batch_",))]),
    ("Tahsilat", "cash", [("Tahsilat", "payments:payment_list", "finance.view", ("payments:", "bank:"))]),
    ("Borçlular", "alert", [("Borçlular", "reports:debtors", "finance.view", ("reports:debtors",))]),
    (
        "Giderler",
        "out",
        [
            ("Ödenenler", "expenses:expense_list", "finance.view", ("expenses:expense_",)),
            ("Ödenecek faturalar", "expenses:bill_list", "finance.view", ("expenses:bill_",)),
        ],
    ),
    ("Yakıt", "flame", [("Yakıt", "heating:season", "finance.view", ("heating:",))]),
    (
        "Kasa ve banka",
        "bank",
        [("Kasa ve banka", "expenses:cash_bank", "finance.view", ("expenses:cash_bank", "ledger:account_detail"))],
    ),
    (
        "Raporlar",
        "chart",
        [("Raporlar", "reports:index", "finance.view", ("reports:", "ledger:trial_balance", "ledger:journal"))],
    ),
    (
        "Ayarlar",
        "gear",
        [
            (
                "Aidat tutarları",
                "property:structure",
                "finance.view",
                ("property:structure", "property:unit_type_update"),
            ),
            ("Site bilgileri", "tenancy:site_update", "site.update", ("tenancy:site_update",)),
            ("Sakin ekranı", "residents_panel:portal_settings", "site.update", ("residents_panel:",)),
            ("Excel'den kurulum", "imports:setup_home", "setup.manage", ("imports:",)),
            ("Muhasebe", "ledger:settings", "finance.view", ("ledger:settings", "billing:charge_type_")),
        ],
    ),
]

# Telefonda alt çubukta görünenler
SITE_TABBAR = ["Özet", "Daireler", "Tahsilat", "Borçlular"]


def _match(view_name: str, patterns) -> int:
    """Görünümü en iyi anlatan kalıbın uzunluğu; 0 = eşleşme yok. "reports:debtors", "reports:"dan önce gelir."""
    return max(
        (len(p) for p in patterns if view_name == p or (p.endswith(("_", ":")) and view_name.startswith(p))), default=0
    )


@register.simple_tag(takes_context=True)
def site_menu(context):
    """Yetkiye göre süzülmüş menü; her maddede label, icon, url, active, at_top, tabbar ve tabs vardır."""
    from django.urls import reverse

    from apps.tenancy.permissions import has_perm

    request, site = context["request"], context.get("site")
    if site is None:
        return []
    view_name = request.resolver_match.view_name if request.resolver_match else ""
    menu = []
    for label, icon, tabs in SITE_MENU:
        visible = [
            {"label": tab, "url": reverse(name, args=[site.pk]), "match": _match(view_name, patterns)}
            for tab, name, perm, patterns in tabs
            if has_perm(request, perm, site.pk)
        ]
        if visible:
            menu.append(
                {
                    "label": label,
                    "icon": icon,
                    "url": visible[0]["url"],
                    "match": max(t["match"] for t in visible),
                    "tabbar": label in SITE_TABBAR,
                    "tabs": visible if len(visible) > 1 else [],
                }
            )
    best = max((m["match"] for m in menu), default=0)
    for item in menu:
        item["active"] = bool(best) and item["match"] == best
        for tab in item["tabs"]:
            tab["active"] = item["active"] and tab["match"] == best
        # Ayrıntı sayfasında sekme yerine geri bağlantısı çizilir.
        item["at_top"] = request.path in {item["url"], *(t["url"] for t in item["tabs"])}
    return menu


# İşlem geçmişinde gösterilen alanlar: anahtar → (etiket, tür). Burada olmayan alanlar (iç kayıt numaraları) yazılmaz.
AUDIT_FIELDS = {
    "makbuz": ("Makbuz", ""),
    "name": ("Ad", ""),
    "ad": ("Ad", ""),
    "no": ("Daire", ""),
    "blok": ("Blok", ""),
    "ilk": ("İlk no", ""),
    "son": ("Son no", ""),
    "donem": ("Ay", "month"),
    "tutar": ("Tutar", "money"),
    "toplam": ("Toplam", "money"),
    "aidat": ("Aidat", "money"),
    "avans": ("Fazla ödeme", "money"),
    "fark": ("Fark", "money"),
    "daire": ("Daire sayısı", ""),
    "kalem": ("Gider kalemi", ""),
    "hesap": ("Hesap", ""),
    "cikan": ("Çıkan hesap", ""),
    "giren": ("Giren hesap", ""),
    "tarih": ("Tarih", "date"),
    "baslangic": ("Başlangıç", "date"),
    "bitis": ("Bitiş", "date"),
    "satir": ("Satır", ""),
    "dosya": ("Dosya", ""),
    "telefon": ("Telefon", ""),
    "site": ("Site", ""),
    "yetki": ("Yetki", ""),
    "neden": ("Neden", ""),
}


@register.filter
def audit_text(changes) -> str:
    """İşlem ayrıntısını okunur metne çevirir: {"tutar": 173000} → "Tutar: 1.730,00 ₺"."""
    parts = []
    for key, value in (changes or {}).items():
        label, kind = AUDIT_FIELDS.get(key, (None, ""))
        if label is None or value in (None, "", 0) or isinstance(value, (dict, list)):
            continue
        try:
            if kind == "money":
                value = tl(value)
            elif kind:
                day = date.fromisoformat(str(value))
                value = period(day) if kind == "month" else tr_date(day)
        except (TypeError, ValueError):
            pass  # eski ya da beklenmedik değer olduğu gibi gösterilir
        parts.append(f"{label}: {value}")
    return " · ".join(parts)


@register.simple_tag
def static_v(path: str) -> str:
    """Statik dosya adresi + değişince değişen sürüm (?v=…); tarayıcı eski CSS'i önbellekten kullanmasın."""
    import os

    from django.contrib.staticfiles import finders
    from django.templatetags.static import static

    url = static(path)
    found = finders.find(path)
    if not found:
        return url
    return f"{url}?v={int(os.stat(found).st_mtime)}"


@register.simple_tag
def sort_th(listing, name: str, label: str, css: str = ""):
    """Tıklanınca sıralayan tablo başlığı; yön hem okla hem `aria-sort` ile belirtilir."""
    from django.utils.html import format_html

    url, state = listing.sort_state(name)
    arrow = {"ascending": "↑", "descending": "↓"}.get(state, "")
    return format_html(
        '<th class="{}" aria-sort="{}"><a class="inline-flex gap-1 hover:text-ink" href="{}">{}'
        '<span aria-hidden="true">{}</span></a></th>',
        css,
        state,
        url,
        label,
        arrow,
    )
