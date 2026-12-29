"""Banka ekstresi: sütunları bulma, satırları okuma ve gelen paranın hangi daireden geldiğini tahmin etme.

Tahmin yalnızca öneridir; "kesin" sayılması için bütün ipuçları (daire no, ad, bilinen gönderen) aynı tek daireyi
göstermelidir. Çelişki ya da belirsizlik varsa karar kullanıcıya kalır.
"""

from __future__ import annotations

import re
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache

from .cells import MONTHS_TR, fold, parse_date, parse_number

# --- sütunlar ---------------------------------------------------------------------------------

HEADERS: dict[str, tuple[str, ...]] = {
    "day": ("islem tarihi", "tarih", "tarih saat", "tarih/saat", "islem tarihi/saati", "islem zamani", "valor"),
    "text": ("aciklama", "islem aciklamasi", "aciklamalar", "detay", "islem detayi", "islem"),
    "sender": ("gonderen", "gonderen adi", "gonderen ad soyad", "karsi hesap adi", "karsi taraf", "gonderen/alici"),
    "amount": ("tutar", "islem tutari", "miktar", "hareket tutari"),
    "credit": ("alacak", "alacak tutari", "giren", "gelen", "yatan", "alacak (+)"),
    "debit": ("borc", "borc tutari", "cikan", "giden", "cekilen", "borc (-)"),
    "sign": ("b/a", "borc/alacak", "a/b", "+/-", "yon"),
    "balance": ("bakiye", "son bakiye", "kalan bakiye", "guncel bakiye", "kullanilabilir bakiye"),
    "reference": ("dekont no", "dekont", "fis no", "referans", "referans no", "islem no", "fis/dekont no"),
}
LABELS = {
    "day": "Tarih",
    "text": "Açıklama",
    "amount": "Tutar (gelen +, giden −)",
    "credit": "Gelen",
    "debit": "Giden",
    "balance": "Bakiye",
    "sender": "Gönderen",
    "reference": "Dekont no",
    "sign": "Borç/alacak işareti",
}
SEARCH_ROWS = 40
_UNIT_SUFFIX = re.compile(r"\s*\(?\b(?:tl|try)\b\)?$")

Columns = Mapping[str, int]


def complete(columns: Columns) -> bool:
    return {"day", "text"} <= columns.keys() and bool({"amount", "credit"} & columns.keys())


def find_columns(grid: Sequence[Sequence[object]]) -> dict[str, int] | None:
    """Başlık satırını arar; tarih, açıklama ve tutar sütunu bulunan ilk satır kazanır."""
    for row in grid[:SEARCH_ROWS]:
        names = [_UNIT_SUFFIX.sub("", fold(v)).strip() if isinstance(v, str) else "" for v in row]
        found = {}
        for key, accepted in HEADERS.items():
            for name in accepted:
                if name in names and names.index(name) not in found.values():
                    found[key] = names.index(name)
                    break
        if complete(found):
            return found
    return None


# --- satırlar ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Movement:
    day: date
    amount: int  # kuruş; gelen artı, giden eksi
    text: str
    reference: str = ""
    balance: int | None = None


@dataclass
class Statement:
    movements: list[Movement] = field(default_factory=list)
    skipped: list[int] = field(default_factory=list)  # tutarı olup okunamayan satırlar (1 tabanlı)
    closing: Movement | None = None  # bakiyesi bilinen en son hareket
    broken_balance: bool = False  # bakiyeler tutarlarla zincir oluşturmuyor


def read_amount(value: object) -> int | None:
    """Hücreyi kuruşa çevirir: 1250.5, '1.250,50 TL', '-1.250,50', '1.250,50-', '(1.250,50)'."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float | Decimal):
        number = Decimal(str(value))
        if not number.is_finite():
            return None
    else:
        text = re.sub(r"₺|\b(?:tl|try)\b|\s", "", str(value).lower()).replace("−", "-")
        m = re.fullmatch(r"([+-]?)(\(?)([0-9.,]+)(\)?)([+-]?)", text)
        parsed = parse_number(m[3]) if m else None
        if parsed is None:
            return None
        negative = m[1] == "-" or m[5] == "-" or bool(m[2] and m[4])
        number = -parsed[0] if negative else parsed[0]
    return int((number * 100).to_integral_value(ROUND_HALF_UP))


def read_day(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    m = re.match(r"\s*(\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})|\d{4}-\d{1,2}-\d{1,2})(?!\d)", str(value or ""))
    return parse_date(m[1]) if m else None


def _plain(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value if value is not None else "").split())


def read_statement(grid: Sequence[Sequence[object]], columns: Columns) -> Statement:
    """Tarihi ve tutarı olan her satır bir harekettir; başlık, ara toplam ve boş satırlar kendiliğinden elenir."""
    out = Statement()

    def cell(row, key):
        index = columns.get(key)
        return row[index] if index is not None and index < len(row) else None

    for number, row in enumerate(grid, 1):
        day = read_day(cell(row, "day"))
        if "amount" in columns:
            amount = read_amount(cell(row, "amount"))
            sign = fold(cell(row, "sign"))
            if amount and sign in ("b", "borc", "-"):
                amount = -abs(amount)
        else:
            credit, debit = read_amount(cell(row, "credit")), read_amount(cell(row, "debit"))
            amount = None if credit is None and debit is None else abs(credit or 0) - abs(debit or 0)
        if day is None or not amount:
            if day is not None or (amount and _plain(cell(row, "day"))):
                raw = [cell(row, k) for k in ("amount", "credit", "debit")]
                if day is None or any(_plain(v) and read_amount(v) is None for v in raw):
                    out.skipped.append(number)
            continue
        text = " ".join(filter(None, (_plain(cell(row, "sender")), _plain(cell(row, "text")))))
        out.movements.append(
            Movement(day, amount, text, _plain(cell(row, "reference")), read_amount(cell(row, "balance")))
        )
    _check_balances(out)
    return out


def _check_balances(out: Statement) -> None:
    """Dosya eskiden yeniye ya da tersine sıralı olabilir; sırayı bakiyeler, yoksa tarihler söyler."""
    rows = out.movements
    if not rows or any(m.balance is None for m in rows):
        return
    pairs = list(zip(rows, rows[1:], strict=False))
    rising = all(b.balance == a.balance + b.amount for a, b in pairs)
    falling = all(a.balance == b.balance + a.amount for a, b in pairs)
    out.broken_balance = not (rising or falling)
    newest_first = falling and not rising if rising or falling else rows[0].day > rows[-1].day
    out.closing = rows[0] if newest_first else rows[-1]


# --- açıklamadan daire ------------------------------------------------------------------------

_NOISE = re.compile(
    r"\btr\d{2}[\d ]{10,30}|"  # IBAN
    r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}:\d{2}(?::\d{2})?\b|"  # tarih, saat
    r"\b\d[\d.]*(?:,\d+)?\s*(?:tl|try|₺)|"  # tutar
    r"\b(?:19|20)\d{2}\b|\d{5,}"  # yıl, sorgu ve hesap numaraları
)
_UNIT_WORDS = {"daire", "dai", "dno", "d", "kapi"}
_FILLER = {"no", "numara", "nolu"}


@lru_cache(maxsize=20_000)
def tokens(text: str) -> tuple[str, ...]:
    """Harf ve rakam öbekleri: 'A-12', 'A12', 'a blok no:12' içindeki harf ve sayılar ayrı ayrı."""
    found = re.findall(r"[a-z]+|\d+", _NOISE.sub(" ", fold(text)))
    return tuple(t.lstrip("0") or "0" if t.isdigit() else t for t in found)


@dataclass(frozen=True)
class UnitInfo:
    id: Hashable
    block: str
    number: str
    people: tuple[tuple[str, str], ...] = ()  # (ad, soyad)
    open_amounts: tuple[int, ...] = ()  # açık borçların kalanları, eskiden yeniye


def _mentions(words: Sequence[str], units: Sequence[UnitInfo]) -> tuple[set, set]:
    """(blok ve numarasıyla geçen daireler, yalnızca "daire 12" diye geçen numaraya uyan daireler)."""
    full, by_number = set(), set()
    compact = tuple(w for w in words if w not in _FILLER)
    for unit in units:
        block = tuple(w for w in tokens(unit.block) if w not in ("blok", "blogu"))
        number = tokens(unit.number)
        if not number:
            continue
        for i in range(len(compact) - len(number) + 1):
            if compact[i : i + len(number)] != number:
                continue
            before = compact[:i]
            said_unit = bool(before) and before[-1] in _UNIT_WORDS
            rest = before[:-1] if said_unit else before
            said_block = bool(rest) and rest[-1] in ("blok", "blogu")
            rest = rest[:-1] if said_block else rest
            if block and rest[-len(block) :] == block:
                # Adı yalnızca rakam olan blok, "blok" yazılmadıkça rastgele iki sayıdan ayırt edilemez.
                if said_block or not all(w.isdigit() for w in block):
                    full.add(unit.id)
            elif block == ("d",) and before[-1:] == ("d",) and not said_block:
                full.add(unit.id)  # "D 5": D blok 5 mi, daire 5 mi? Aşağıdaki sayı eşleşmesi belirsizliği korur
                by_number.add(unit.id)
            if said_unit and not said_block:
                by_number.add(unit.id)
    if by_number and full:
        # "D 5" hem blok hem "daire" okunabiliyorsa iki yorum da aday kalır.
        ambiguous = {u.id for u in units if fold(u.block).split()[:1] == ["d"]} & full
        return (full | by_number if ambiguous else full), set()
    return full, by_number


def _named(words: set[str], units: Sequence[UnitInfo]) -> set:
    found = set()
    for unit in units:
        for first, last in unit.people:
            given = [w for w in tokens(first) if w.isalpha() and len(w) > 1]
            family = [w for w in tokens(last) if w.isalpha() and len(w) > 1]
            if given and family and given[0] in words and set(family) <= words:
                found.add(unit.id)
    return found


def fits(amount: int, open_amounts: Sequence[int]) -> bool:
    """Tutar tek bir borca ya da en eski borçların toplamına kuruşu kuruşuna uyuyor mu?"""
    running, sums = 0, set(open_amounts)
    for item in open_amounts:
        running += item
        sums.add(running)
    return amount in sums


@dataclass(frozen=True)
class Guess:
    unit: Hashable | None
    sure: bool
    reason: str
    candidates: frozenset = frozenset()


def guess_unit(text: str, amount: int, units: Sequence[UnitInfo], known: Iterable[Hashable] = ()) -> Guess:
    """`known`: bu gönderenin daha önce onaylanan daireleri."""
    words = tokens(text)
    by_id = {u.id: u for u in units}
    full, by_number = _mentions(words, units)
    signals = [
        ("daire no", full or by_number),
        ("ad", _named(set(words), units)),
        ("bilinen gönderen", {k for k in known if k in by_id}),
    ]
    signals = [(name, found) for name, found in signals if found]
    if not signals:
        fitting = [u.id for u in units if fits(amount, u.open_amounts)]
        if len(fitting) == 1:
            return Guess(fitting[0], False, "tutar yalnızca bu dairenin borcuna uyuyor")
        return Guess(None, False, "açıklamada daire ya da tanıdık ad yok")
    everyone = frozenset().union(*(found for _, found in signals))
    common = set.intersection(*(set(found) for _, found in signals))
    names = " ve ".join(name for name, _ in signals)
    if not common:
        first = signals[0][1]
        return Guess(
            next(iter(first)) if len(first) == 1 else None, False, f"{names} farklı daireleri gösteriyor", everyone
        )
    if len(common) > 1:
        fitting = [pk for pk in common if fits(amount, by_id[pk].open_amounts)]
        one = fitting[0] if len(fitting) == 1 else None
        return Guess(one, False, f"{names} birden çok daireye uyuyor", frozenset(common))
    unit = common.pop()
    total = sum(by_id[unit].open_amounts)
    if amount > total:
        over = "açık borcu yok, tamamı fazla ödeme olur" if not total else "borcundan fazla, artanı fazla ödeme olur"
        return Guess(unit, False, f"{names} uyuyor; {over}", frozenset([unit]))
    exact = " ve tutar" if fits(amount, by_id[unit].open_amounts) else ""
    return Guess(unit, True, f"{names}{exact} uyuyor", frozenset([unit]))


# --- bilinen gönderen -------------------------------------------------------------------------

_COMMON = {
    *(fold(m) for m in MONTHS_TR),
    *"""gelen giden eft fast havale havalesi para transfer transferi aidat aidati aidatlari yakit yakiti dogalgaz
    isinma odeme odemesi odendi borc borcu ay ayi yili daire dai blok blogu no nolu kapi tl try hesap hesaba hesabi
    hesaptan internet mobil sube subesi bankacilik bankaciligi banka bankasi as ve ile icin tarafindan gonderen
    gonderilen alici aciklama aciklamasi sorgu ref referans tr iban site sitesi apartman apartmani yonetim yonetimi
    islem islemi cep atm diger bireysel ziraat garanti bbva isbank isbankasi akbank yapi kredi vakifbank halkbank qnb
    finansbank denizbank teb ing kuveyt turk enpara papara sekerbank albaraka katilim vakif emlak odeabank
    fibabanka anadolubank hsbc turkiye cumhuriyeti""".split(),
}
MAX_SENDER_WORDS = 5


def sender_key(text: str, ignore: str = "") -> str:
    """Açıklamadan geriye kalan ad sözcükleri ('ayse ornek'); ada benzemiyorsa boş. `ignore`: sitenin adı."""
    drop = _COMMON | set(re.findall(r"[a-z]+", fold(ignore)))
    words = {w for w in tokens(text) if w.isalpha() and len(w) > 1 and w not in drop}
    return " ".join(sorted(words)) if 2 <= len(words) <= MAX_SENDER_WORDS else ""
