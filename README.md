# 0-3 Yaş Etkinlik Botu (Telegram)

Bayrampaşa, Gaziosmanpaşa ve Eyüpsultan bölgesindeki (Rami Kütüphanesi dahil) **0-3 yaş** etkinliklerini
saatte bir tarar. Yeni etkinlik bulunca etkinlik ve kayıt/rezervasyon linkini Telegram'dan gönderir.
Dolu bir Rami etkinliğinde yer boşalırsa ya da rezervasyon açılırsa tekrar haber verir.

## Kurulum

1. Telegram'da **@BotFather**'a `/newbot` yazın, bota bir isim verin ve size verilen **token**'ı alın.
2. `.env.example` dosyasını `.env` adıyla kopyalayın ve `TELEGRAM_BOT_TOKEN=` satırına token'ı yapıştırın.
3. `baslat.bat` dosyasına çift tıklayın (gerekli paketleri kurup botu başlatır).
4. Telegram'da botunuzu açıp **/start** yazın. Bildirimler bu sohbete gelir.

Taramayı Telegram'a göndermeden denemek için: `python bot.py --test`

## Komutlar

| Komut | Ne yapar |
|---|---|
| `/start` | Bildirimlere abone olur |
| `/tara` | Hemen tarama yapar |
| `/son` | Son bulunan 10 etkinliği gösterir |
| `/kaynaklar` | Taranan siteleri listeler |
| `/stop` | Bildirimleri kapatır |

## Taranan kaynaklar

- **Rami Kütüphanesi** etkinlik takvimi (sitenin kendi etkinlik listesi; "Bebek Kütüphanesi" kategorisi + yaş ifadeleri)
- **Eyüpsultan Belediyesi**: etkinlikler, duyurular, haberler, başvurular, Kültür Sanat sitesi
- **Gaziosmanpaşa Belediyesi**: etkinlikler, duyurular, haberler, Kültür Sanat sitesi
- **Bayrampaşa Belediyesi**: etkinlikler, haberler, duyurular (site Cloudflare korumalı, çoğu zaman erişilemiyor)
- **İBB Kütüphaneleri**, **Kültür AŞ çocuk etkinlikleri**, **Aile ve Sosyal Hizmetler İstanbul İl Müdürlüğü**: bu
  siteler İstanbul genelini kapsadığı için sadece sayfada ilçe adı geçiyorsa alınır
- **Google Haberler**: son 30 günün ilçe + bebek/0-3 yaş haberleri

Yeni site eklemek için `bot.py` içindeki `SEED_PAGES` listesine bir satır ekleyin.
Eşleşme kelimeleri `AGE_PATTERNS` listesindedir.

## GitHub Actions'ta çalıştırma (bilgisayar kapalıyken de)

`.github/workflows/tarama.yml` botu her saat `python bot.py --once` ile çalıştırır: bekleyen komutları
cevaplar, bir kez tarar ve kapanır. Token, deponun **Settings → Secrets → Actions** bölümünde
`TELEGRAM_BOT_TOKEN` adıyla durur. Abone listesi ve görülen etkinlikler Actions önbelleğinde (`bot.db`) saklanır.

- Komutlar (`/tara`, `/son` …) bir sonraki çalışmada, yani en geç ~1 saat sonra cevaplanır.
- Elle çalıştırmak için: depoda **Actions → Etkinlik taraması → Run workflow**.
- GitHub'da çalışırken bilgisayardaki botu **çalıştırmayın**, yoksa iki bot çakışır.

## Bilgisayar açılınca otomatik başlasın

`Win + R` → `shell:startup` yazın → açılan klasöre `baslat.bat` dosyasının **kısayolunu** koyun.
Bot yalnızca bilgisayar açıkken çalışır. 7/24 çalışması için bir sunucuya/VPS'e taşınması gerekir.
