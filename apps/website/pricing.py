"""Paketler ve fiyat hesabı. Fiyat yalnızca burada değişir; sayfalar ve hesaplayıcı buradan okur.

Tutarlar kuruştur ve KDV dahildir. Bütün paketlerde bütün özellikler açıktır; fark yalnızca büyüklüktür.
"""

from dataclasses import dataclass

TRIAL_DAYS = 30
YEARLY_MONTHS = 10  # yıllık ödemede 12 ay kullanılır, 10 ay ödenir


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    audience: str
    per_unit: int = 0  # daire başına aylık
    minimum: int = 0  # aylık en az tutar; per_unit 0 ise sabit tutar

    def monthly(self, units: int) -> int:
        return max(self.per_unit * units, self.minimum)


APARTMENT_MAX = 30
APARTMENT = Plan("apartman", "Apartman", "Kendi binasını yöneten kişi için", minimum=299_00)
SITE = Plan("site", "Site", "31 daire ve üstü, tek site için", per_unit=12_00)
COMPANY = Plan("firma", "Yönetim firması", "Birden çok siteyi yöneten ekip için", per_unit=9_00, minimum=1_490_00)
PLANS = (APARTMENT, SITE, COMPANY)


def quote(units: int, *, company: bool = False) -> tuple[Plan, int]:
    """Daire sayısına uyan paket ve aylık tutarı."""
    plan = COMPANY if company else APARTMENT if units <= APARTMENT_MAX else SITE
    return plan, plan.monthly(units)


def lira(kurus: int) -> str:
    """1.490 ₺; kuruş varsa 12,50 ₺."""
    whole, rest = divmod(kurus, 100)
    text = f"{whole:,}".replace(",", ".")
    return f"{text},{rest:02d} ₺" if rest else f"{text} ₺"


def calculator() -> dict:
    """Paketler sayfasındaki hesaplayıcının tarayıcıya giden verisi."""
    return {
        "apartmentMax": APARTMENT_MAX,
        "yearlyMonths": YEARLY_MONTHS,
        "plans": {p.key: {"name": p.name, "perUnit": p.per_unit, "minimum": p.minimum} for p in PLANS},
    }
