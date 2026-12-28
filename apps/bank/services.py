"""Banka ekstresi: yükleme, tekrar kontrolü, satırları sonuçlandırma. Onaysız hiçbir kayıt yazılmaz."""

from __future__ import annotations

import hashlib
from collections import defaultdict

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.imports.xlsx import SheetError
from apps.ledger import services as ledger
from apps.ledger.models import Account, JournalEntry
from apps.payments import services as payments
from apps.payments.models import Payment
from domain.cells import fold
from domain.statement import Movement, Statement, complete, find_columns, read_day, read_statement, sender_key

from .files import Grid, read_grids
from .models import BankProfile, SenderRule, StatementLine, StatementUpload

Status = StatementLine.Status


class BankError(ValueError):
    pass


def bank_accounts(site):
    return ledger.cash_accounts(site).filter(cash_kind=Account.CashKind.BANK)


# --- yükleme ----------------------------------------------------------------------------------


def _header(grid: Grid, columns: dict[str, int]) -> dict[str, str]:
    """İlk hareketin üstündeki satır, yani başlıklar: aynı biçimdeki sonraki dosyayı tanımak için."""
    day = columns["day"]
    first = next((n for n, row in enumerate(grid) if day < len(row) and read_day(row[day])), 0)
    above = grid[first - 1] if first else []
    return {key: fold(above[index])[:80] if index < len(above) else "" for key, index in columns.items()}


def _readable(grid: Grid, columns: dict[str, int] | None) -> Statement | None:
    if not columns or not complete(columns):
        return None
    statement = read_statement(grid, columns)
    return statement if statement.movements else None


def upload(site, account: Account, *, name: str, data: bytes, user, choose: bool = False) -> StatementUpload:
    """Sütunlar tanınırsa satırları yazar; tanınmazsa (ya da `choose`) tabloyu sütun seçimi için geçici tutar."""
    if account.site_id != site.pk or account.cash_kind != Account.CashKind.BANK:
        raise BankError("Banka hesabı seçin.")
    grids = read_grids(data)
    profile, _ = BankProfile.objects.get_or_create(site=site, account=account)
    if not choose:
        saved = profile.columns
        for grid in grids:
            if saved and _header(grid, saved["map"]) == saved["header"] and _readable(grid, saved["map"]):
                return _store(site, account, name, grid, saved["map"], user)
        for grid in grids:
            columns = find_columns(grid)
            if _readable(grid, columns):
                return _store(site, account, name, grid, columns, user)
    grid = max(grids, key=len)
    return StatementUpload.objects.create(
        site=site,
        account=account,
        status=StatementUpload.Status.COLUMNS,
        file_name=name[:200],
        grid=grid,
        created_by=user,
    )


def choose_columns(item: StatementUpload, columns: dict[str, int], user) -> StatementUpload:
    if not complete(columns):
        raise BankError("Tarih, açıklama ve tutar (ya da gelen) sütunlarını seçin.")
    if _readable(item.grid, columns) is None:
        raise BankError("Seçilen sütunlarda okunabilen tarih ve tutar bulunamadı.")
    with transaction.atomic():
        item = StatementUpload.objects.select_for_update().get(pk=item.pk)
        if item.status != StatementUpload.Status.COLUMNS:
            raise BankError("Bu dosyanın sütunları zaten seçilmiş.")
        header = _header(item.grid, columns)
        BankProfile.objects.filter(account=item.account).update(columns={"map": columns, "header": header})
        return _store(item.site, item.account, item.file_name, item.grid, columns, user, item=item)


def _fingerprints(salt: str, movements: list[Movement]) -> list[str]:
    """Aynı gün, tutar ve açıklamalı hareketler sırayla numaralanır: gerçekten iki kez gelen ödeme iki satırdır."""
    seen: dict[tuple, int] = defaultdict(int)
    out = []
    for m in movements:
        key = (m.day.isoformat(), str(m.amount), fold(m.text), fold(m.reference))
        out.append(hashlib.sha256("\x1f".join((salt, *key, str(seen[key]))).encode()).hexdigest())
        seen[key] += 1
    return out


def _store(site, account, name, grid, columns, user, *, item: StatementUpload | None = None) -> StatementUpload:
    statement = read_statement(grid, columns)
    today = timezone.localdate()
    if any(m.day > today for m in statement.movements):
        raise SheetError("Dosyada bugünden sonraki bir tarih var; tarih sütununu kontrol edin.")
    days = [m.day for m in statement.movements]
    with transaction.atomic():
        ledger.lock_site(site)
        profile = BankProfile.objects.get(account=account)
        item = item or StatementUpload(site=site, account=account, file_name=name[:200], created_by=user)
        item.status, item.grid = StatementUpload.Status.READY, []
        item.first_day, item.last_day, item.line_count = min(days), max(days), len(days)
        if statement.closing:
            item.closing_balance, item.closing_day = statement.closing.balance, statement.closing.day
        item.save()
        prints = _fingerprints(profile.salt, statement.movements)
        known = {ln.fingerprint: ln for ln in StatementLine.objects.filter(account=account, fingerprint__in=prints)}
        for m, mark in zip(statement.movements, prints, strict=True):
            line = known.get(mark)
            if line and line.status == Status.OPEN and not line.text:  # yeniden açılmış satırın açıklaması geri gelir
                line.text, line.reference = m.text[:500], m.reference[:120]
                line.save(update_fields=["text", "reference", "updated_at"])
        new = [
            StatementLine(
                organization_id=item.organization_id,
                site=site,
                account=account,
                upload=item,
                day=m.day,
                amount=m.amount,
                text=m.text[:500],
                reference=m.reference[:120],
                fingerprint=mark,
            )
            for m, mark in zip(statement.movements, prints, strict=True)
            if mark not in known
        ]
        StatementLine.objects.bulk_create(new)
        item.new_count = len(new)
        item.save(update_fields=["new_count", "updated_at"])
        record("statement.uploaded", item, {"satir": len(days), "yeni": len(new)}, site_id=site.pk)
    item.skipped_rows, item.broken_balance = statement.skipped, statement.broken_balance
    return item


def discard(item: StatementUpload) -> int:
    """Yüklemenin bekleyen satırlarını siler; sonuçlanmış satırlar ve kayıtlar kalır."""
    with transaction.atomic():
        ledger.lock_site(item.site)
        count, _ = StatementLine.objects.filter(upload=item, status=Status.OPEN).delete()
        record("statement.discarded", item, {"satir": count}, site_id=item.site_id)
        if item.lines.exists():
            item.grid = []
            item.save(update_fields=["grid", "updated_at"])
        else:
            item.delete()
    return count


# --- sonuçlandırma ----------------------------------------------------------------------------


def _open_line(site, pk: int) -> StatementLine:
    line = StatementLine.objects.select_for_update().filter(pk=pk, site=site).first()
    if line is None or line.status != Status.OPEN:
        raise BankError("Bu satır zaten işlenmiş.")
    return line


def _settle(line: StatementLine, status: str, user, entry: JournalEntry | None = None) -> None:
    line.status, line.entry, line.text, line.reference = status, entry, "", ""
    line.settled_by, line.settled_at = user, timezone.now()
    line.save()


def pay_line(site, pk: int, unit, user, *, payer=None, learn: bool = False) -> Payment:
    """Gelen parayı daireye normal tahsilat olarak yazar."""
    with transaction.atomic():
        ledger.lock_site(site)
        line = _open_line(site, pk)
        if line.amount <= 0:
            raise BankError("Yalnızca gelen para tahsilat olabilir.")
        try:
            payment = payments.create_payment(
                site,
                unit,
                amount=line.amount,
                day=line.day,
                channel=Payment.Channel.TRANSFER,
                account=line.account,
                user=user,
                payer=payer,
                reference=line.reference,
                note="Banka ekstresinden",
            )
        except payments.PaymentError as exc:
            raise BankError(str(exc)) from exc
        words = sender_key(line.text, site.name) if learn else ""
        if words:
            SenderRule.objects.get_or_create(site=site, words=words[:200], unit=unit)
        _settle(line, Status.PAID, user, payment.entry)
    return payment


def link_line(site, pk: int, entry: JournalEntry, user) -> None:
    """Hareket deftere zaten girilmiş: yeni kayıt yazılmaz, satır o kayda bağlanır."""
    with transaction.atomic():
        ledger.lock_site(site)
        line = _open_line(site, pk)
        if StatementLine.objects.filter(account=line.account, entry=entry).exists():
            raise BankError("Bu kayıt başka bir banka satırına bağlanmış.")
        side = {"debit": line.amount} if line.amount > 0 else {"credit": -line.amount}
        if entry.site_id != site.pk or not entry.lines.filter(account=line.account, **side).exists():
            raise BankError("Kayıt bu banka satırına uymuyor.")
        _settle(line, Status.RECORDED, user, entry)
        record("statement.linked", line, {"tutar": line.amount, "kayit": entry.pk}, site_id=site.pk)


def skip_line(site, pk: int, user) -> None:
    with transaction.atomic():
        ledger.lock_site(site)
        line = _open_line(site, pk)
        _settle(line, Status.SKIPPED, user)
        record("statement.skipped", line, {"tutar": line.amount}, site_id=site.pk)


def set_manual(site, pk: int) -> None:
    with transaction.atomic():
        line = _open_line(site, pk)
        line.manual = True
        line.save(update_fields=["manual", "updated_at"])


def can_reopen(line: StatementLine) -> bool:
    """Geçerli bir tahsilata bağlı satır açılamaz; önce tahsilat iptal edilir."""
    if line.status in (Status.SKIPPED, Status.RECORDED):
        return True
    cancelled = Payment.objects.filter(entry=line.entry_id, status=Payment.Status.CANCELLED)
    return line.status == Status.PAID and cancelled.exists()


def reopen(site, pk: int) -> None:
    with transaction.atomic():
        ledger.lock_site(site)
        line = StatementLine.objects.select_for_update().filter(pk=pk, site=site).first()
        if line is None or not can_reopen(line):
            raise BankError("Bu satır yeniden açılamaz.")
        line.status, line.entry, line.manual = Status.OPEN, None, True
        line.settled_by = line.settled_at = None
        line.save()
        record("statement.reopened", line, {"tutar": line.amount}, site_id=site.pk)
