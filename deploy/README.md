# Sunucuya kurulum

Örnek dosyalar tek bir Ubuntu/Debian sunucusu içindir. Gerçek şifre, anahtar ve alan adı bu depoya **yazılmaz**;
yalnızca sunucudaki `/etc/site-yonetim/` altında durur.

| Dosya | İşi |
| --- | --- |
| `gunicorn.conf.py` | Uygulamayı yalnızca makinenin içinden (127.0.0.1:8000) sunar |
| `Caddyfile.example` | https sertifikası ve dışarıya açılan kapı |
| `site-yonetim.service` | Uygulamayı sürekli çalıştırır |
| `site-yonetim-yedek.service`, `.timer` | Her gece 03.30 şifreli yedek |
| `site-yonetim-uyari.service` | Yedek alınamazsa `OPS_ALERT_EMAIL` adresine e-posta |

Gerekenler: Python 3.13, PostgreSQL 16, Redis, Caddy. `pg_dump` ve `pg_restore` da 16 olmalı; daha yeni araçla
alınan yedek 16'ya geri yüklenmiyor. PostgreSQL ve Redis dışarıya kapalı olmalı.

## Veritabanı rolleri

```sql
-- Uygulama: süper kullanıcı değil, RLS'i atlayamaz
CREATE ROLE site_yonetim_app LOGIN PASSWORD '…' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE site_yonetim OWNER site_yonetim_app;
-- Yedek: her satırı okur, hiçbir şey yazamaz
CREATE ROLE site_yonetim_yedek LOGIN PASSWORD '…' BYPASSRLS;
GRANT pg_read_all_data TO site_yonetim_yedek;
```

## Uygulama

1. `/etc/site-yonetim/uygulama.env` dosyasını `.env.example` içindeki canlı ortam satırlarıyla doldurun (izin 600).
   `SECRET_KEY`, `ALLOWED_HOSTS`, `DATABASE_URL`, `REDIS_URL` yoksa uygulama açılmaz.
2. Aynı ortam değişkenleriyle: `manage.py migrate`, `manage.py collectstatic --noinput`, `manage.py check --deploy`.
3. Servis dosyalarını `/etc/systemd/system/` altına koyup başlatın.
4. Denetim: `https://<alan adı>/saglik/` "tamam" yazmalı. Bu adres dışarıdan izleme hizmetine verilebilir.

Caddy başka bir makinedeyse onun adresini `TRUSTED_PROXIES` ile verin. Verilmezse bütün kullanıcılar tek adres
sayılır ve birinin hatalı girişleri herkesi kilitler.

## Yedek

Şifreleme anahtarını **kendi bilgisayarınızda** üretin; sunucuya yalnızca `yedek.crt` gider:

```bash
openssl req -x509 -newkey rsa:4096 -keyout yedek.key -out yedek.crt -days 3650 -subj "/CN=site-yonetim-yedek"
```

`yedek.key` kaybolursa yedekler **açılamaz**: iki ayrı yerde saklayın.

- `/etc/site-yonetim/yedek.env`: yalnızca `BACKUP_DATABASE_URL` (yedek rolü).
- 7 günlük, 4 haftalık, 12 aylık yedek tutulur.
- Yedekler aynı makinede kalırsa makineyle birlikte gider. Klasör başka bir yere de kopyalanmalı (yer seçilince eklenecek).

Ayda bir geri yükleme denemesi, **sunucudan ayrı bir makinede ve yeni, boş bir veritabanında**:

```bash
RESTORE_DATABASE_URL=… RESTORE_CHECK_DATABASE_URL=… python scripts/backup.py restore --file X.dump.cms --key yedek.key
```

İkinci adres aynı veritabanına yedek rolüyle bağlanır; her tablonun satır sayısı ve içeriği yedekle karşılaştırılır.
