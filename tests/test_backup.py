"""Yedek betiği. Gerçek yedek ve geri yükleme CI'da ayrı adımda denenir (.github/workflows/ci.yml)."""

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import psycopg
import pytest
from django.db import connection, transaction

spec = importlib.util.spec_from_file_location("backup", Path(__file__).resolve().parent.parent / "scripts/backup.py")
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


def name(day: date, clock: str = "033000") -> str:
    return f"{backup.PREFIX}{day:%Y%m%d}-{clock}{backup.SUFFIX}"


def test_prune_keeps_daily_weekly_and_monthly(tmp_path):
    today = date(2026, 12, 28)
    days = [today - timedelta(days=i) for i in range(500)]
    for day in days:
        (tmp_path / name(day)).touch()
        (tmp_path / name(day)).with_suffix(".json").touch()
    (tmp_path / "baska-dosya.txt").touch()
    backup.prune(tmp_path)
    left = {backup.stamp(p) for p in tmp_path.glob(f"*{backup.SUFFIX}")}
    assert set(days[:7]) <= left
    assert {(d.year, d.month) for d in left} == {(2026, m) for m in range(1, 13)}
    assert len(left) <= 7 + 4 + 12
    assert len(list(tmp_path.glob("*.json"))) == len(left)
    assert (tmp_path / "baska-dosya.txt").exists()


def test_prune_never_empties_folder(tmp_path):
    (tmp_path / name(date(2020, 1, 1))).touch()
    backup.prune(tmp_path)
    assert len(list(tmp_path.iterdir())) == 1


def test_database_url_has_no_default(monkeypatch, tmp_path):
    monkeypatch.delenv("BACKUP_DATABASE_URL", raising=False)
    with pytest.raises(backup.BackupError, match="BACKUP_DATABASE_URL"):
        backup.create(tmp_path, tmp_path / "x.crt")


@pytest.mark.django_db
def test_app_role_cannot_make_silently_incomplete_backup(site_a):
    with pytest.raises(psycopg.errors.InsufficientPrivilege), transaction.atomic(), connection.cursor() as cur:
        backup.fingerprint(cur.connection.cursor())


def test_changed_backup_file_is_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("RESTORE_DATABASE_URL", "postgres://yok@localhost/yok")
    file = tmp_path / name(date(2026, 12, 28))
    file.write_bytes(b"degisik")
    file.with_suffix(".json").write_text('{"sha256": "0", "tables": {}}')
    with pytest.raises(backup.BackupError, match="bozulmuş"):
        backup.restore(file, tmp_path / "k")
