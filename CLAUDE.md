# Site Yönetim – çalışma notları

**Yeni bir oturumda önce `docs/DEVAM.md` dosyasını oku** (yerel, depoda yok): güncel durum, yapılacaklar
ve açık sorular orada. Ürün planı `docs/URUN_PLANI.md`, faz kararları `docs/faz-*.md`.

## Kurallar
- Kullanıcıyla Türkçe, sade konuş; büyük işlerden önce kısa plan sun ve onay al.
- Her mantıksal adım ayrı commit + `git push`. Commit/PR metninde Claude/Anthropic adı ya da
  Co-Authored-By satırı **olmaz**.
- "Bitti" = `pytest -q` ve `ruff check . && ruff format --check .` temiz, GitHub CI yeşil, ekranlar
  tarayıcıda denendi.
- Her yeni kiracı tablosu `TenantModel` (apps/tenancy/models.py) + migration'da `enable_rls(...)`;
  `tests/test_rls.py` bunu denetler. RLS dışı tablo ancak gerekçeyle (bkz. residents/models.py).
- Para her zaman kuruş (`int`), `float` yok; para hesabı `domain/` altında ve testli.
- Defter kaydı silinmez/değiştirilmez; düzeltme ters kayıtla (`apps/ledger/services.py`).
- Gerçek kişi verisi (ad, telefon, Excel dosyaları) depoya, testlere, belgelere girmez (KVKK);
  testlerde yalnızca sentetik veri.

## Komutlar
```bash
.venv/bin/python manage.py runserver 127.0.0.1:8001
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/python manage.py makemigrations --check --dry-run
scripts/demo.sh <komut>   # yalnızca site_yonetim_demo veritabanında çalıştırır
scripts/demo-reset.sh     # demo veritabanını silip yeniden kurar
npm run build:css   # şablonlarda yeni Tailwind sınıfı kullanınca
```
Geliştirmede sakin SMS kodu sunucu çıktısına yazılır (`SMS_BACKEND` konsol).

## Yapı
`apps/` modülleri: tenancy (kuruluş/site/üyelik/yetki, davet: `members.py`), accounts (giriş, 2FA), audit, property
(blok/daire), people (kişi, tarihli ilişki), ledger (defter, mizan, kilit), billing (tahakkuk, açılış,
geçmiş aktarım), heating (yakıt dönemi, okuma, dağıtım, sezon), payments (tahsilat, eşleşme, avans, makbuz), expenses, reports, imports (Excel:
şablon, aylık çizelge, tarihli aidat/yakıt çizelgesi), residents (sakin portalı), comms (SMS, e-posta).
Ekranda "bölüm" değil "daire" denir (yasal metinlerdeki "bağımsız bölüm" hariç). Borç ve ödeme eşleşmesini değiştiren
her işlem önce `ledger.lock_site` alır. Uzun listeler `apps/core/listing.py` (sıralama, sayfa, süzgeç) kullanır. Görünümler yalnızca servis çağırır; site menüsü `apps/core/templatetags/ui.py` (`SITE_MENU`).
