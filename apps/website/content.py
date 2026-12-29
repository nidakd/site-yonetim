"""Tanıtım metinleri. Buradaki her cümle uygulamada bugün çalışan bir şeyi anlatır.

`resident: True` olanlar yalnızca sakin girişi çalışıyorsa (SMS bağlıysa) gösterilir."""

FEATURES = [
    {
        "key": "aidat",
        "icon": "tag",
        "name": "Aidat",
        "title": "Aidatı bir kez yazın, bütün dairelere işlensin",
        "text": "Onaylamadan önce kime ne yazılacağını daire daire görürsünüz.",
        "points": [
            "Eşit tutar, daire tipi, arsa payı ya da m²",
            "Muaf, indirimli ve özel tutarlı daireler",
            "Yanlışsa tek düğmeyle toplu iptal",
        ],
    },
    {
        "key": "tahsilat",
        "icon": "cash",
        "name": "Tahsilat",
        "title": "Ödemeyi girin, makbuz hazır olsun",
        "text": "Tutar en eski borçtan düşer. Artan para sonraki borca sayılır.",
        "points": [
            "Nakit ve havale ayrı hesapta",
            "Numaralı makbuz: yazdırın ya da PDF kaydedin",
            "Bankanın Excel dosyasını yükleyin, daireyi Zilhane önersin",
        ],
    },
    {
        "key": "borc",
        "icon": "alert",
        "name": "Borç takibi",
        "title": "Kim, ne kadar, kaç gündür borçlu",
        "text": "Daireleri işaretleyin; her birine kendi tutarını yazan mesaj hazırlansın.",
        "points": [
            "Zil panosunda borçlu sarı, 60 günü geçen kırmızı",
            "Bloğa ve gecikmeye göre süzme",
            "Mesajı siz kopyalar, siz gönderirsiniz",
        ],
    },
    {
        "key": "gider",
        "icon": "invoice",
        "name": "Gider ve kasa",
        "title": "Para nereye gitti, her zaman belli",
        "text": "Elektrik, asansör, temizlik. Günü yaklaşan faturayı özet sayfası hatırlatır.",
        "points": [
            "Gider kalemleri ve tedarikçiler",
            "Kasa ve banka bakiyesi yan yana",
            "İptal edilen gider nedeniyle birlikte durur",
        ],
    },
    {
        "key": "yakit",
        "icon": "flame",
        "name": "Yakıt",
        "title": "Yakıt faturasını tartışmasız paylaştırın",
        "text": "Sabit pay m²'ye, kalanı tüketime göre bölünür. Toplam, faturayla karşılaştırılır.",
        "points": [
            "Pay ölçer okumalarını Excel'den yapıştırma",
            "Eksik ya da olağandışı okumada uyarı",
            "Geçen sezonla karşılaştırma",
        ],
    },
    {
        "key": "rapor",
        "icon": "chart",
        "name": "Raporlar",
        "title": "Ay sonu raporu kendiliğinden hazır",
        "text": "Bina raporunda ad ve daire numarası yoktur; gruba gönül rahatlığıyla atarsınız.",
        "points": [
            "Bina raporu: resim ya da PDF",
            "Aylık ve yıl sonu raporu: PDF ve Excel",
            "Biten ayı kapatın, geçmiş değişmesin",
        ],
    },
    {
        "key": "sakin",
        "icon": "phone",
        "name": "Sakin ekranı",
        "title": "Sakin borcunu telefonunda görsün",
        "text": "Cep telefonuna gelen kodla girer. Uygulama kurmaz, başka daireyi görmez.",
        "points": [
            "Kalan borç, ödemeler ve makbuzlar",
            "Kodla ya da kendi şifresiyle giriş",
            "Kasa ve giderleri paylaşmak size kalmış",
        ],
        "resident": True,
    },
    {
        "key": "ekip",
        "icon": "lock",
        "name": "Ekip ve güvenlik",
        "title": "Herkes yalnızca işi kadarını görsün",
        "text": "Muhasebeci, denetçi ve görevli için ayrı yetki. Kim ne yaptı, geçmişte durur.",
        "points": [
            "Denetçi her hesabı görür, değiştiremez",
            "Görevli borçları ve telefonları görmez",
            "Yönetim hesaplarında iki adımlı doğrulama",
        ],
    },
    {
        "key": "kurulum",
        "icon": "upload",
        "name": "Kurulum",
        "title": "Elinizdeki Excel ile başlayın",
        "text": "Daireler, kişiler ve eski borçlar tek dosyadan yüklenir.",
        "points": [
            "Hazır şablon ya da kendi aylık çizelgeniz",
            "Hatalı satırlar tek tek gösterilir",
            "Siz onaylamadan hiçbir kayıt değişmez",
        ],
    },
]

TOUR = [
    {
        "key": "yaz",
        "name": "Borçlandırın",
        "text": "Aidat geçen aydan hazır gelir. Önizleyin, onaylayın.",
        "alt": "Yeni borçlandırma ekranı: geçen ayın aidatı hazır gelmiş form",
    },
    {
        "key": "tahsil",
        "name": "Tahsil edin",
        "text": "Daireyi ve tutarı girin, makbuzu verin.",
        "alt": "Tahsilat ekranı: daire, tutar ve ödeme şekli",
    },
    {
        "key": "takip",
        "name": "Takip edin",
        "text": "Bugün yapılacaklar ve borçlu daireler açılışta.",
        "alt": "Site özeti: yapılacaklar listesi ve dairelerin zil panosu",
    },
    {
        "key": "rapor",
        "name": "Hesap verin",
        "text": "Bina raporunu indirin, gruba atın.",
        "alt": "Bina raporu: tahsilat oranı ve blokların toplam borcu, kişi adı yok",
    },
]
for _step in TOUR:
    _step["wide"] = f"img/site/tur-{_step['key']}.webp"
    _step["mobile"] = f"img/site/tur-{_step['key']}-m.webp"

FAQ = [
    {
        "q": "Muhasebe bilmem gerekiyor mu?",
        "a": "Hayır. Siz aidatı, ödemeyi ve gideri yazarsınız; hesaplar arkada tutulur. Muhasebeciniz isterse hesap "
        "bakiyelerini ve bütün kayıtları görebilir.",
        "home": True,
    },
    {
        "q": "Excel'deki kayıtlarımı taşıyabilir miyim?",
        "a": "Evet. Daireleri, kişileri ve eski borçları hazır şablonla yüklersiniz. Satırlarda daireler, sütunlarda "
        "aylar olan aidat çizelgesi de yüklenebilir. Önizlemeyi onaylamadan hiçbir kayıt değişmez.",
        "home": True,
    },
    {
        "q": "Banka hesabıma bağlanıyor mu?",
        "a": "Hayır, banka şifreniz de istenmez. Bankanızın sitesinden indirdiğiniz Excel hesap hareketlerini "
        "yüklersiniz. Zilhane her satır için daire önerir, siz onaylarsınız.",
        "home": True,
    },
    {
        "q": "Sakinler kartla ödeyebilir mi?",
        "a": "Hayır. Zilhane para toplamaz. Ödeme doğrudan apartmanın hesabına ya da elden yapılır, siz tahsilat "
        "olarak işlersiniz.",
        "home": True,
    },
    {
        "q": "Deneme süresi bitince ne oluyor?",
        "a": "Kendiliğinden ücret çekilmez; kart bilginiz bizde yoktur. Devam etmek isterseniz bizimle iletişime "
        "geçersiniz, paketinizi birlikte başlatırız.",
        "home": True,
        "price": True,
    },
    {
        "q": "Paketler arasında özellik farkı var mı?",
        "a": "Yok. Yakıt paylaşımı, raporlar ve yetkili hesaplar dahil bütün özellikler her pakette açıktır. Fiyatı "
        "yalnızca daire sayısı ve kaç site yönettiğiniz belirler.",
        "price": True,
    },
    {
        "q": "Fiyatlara KDV dahil mi?",
        "a": "Evet, sayfadaki bütün tutarlar KDV dahildir.",
        "price": True,
    },
    {
        "q": "Daire sayısı nasıl hesaplanıyor?",
        "a": "Uygulamada kayıtlı daire ve dükkânların toplamıdır. Arşive kaldırdıklarınız sayılmaz. Yönetim "
        "firmalarında bütün sitelerin toplamı alınır.",
        "price": True,
    },
    {
        "q": "Borçlulara kendiliğinden mesaj gidiyor mu?",
        "a": "Hayır. Seçtiğiniz daireler için tutarlı mesaj metni hazırlanır; kopyalayıp WhatsApp ya da SMS ile siz "
        "gönderirsiniz.",
    },
    {
        "q": "Sakinler ne görür?",
        "a": "Yalnızca kendi dairelerinin borcunu, ödemelerini ve makbuzlarını. Kasa toplamı ya da giderler gibi "
        "genel bilgileri siz açarsanız görürler.",
        "resident": True,
    },
    {
        "q": "Telefonda çalışır mı?",
        "a": "Evet, telefonun tarayıcısında çalışır. App Store ya da Google Play uygulaması yoktur.",
    },
    {
        "q": "Aidatı arsa payına göre bölebilir miyim?",
        "a": "Evet. Toplam bir gideri eşit, arsa payına ya da m²'ye göre bölebilirsiniz. Hangisinin doğru olduğunu "
        "yönetim planınız belirler.",
    },
    {
        "q": "Yanlış kayıt girersem ne olur?",
        "a": "Kaydı nedenini yazarak iptal edersiniz. İptal edilen tahsilatın kapattığı borç yeniden açılır. İptal "
        "edilen kayıt listede kalır.",
    },
    {
        "q": "Yönetici değişince ne oluyor?",
        "a": "Yeni yöneticiyi kullanıcı olarak eklersiniz, eskisini çıkarırsınız. Kayıtlar ve işlem geçmişi yerinde "
        "kalır.",
    },
    {
        "q": "Bilgilerimiz başka yönetimlere görünür mü?",
        "a": "Hayır. Her yönetimin verisi ayrı tutulur. Yönetim hesaplarında iki adımlı doğrulama zorunludur.",
    },
]


def visible(items: list[dict], *, resident_login: bool) -> list[dict]:
    return [i for i in items if resident_login or not i.get("resident")]
