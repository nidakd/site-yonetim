#!/usr/bin/env python3
"""Veritabanı yedeği ve geri yükleme.

    python scripts/backup.py create  --dir /yedek --cert /etc/site-yonetim/yedek.crt
    python scripts/backup.py restore --file X.dump.cms --key yedek.key   # boş veritabanına

`create` BACKUP_DATABASE_URL'e, `restore` RESTORE_DATABASE_URL'e bağlanır; ikisinin de varsayılanı yoktur.

- Yedek rolü BYPASSRLS olmalıdır. Uygulama rolüyle alınan yedek RLS yüzünden eksik kalırdı; bu durumda
  veritabanı hata verir ve yedek alınmış sayılmaz.
- Yedek, sertifikayla şifrelenir. Açan özel anahtar sunucuda DURMAZ; sunucu ele geçse eski yedekler okunamaz.
- Her tablonun satır sayısı ve içerik özeti yanındaki .json dosyasına yazılır. Geri yüklemede
  aynı hesap yapılır; tek bir kuruş farkı bile hata verir.
- `restore` dolu veritabanına yazmaz ve hiçbir veritabanını silmez.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
from psycopg import sql

PREFIX, SUFFIX = "site-yonetim-", ".dump.cms"
DAILY, WEEKLY, MONTHLY = 7, 4, 12


class BackupError(RuntimeError):
    pass


def url_from_env(name: str) -> str:
    url = os.environ.get(name)
    if not url:
        raise BackupError(f"{name} ortam değişkeni gerekli")
    return url


def run(args: list[str], **kwargs) -> None:
    try:
        subprocess.run(args, check=True, stderr=subprocess.PIPE, **kwargs)  # noqa: S603 - sabit komutlar
    except FileNotFoundError as exc:
        raise BackupError(f"{args[0]} bulunamadı") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip().splitlines()[-3:]
        raise BackupError(f"{args[0]} başarısız: {' '.join(detail)}") from exc


def pg(tool: str, url: str, *args: str) -> None:
    """Bağlantı adresi (içinde şifre var) komut satırında değil ortamda verilir; `ps` çıktısında görünmez."""
    info = psycopg.conninfo.conninfo_to_dict(url)
    names = {"host": "PGHOST", "port": "PGPORT", "user": "PGUSER", "password": "PGPASSWORD", "sslmode": "PGSSLMODE"}
    env = {**os.environ, **{names[k]: str(v) for k, v in info.items() if k in names}}
    run([tool, *args, "--dbname", info["dbname"]], env=env)


def tables(cur) -> list[str]:
    cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
    return [row[0] for row in cur.fetchall()]


def fingerprint(cur) -> dict[str, list]:
    """Tablo başına [satır sayısı, içerik özeti]. RLS satır gizleyecekse sorgu hata verir."""
    cur.execute("SET LOCAL row_security = off; SET LOCAL timezone = 'UTC'; SET LOCAL extra_float_digits = 3")
    result = {}
    for table in tables(cur):
        cur.execute(
            sql.SQL(
                "SELECT count(*), coalesce(sum(('x' || left(md5(t::text), 15))::bit(60)::bigint), 0)::text FROM {} t"
            ).format(sql.Identifier(table))
        )
        result[table] = list(cur.fetchone())
    return result


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def create(folder: Path, cert: Path) -> Path:
    url = url_from_env("BACKUP_DATABASE_URL")
    if not cert.is_file():
        raise BackupError(f"Sertifika yok: {cert}")
    os.umask(0o077)  # dosyaları yalnızca yedeği alan kullanıcı okur
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{PREFIX}{datetime.now(UTC):%Y%m%d-%H%M%S}{SUFFIX}"
    with tempfile.TemporaryDirectory(dir=folder, prefix=".hazirlaniyor-") as tmp:
        dump, partial = Path(tmp) / "dump", Path(tmp) / "cms"
        with psycopg.connect(url) as conn, conn.cursor() as cur:
            # Özet ve yedek aynı ana aittir; o sırada kayıt girilse de tutarlar.
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cur.execute("SELECT pg_export_snapshot()")
            snapshot = cur.fetchone()[0]
            contents = fingerprint(cur)
            pg("pg_dump", url, "--format=custom", f"--snapshot={snapshot}", f"--file={dump}")
        if not contents:
            raise BackupError("Veritabanında tablo yok; yanlış veritabanı olabilir")
        run(["pg_restore", "--list", str(dump)], stdout=subprocess.DEVNULL)
        run(["openssl", "cms", "-encrypt", "-binary", "-aes-256-cbc", "-outform", "DER"]
            + ["-in", str(dump), "-out", str(partial), str(cert)])  # fmt: skip
        manifest = {"sha256": sha256(partial), "tables": contents}
        target.with_suffix(".json").write_text(json.dumps(manifest, indent=1))
        partial.replace(target)
    prune(folder)
    return target


def stamp(path: Path) -> date:
    return datetime.strptime(path.name.removeprefix(PREFIX)[:8], "%Y%m%d").date()


def to_keep(files: list[Path]) -> set[Path]:
    """Son 7 gün, son 4 hafta ve son 12 ay için o dönemin en yeni yedeği."""
    newest_first = sorted(files, reverse=True)
    keep: set[Path] = set()
    for limit, period in (
        (DAILY, lambda d: d),
        (WEEKLY, lambda d: d.isocalendar()[:2]),
        (MONTHLY, lambda d: (d.year, d.month)),
    ):
        seen: dict = {}
        for file in newest_first:
            seen.setdefault(period(stamp(file)), file)
        keep.update(list(seen.values())[:limit])
    return keep


def prune(folder: Path) -> None:
    files = list(folder.glob(f"{PREFIX}*{SUFFIX}"))
    for file in set(files) - to_keep(files):
        file.with_suffix(".json").unlink(missing_ok=True)
        file.unlink()


def restore(file: Path, key: Path) -> int:
    url = url_from_env("RESTORE_DATABASE_URL")
    manifest = json.loads(file.with_suffix(".json").read_text())
    if sha256(file) != manifest["sha256"]:
        raise BackupError("Yedek dosyası bozulmuş ya da değiştirilmiş")
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        if tables(cur):
            raise BackupError("Hedef veritabanı boş değil; geri yükleme yalnızca yeni, boş veritabanına yapılır")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="geri-yukleme-") as tmp:
        dump = Path(tmp) / "dump"
        run(["openssl", "cms", "-decrypt", "-binary", "-inform", "DER"]
            + ["-in", str(file), "-inkey", str(key), "-out", str(dump)])  # fmt: skip
        pg("pg_restore", url, "--no-owner", "--no-privileges", "--exit-on-error", "--single-transaction", str(dump))
    # Uygulama rolü RLS'e tabidir; bütün satırları görmek için denetim yedek rolüyle yapılır.
    with psycopg.connect(os.environ.get("RESTORE_CHECK_DATABASE_URL", url)) as conn, conn.cursor() as cur:
        found = fingerprint(cur)
    different = sorted(t for t in manifest["tables"].keys() | found.keys() if manifest["tables"].get(t) != found.get(t))
    if different:
        raise BackupError(f"Geri yüklenen veri yedekle aynı değil: {', '.join(different)}")
    return sum(count for count, _ in found.values())


def main() -> int:
    parser = argparse.ArgumentParser(description="Site Yönetim yedeği")
    commands = parser.add_subparsers(dest="command", required=True)
    c = commands.add_parser("create")
    c.add_argument("--dir", type=Path, required=True)
    c.add_argument("--cert", type=Path, required=True)
    r = commands.add_parser("restore")
    r.add_argument("--file", type=Path, required=True)
    r.add_argument("--key", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "create":
            print(f"Yedek alındı: {create(args.dir, args.cert)}")
        else:
            print(f"Geri yüklendi ve yedekle aynı: {restore(args.file, args.key)} satır")
    except (BackupError, OSError, psycopg.Error, ValueError) as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
