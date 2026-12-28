"""Bekleyen banka satırlarını gruplar: hazır, kullanıcı seçecek, zaten girilmiş, girilmemiş giden para."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db.models import Exists, OuterRef
from django.utils import timezone

from apps.billing.services import open_charges
from apps.ledger import services as ledger
from apps.ledger.models import JournalEntry, JournalLine
from apps.payments.models import Payment
from apps.people.models import Occupancy
from apps.property.models import Unit
from domain.statement import Guess, UnitInfo, fits, guess_unit, sender_key

from .models import SenderRule, StatementLine, StatementUpload

NEAR_DAYS = 3  # elle girilen kayıt bankadaki günden biraz farklı olabilir
FAR = timedelta(days=NEAR_DAYS)


@dataclass
class Row:
    line: StatementLine
    unit: Unit | None = None  # öneri
    reason: str = ""
    entry: JournalEntry | None = None  # karşılığı olan ya da olabilecek defter kaydı
    payer: object = None
    known: bool = False  # açıklama zaten bir daireyi gösteriyor; gönderen öğrenilmez
    locked: bool = False


@dataclass
class Review:
    ready: list[Row] = field(default_factory=list)
    choose: list[Row] = field(default_factory=list)
    recorded: list[Row] = field(default_factory=list)
    outgoing: list[Row] = field(default_factory=list)  # giden ve platformda karşılığı olmayan

    @property
    def empty(self) -> bool:
        return not (self.ready or self.choose or self.recorded or self.outgoing)

    @property
    def ready_total(self) -> int:
        return sum(r.line.amount for r in self.ready)


class _Entries:
    """Bankaya işlenmiş, iptal edilmemiş ve başka satıra bağlanmamış defter kayıtları; her biri bir kez kullanılır."""

    def __init__(self, account, lines: list[StatementLine]):
        self.free: dict[int, list[JournalLine]] = defaultdict(list)
        if not lines:
            return
        used = StatementLine.objects.filter(account=account, entry__isnull=False).values("entry_id")
        # Tahsilat iptali ters kayıt bağı kullanmaz; iptal edilen tahsilat ve iptali bankada karşılık sayılmaz.
        cancelled = Payment.objects.filter(
            site=account.site, status=Payment.Status.CANCELLED, cancel_entry__isnull=False
        )
        found = (
            JournalLine.objects.filter(
                account=account,
                entry__date__gte=min(ln.day for ln in lines) - FAR,
                entry__date__lte=max(ln.day for ln in lines) + FAR,
                entry__reverses__isnull=True,
                entry__reversed_by__isnull=True,
            )
            .exclude(entry__in=used)
            .exclude(entry__in=cancelled.values("entry"))
            .exclude(entry__in=cancelled.values("cancel_entry"))
            .select_related("entry", "unit__block")
            .order_by("entry__date", "entry_id")
        )
        for ln in found:
            self.free[ln.debit - ln.credit].append(ln)

    def take(self, line: StatementLine, accept, days: int = NEAR_DAYS) -> JournalEntry | None:
        near = [ln for ln in self.free[line.amount] if abs((ln.entry.date - line.day).days) <= days and accept(ln)]
        if not near:
            return None
        best = min(near, key=lambda ln: (abs((ln.entry.date - line.day).days), ln.entry_id))
        self.free[line.amount].remove(best)
        return best.entry


class _Matcher:
    def __init__(self, site, lines: list[StatementLine]):
        self.site = site
        self.units = {u.pk: u for u in Unit.objects.filter(site=site, is_archived=False).select_related("block")}
        self.debts: dict[int, list[int]] = defaultdict(list)
        for charge in sorted(open_charges(site=site), key=lambda c: (c.due_date, c.charge_type.priority, c.pk)):
            self.debts[charge.unit_id].append(charge.remaining)
        self.stays = list(Occupancy.objects.filter(unit__in=self.units).select_related("person"))
        self.rules: dict[str, set[int]] = defaultdict(set)
        ended = {}
        for stay in self.stays:
            if stay.end_date:
                ended[stay.unit_id] = max(stay.end_date, ended.get(stay.unit_id, stay.end_date))
        for rule in SenderRule.objects.filter(site=site):
            # Kural öğrenildikten sonra dairede oturan değiştiyse eski gönderene güvenilmez.
            if rule.unit_id not in ended or ended[rule.unit_id] < timezone.localdate(rule.created_at):
                self.rules[rule.words].add(rule.unit_id)
        self.similar = set(
            Payment.objects.filter(
                site=site, status=Payment.Status.VALID, date__in={ln.day for ln in lines}
            ).values_list("unit_id", "amount", "date")
        )

    def living(self, day: date) -> dict[int, list]:
        out = defaultdict(list)
        for stay in self.stays:
            if stay.is_active_on(day) and not stay.person.is_anonymized:
                out[stay.unit_id].append(stay.person)
        return out

    def guess(self, line: StatementLine) -> Guess:
        people = self.living(line.day)
        infos = [
            UnitInfo(
                pk,
                unit.block.name if unit.block else "",
                unit.number,
                tuple((p.first_name, p.last_name) for p in people[pk]),
                tuple(self.debts[pk]),
            )
            for pk, unit in self.units.items()
        ]
        key = sender_key(line.text, self.site.name)
        return guess_unit(line.text, line.amount, infos, self.rules.get(key, ()) if key else ())

    def payer(self, line: StatementLine, unit_id: int):
        """Adı açıklamada geçen sakin; belirsizse boş."""
        found = [
            p
            for p in self.living(line.day)[unit_id]
            if guess_unit(line.text, 1, [UnitInfo(1, "", "", ((p.first_name, p.last_name),))]).unit
        ]
        return found[0] if len(found) == 1 else None

    def spend(self, unit_id: int, amount: int) -> None:
        """Aynı dairenin sonraki satırı, bu ödemeden kalan borca göre değerlendirilir."""
        debts = self.debts[unit_id]
        if amount in debts and not fits(amount, debts[:1]):
            debts.remove(amount)
            return
        while debts and amount:
            step = min(amount, debts[0])
            amount -= step
            debts[0] -= step
            if not debts[0]:
                debts.pop(0)


def build_review(site, account) -> Review:
    lines = list(StatementLine.objects.filter(site=site, account=account, status="open").order_by("day", "id"))
    out = Review()
    if not lines:
        return out
    entries, matcher = _Entries(account, lines), _Matcher(site, lines)
    until = ledger.locked_until(site)
    rows = []
    for line in lines:
        row = Row(line, locked=bool(until and line.day <= until))
        rows.append((row, matcher.guess(line) if line.amount > 0 else None))

    # Önce dairesi belli olan kayıtlar eşlenir; belirsizler kalan kayıtlara bakar.
    for row, guess in rows:
        if row.line.manual:
            continue
        if guess is None:
            row.entry = entries.take(row.line, lambda ln: True)
        elif guess.candidates:
            row.entry = entries.take(row.line, lambda ln, g=guess: ln.unit_id in g.candidates)
        if row.entry:
            out.recorded.append(row)
    for row, guess in rows:
        line = row.line
        if row.entry:
            continue
        if guess is None:
            out.outgoing.append(row)
            continue
        row.unit, row.reason = matcher.units.get(guess.unit), guess.reason
        row.known = bool(guess.candidates)
        row.payer = matcher.payer(line, row.unit.pk) if row.unit else None
        twin = row.unit and (row.unit.pk, line.amount, line.day) in matcher.similar
        if twin:
            row.reason = "bu daireye aynı gün aynı tutarda bir tahsilat zaten var"
        if guess.sure and not twin and not line.manual and not row.locked:
            matcher.spend(row.unit.pk, line.amount)
            out.ready.append(row)
        else:
            row.entry = entries.take(line, lambda ln: True, days=NEAR_DAYS if line.manual else 0)
            out.choose.append(row)
    return out


@dataclass(frozen=True)
class BalanceCheck:
    day: date
    bank: int
    platform: int
    waiting: int  # o güne kadarki bekleyen satırların toplamı

    @property
    def difference(self) -> int:
        return self.bank - self.platform

    @property
    def unexplained(self) -> int:
        """Bekleyen satırlar da yazılınca geriye kalacak fark."""
        return self.difference - self.waiting


def balance_check(site, account, review: Review) -> BalanceCheck | None:
    """En son güne ait ekstre bakiyesi, platformdaki banka bakiyesiyle."""
    last = (
        StatementUpload.objects.filter(site=site, account=account, closing_balance__isnull=False)
        .order_by("-closing_day", "-created_at")
        .first()
    )
    if last is None:
        return None
    waiting = sum(
        r.line.amount for r in (*review.ready, *review.choose, *review.outgoing) if r.line.day <= last.closing_day
    )
    platform = ledger.balance(account, until=last.closing_day)
    return BalanceCheck(last.closing_day, last.closing_balance, platform, waiting)


def recent_lines(site, account, limit: int = 20) -> list[StatementLine]:
    """Son işlenenler; tahsilatı sonradan iptal edilenler (`undone`) kaybolmasın diye en üsttedir."""
    cancelled = Payment.objects.filter(entry=OuterRef("entry"), status=Payment.Status.CANCELLED)
    return list(
        StatementLine.objects.filter(site=site, account=account)
        .exclude(status="open")
        .annotate(undone=Exists(cancelled))
        .select_related("entry")
        .order_by("-undone", "-settled_at", "-id")[:limit]
    )
