"""
0-3 Yaş Etkinlik Hatırlatma Botu
Bayrampaşa / Gaziosmanpaşa / Eyüpsultan bölgesindeki 0-3 yaş çocuklara yönelik
etkinlikleri saatte bir tarar, yeni bulunanları kayıt linkiyle Telegram'a gönderir.

Komutlar:
  /start  - bildirimlere abone ol
  /stop   - aboneliği bırak
  /tara   - hemen tarama yap
  /son    - son bulunan 10 etkinliği göster
  /kaynaklar - taranan siteleri listele
"""
import html
import logging
import os
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# --------------------------------------------------------------------------- #
# Ayarlar
# --------------------------------------------------------------------------- #
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_env(path=os.path.join(BASE_DIR, ".env")):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
# İsteğe bağlı: virgülle ayrılmış sabit chat id'ler (grup/kanal için). /start ile de abone olunabilir.
FIXED_CHAT_IDS = [c.strip() for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") if c.strip()]
SCAN_INTERVAL = int(os.environ.get("SCAN_INTERVAL_SECONDS", "3600"))
# --test modunda gerçek veritabanına dokunulmaz
DB_PATH = ":memory:" if "--test" in sys.argv else os.path.join(BASE_DIR, "bot.db")
API = f"https://api.telegram.org/bot{TOKEN}"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept-Language": "tr-TR,tr;q=0.9",
}

# Taranacak siteler. Buradan etkinlik/duyuru/haber detay linkleri takip edilir.
# require_district=True: İstanbul geneli siteler; sayfada ilçe adı geçmiyorsa sonuç alınmaz.
SEED_PAGES = [
    # --- Gaziosmanpaşa Belediyesi ---
    {"url": "https://www.gaziosmanpasa.bel.tr/etkinlikler"},
    {"url": "https://www.gaziosmanpasa.bel.tr/duyurular-25"},
    {"url": "https://www.gaziosmanpasa.bel.tr/haberler"},
    {"url": "https://kultursanat.gaziosmanpasa.bel.tr/"},
    {"url": "https://kultursanat.gaziosmanpasa.bel.tr/ara/haber"},
    # --- Eyüpsultan Belediyesi ---
    {"url": "https://www.eyupsultan.bel.tr/tr/main/etkinlikler"},
    {"url": "https://eyupsultan.bel.tr/tr/main/announcement"},
    {"url": "https://eyupsultan.bel.tr/tr/main/news"},
    {"url": "https://www.eyupsultan.bel.tr/tr/main/pages/basvurular/2303"},
    {"url": "https://kultursanat.eyupsultan.bel.tr/tr"},
    {"url": "https://kultursanat.eyupsultan.bel.tr/tr/eyupkultursanat/news"},
    # --- Bayrampaşa Belediyesi (Cloudflare koruması nedeniyle erişilemeyebilir;
    #     Google Haberler aramalarıyla da kapsanıyor) ---
    {"url": "https://www.bayrampasa.bel.tr/etkinlikler"},
    {"url": "https://www.bayrampasa.bel.tr/haberler"},
    {"url": "https://www.bayrampasa.bel.tr/duyurular"},
    # --- Rami Kütüphanesi haber/duyuru (etkinlikler ayrıca API'den çekiliyor) ---
    {"url": "https://ramikutuphanesi.gov.tr/tr/hakkimizda/ramiden/duyurular-ve-haberler"},
    # --- İstanbul geneli (ilçe adı geçmesi şart) ---
    {"url": "https://ataturkkitapligi.ibb.gov.tr/tr/Kitaplik/Etkinlikler", "require_district": True},
    {"url": "https://ataturkkitapligi.ibb.gov.tr/tr/Kitaplik/Haber-Duyuru", "require_district": True},
    {"url": "https://kultur.istanbul/etkinlikler/cocuklar-icin-etkinlikler/", "require_district": True},
    {"url": "https://www.aile.gov.tr/istanbul/haberler/", "require_district": True},
]

RAMI_API = "https://backend.ramikutuphanesi.gov.tr/api/event"
RAMI_WEB = "https://ramikutuphanesi.gov.tr/tr/etkinlikler/tum-etkinlikler"

DISTRICTS = ["bayrampaşa", "gaziosmanpaşa", "eyüpsultan", "eyüp sultan", "eyüp", "rami"]

# Google Haberler aramaları (her ilçe x her anahtar kelime)
NEWS_DISTRICTS = ["Bayrampaşa", "Gaziosmanpaşa", "Eyüpsultan", "Rami Kütüphanesi"]
NEWS_KEYWORDS = [
    "0-3 yaş", "bebek etkinlik", "anne bebek", "oyun grubu", "bebek atölye",
    "0-36 ay", "bebek kütüphanesi",
]

# Takip edilecek link kalıpları (detay sayfaları)
FOLLOW_RE = re.compile(
    r"etkinlik|duyuru|haber|news|detay|atolye|atölye|kurs|egitim|eğitim|program|event|basvuru|form",
    re.I,
)
SKIP_RE = re.compile(
    r"\.(jpg|jpeg|png|gif|webp|mp4|zip|docx?|xlsx?)$|facebook|twitter|instagram|whatsapp|youtube|mailto:|tel:",
    re.I,
)
MAX_LINKS_PER_SEED = 40

# Yaş eşleşmesi (0-3 yaşa özgü kalıplar)
AGE_PATTERNS = [
    r"\b0\s*[-–—/]\s*3\s*yaş",
    r"\b0\s*[-–—/]\s*36\s*ay",
    r"\b(1|2)\s*[-–—/]\s*3\s*yaş",
    r"\b\d{1,2}\s*[-–—/]\s*(18|24|36)\s*ay",
    r"\b0\s*[-–—]\s*2\s*yaş",
    r"\b3\s*yaş\s*(altı|altındaki)",
    r"\bbebekler\s*için",
    r"\bbebek\s*kütüphane",
    r"\banne\s*[-–]?\s*bebek",
    r"\bbaba\s*[-–]?\s*bebek",
    r"\bebeveyn\s*[-–]?\s*bebek",
    r"\bbebek\s*(atölye|atolye|etkinli|oyun|masal|müzik|yoga|jimnastik|duyu|kitap|okuma)",
    r"\boyun\s*grubu",
    r"\bebeveynli\s*oyun",
    r"\bduyusal\s*oyun",
    r"\boysa\b",
    r"\boyun\s*saati\s*atölye",
]
AGE_RE = re.compile("|".join(AGE_PATTERNS), re.I)

REG_RE = re.compile(r"kayıt|kayit|başvur|basvur|form|bilet|katılım|katilim|kaydol|rezervasyon", re.I)

log = logging.getLogger("bot")

# --------------------------------------------------------------------------- #
# Veritabanı
# --------------------------------------------------------------------------- #
_db_lock = threading.Lock()


def db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("CREATE TABLE IF NOT EXISTS subscribers (chat_id TEXT PRIMARY KEY)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS events (url TEXT PRIMARY KEY, title TEXT, reg_url TEXT, "
        "source TEXT, snippet TEXT, found_at TEXT, status TEXT)"
    )
    conn.execute("CREATE TABLE IF NOT EXISTS checked (url TEXT PRIMARY KEY, checked_at TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")
    return conn


DB = db()


def q(sql, args=(), fetch=False):
    with _db_lock:
        cur = DB.execute(sql, args)
        DB.commit()
        return cur.fetchall() if fetch else None


# --------------------------------------------------------------------------- #
# Yardımcılar
# --------------------------------------------------------------------------- #
def tr_lower(s: str) -> str:
    return (s or "").replace("I", "ı").replace("İ", "i").lower()


def fetch(url, timeout=20):
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        if r.status_code != 200:
            log.debug("HTTP %s %s", r.status_code, url)
            return None
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding
        if "Just a moment..." in r.text[:2000]:
            log.debug("Cloudflare engeli: %s", url)
            return None
        return r.text
    except requests.RequestException as e:
        log.debug("Hata %s: %s", url, e)
        return None


def content_text(soup):
    """Sayfanın ana içeriği: menü, link metinleri, header/footer çıkarılır.
    (Örn. Rami'nin menüsünde her sayfada '0-3 Yaş Bölümü' yazdığı için şart.)"""
    soup = BeautifulSoup(str(soup), "html.parser")
    for t in soup(["script", "style", "noscript", "header", "footer", "nav", "a", "select", "option"]):
        t.decompose()
    for t in soup.select('[class*="menu"], [id*="menu"], [class*="navbar"], [class*="breadcrumb"], '
                         '[class*="footer"], [id*="footer"], [class*="sidebar"]'):
        t.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ")).strip()


def snippet_around(text, m, width=200):
    s = max(0, m.start() - width)
    e = min(len(text), m.end() + width)
    return ("…" if s else "") + text[s:e].strip() + ("…" if e < len(text) else "")


def find_registration(soup, base):
    """Sadece içerik alanındaki (menü/header/footer dışı) kayıt linklerini arar."""
    soup = BeautifulSoup(str(soup), "html.parser")
    for t in soup(["header", "footer", "nav"]):
        t.decompose()
    for t in soup.select('[class*="menu"], [id*="menu"], [class*="navbar"], [class*="footer"], [id*="footer"], '
                         '[class*="sidebar"], [class*="header"], [id*="header"]'):
        t.decompose()
    best = None
    for a in soup.find_all("a", href=True):
        label = (a.get_text(" ") or "") + " " + a["href"]
        if REG_RE.search(label) and not SKIP_RE.search(a["href"]):
            href = urljoin(base, a["href"])
            if href.startswith("http"):
                if re.search(r"forms\.gle|docs\.google\.com/forms|forms\.office|basvuru|kayit|rezervasyon",
                             href, re.I):
                    return href
                best = best or href
    return best


# --------------------------------------------------------------------------- #
# Kaynak 1: Rami Kütüphanesi etkinlik API'si
# --------------------------------------------------------------------------- #
def rami_events():
    found = []
    page, total = 1, 1
    while page <= total and page <= 10:
        try:
            data = requests.get(f"{RAMI_API}/list/?page={page}", headers=HEADERS, timeout=30).json()["data"]
        except Exception as e:
            log.info("Rami API erişilemedi: %s", e)
            break
        total = data.get("totalPageCount") or 1
        for ev in data.get("data", []):
            if ev.get("eventStatus") not in ("Gelecek", "Devam Ediyor"):
                continue
            try:
                detail = requests.get(f"{RAMI_API}/{ev['id']}", headers=HEADERS, timeout=30).json()["data"]
            except Exception:
                detail = ev
            blob = " ".join(str(detail.get(k) or "") for k in
                            ("name", "description", "warnings", "labels", "categoryName"))
            low = tr_lower(blob)
            m = AGE_RE.search(low)
            is_baby = "bebek" in tr_lower(ev.get("categoryName"))
            if not (m or is_baby):
                continue
            url = f"{RAMI_WEB}/{ev['id']}"
            reg = ev.get("externalLink") or f"{url}/rezervasyon"
            rez = ev.get("reservationStatus") or ""
            quota = ev.get("remainingQuota") or 0
            has_quota = ev.get("quota") is not None
            rez_open = tr_lower(rez) in ("açık", "aktif")
            rez_txt = rez
            if rez_open and has_quota:
                rez_txt = f"Açık – {quota} yer kaldı" if quota > 0 else "Açık ama DOLU (yer boşalırsa haber veririm)"
            # Durum: rezervasyon açık ve yer varsa "acik"; değişirse tekrar bildirim gider
            status = "acik" if rez_open and (not has_quota or quota > 0) else "kapali"
            parts = [
                f"📅 {ev.get('startDate', '')} – {ev.get('endDate', '')}",
                f"🏷 {ev.get('categoryName', '')}" + (" · Ücretli" if ev.get("isPaid") else " · Ücretsiz"),
                f"🎟 Rezervasyon: {rez_txt}",
            ]
            if detail.get("warnings"):
                parts.append(f"ℹ️ {detail['warnings']}")
            desc = re.sub(r"\s+", " ", detail.get("description") or "")[:300]
            if desc:
                parts.append(desc + ("…" if len(detail.get("description") or "") > 300 else ""))
            found.append(dict(url=url, title=ev.get("name", "Rami etkinliği"), reg_url=reg,
                              source="Rami Kütüphanesi (Eyüpsultan)", snippet="\n".join(parts),
                              status=status))
            time.sleep(0.2)
        page += 1
    return found


# --------------------------------------------------------------------------- #
# Kaynak 2: Belediye / kurum siteleri (genel tarayıcı)
# --------------------------------------------------------------------------- #
def crawl_sites():
    found = []
    for seed in SEED_PAGES:
        seed_url = seed["url"]
        need_district = seed.get("require_district", False)
        html_txt = fetch(seed_url)
        if not html_txt:
            log.info("Erişilemedi: %s", seed_url)
            continue
        soup = BeautifulSoup(html_txt, "html.parser")
        host = urlparse(seed_url).netloc.replace("www.", "")
        links = []
        for a in soup.find_all("a", href=True):
            href = urljoin(seed_url, a["href"]).split("#")[0]
            if (
                urlparse(href).netloc.replace("www.", "") == host
                and FOLLOW_RE.search(href)
                and not SKIP_RE.search(href)
                and href.rstrip("/") != seed_url.rstrip("/")
                and href not in links
            ):
                links.append(href)

        for url in links[:MAX_LINKS_PER_SEED]:
            if q("SELECT 1 FROM checked WHERE url=?", (url,), fetch=True):
                continue
            body = fetch(url)
            q("INSERT OR REPLACE INTO checked VALUES (?,?)", (url, datetime.now().isoformat()))
            if not body or url.lower().endswith(".pdf"):
                continue
            dsoup = BeautifulSoup(body, "html.parser")
            title = (dsoup.title.get_text(strip=True) if dsoup.title else url)[:200]
            h1 = dsoup.find("h1")
            if h1 and h1.get_text(strip=True):
                title = h1.get_text(strip=True)[:200]
            text = content_text(dsoup)
            low = tr_lower(text)
            m = AGE_RE.search(low)
            if not m:
                continue
            if need_district and not any(d in low for d in DISTRICTS):
                continue
            found.append(dict(url=url, title=title, reg_url=find_registration(dsoup, url) or url,
                              source=host, snippet=snippet_around(text, m), status=""))
            time.sleep(0.5)
    return found


# --------------------------------------------------------------------------- #
# Kaynak 3: Google Haberler
# --------------------------------------------------------------------------- #
def search_news():
    found = []
    for district in NEWS_DISTRICTS:
        for kw in NEWS_KEYWORDS:
            url = ("https://news.google.com/rss/search?q="
                   + quote_plus(f'"{district}" {kw} when:30d') + "&hl=tr&gl=TR&ceid=TR:tr")
            xml = fetch(url)
            if not xml:
                continue
            for item in re.findall(r"<item>(.*?)</item>", xml, re.S):
                title = html.unescape(re.sub(r"<[^>]+>", "", (re.search(r"<title>(.*?)</title>", item, re.S) or [None, ""])[1]))
                link = (re.search(r"<link>(.*?)</link>", item, re.S) or [None, ""])[1].strip()
                desc = html.unescape((re.search(r"<description>(.*?)</description>", item, re.S) or [None, ""])[1])
                desc = re.sub(r"<[^>]+>", " ", html.unescape(desc))
                blob = tr_lower(f"{title} {desc}")
                if link and AGE_RE.search(blob) and any(d in blob for d in DISTRICTS):
                    found.append(dict(url=link, title=title, reg_url=link,
                                      source="Google Haberler", snippet=title, status=""))
            time.sleep(1)
    return found


SOURCES = [("Rami Kütüphanesi API", rami_events), ("Belediye/kurum siteleri", crawl_sites),
           ("Google Haberler", search_news)]

# --------------------------------------------------------------------------- #
# Telegram
# --------------------------------------------------------------------------- #
def tg(method, **params):
    try:
        r = requests.post(f"{API}/{method}", json=params, timeout=70)
        return r.json()
    except requests.RequestException as e:
        log.warning("Telegram hatası: %s", e)
        return {}


def subscribers():
    ids = {r[0] for r in q("SELECT chat_id FROM subscribers", fetch=True)}
    return ids | set(FIXED_CHAT_IDS)


def send(chat_id, text):
    res = tg("sendMessage", chat_id=chat_id, text=text[:4000], parse_mode="HTML",
             disable_web_page_preview=False)
    if res and not res.get("ok"):
        log.warning("Mesaj gönderilemedi (%s): %s", chat_id, res.get("description"))


def broadcast(text):
    for chat in subscribers():
        send(chat, text)
        time.sleep(0.1)


def format_event(ev, header="👶 <b>Yeni 0-3 yaş etkinliği</b>"):
    e = html.escape
    msg = (
        f"{header}\n\n<b>{e(ev['title'])}</b>\n\n"
        f"📍 Kaynak: {e(ev['source'])}\n"
        f"{e((ev.get('snippet') or '')[:900])}\n\n"
        f"🔗 <a href=\"{e(ev['url'])}\">Etkinlik sayfası</a>"
    )
    if ev.get("reg_url") and ev["reg_url"] != ev["url"]:
        msg += f"\n✍️ <a href=\"{e(ev['reg_url'])}\">Kayıt / Rezervasyon</a>"
    return msg


_scan_lock = threading.Lock()


def is_open(status):
    return status == "acik"


def run_scan(notify_chat=None):
    if not _scan_lock.acquire(blocking=False):
        if notify_chat:
            send(notify_chat, "⏳ Zaten bir tarama sürüyor, biraz bekleyin.")
        return
    try:
        log.info("Tarama başladı")
        # Veritabanı boşsa (ilk çalışma) mevcut etkinlikler sessizce kaydedilir, sadece sonrakiler bildirilir
        first_run = not q("SELECT 1 FROM kv WHERE k='last_scan'", fetch=True)
        results = []
        for name, fn in SOURCES:
            try:
                r = fn()
                log.info("%s: %d eşleşme", name, len(r))
                results += r
            except Exception:
                log.exception("%s taranırken hata", name)

        new, reopened, seen = [], [], set()
        for ev in results:
            if ev["url"] in seen:
                continue
            seen.add(ev["url"])
            row = q("SELECT status FROM events WHERE url=?", (ev["url"],), fetch=True)
            if row:
                # Daha önce bulunmuş: rezervasyon yeni açıldıysa tekrar haber ver
                if ev.get("status") and not is_open(row[0][0] or "") and is_open(ev["status"]):
                    reopened.append(ev)
                if ev.get("status") != row[0][0]:
                    q("UPDATE events SET status=?, snippet=? WHERE url=?", (ev.get("status"), ev["snippet"], ev["url"]))
                continue
            # Haberlerde aynı başlık farklı linkle gelebilir
            if ev["source"] == "Google Haberler" and q(
                    "SELECT 1 FROM events WHERE title=?", (ev["title"],), fetch=True):
                continue
            q("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?)",
              (ev["url"], ev["title"], ev["reg_url"], ev["source"], ev["snippet"],
               datetime.now().isoformat(), ev.get("status", "")))
            new.append(ev)
        q("INSERT OR REPLACE INTO kv VALUES ('last_scan', ?)", (datetime.now().strftime("%d.%m.%Y %H:%M"),))
        log.info("Tarama bitti: %d sonuç, %d yeni, %d rezervasyonu açılan", len(results), len(new), len(reopened))

        if first_run and new:
            log.info("İlk tarama: %d etkinlik bildirilmeden kaydedildi", len(new))
            new = []
        for ev in new:
            broadcast(format_event(ev))
        for ev in reopened:
            broadcast(format_event(ev, header="🔔 <b>Rezervasyon açıldı / yer boşaldı!</b>"))
        if notify_chat:
            send(notify_chat, f"✅ Tarama tamamlandı. {len(new)} yeni etkinlik bulundu."
                 if new else "✅ Tarama tamamlandı. Yeni etkinlik yok. (/son ile öncekileri görebilirsiniz)")
    finally:
        _scan_lock.release()


def process_updates(offset=None, timeout=50, scan_requests=None):
    """Bekleyen Telegram komutlarını işler; (yeni offset, istek başarılı mı) döndürür.
    scan_requests verilirse /tara ayrı thread başlatmaz, chat id listeye eklenir (--once modu)."""
    res = tg("getUpdates", offset=offset, timeout=timeout)
    if res:
        for upd in res.get("result", []):
            offset = upd["update_id"] + 1
            msg = upd.get("message") or upd.get("channel_post") or {}
            text = (msg.get("text") or "").strip().lower().split("@")[0]
            chat = str(msg.get("chat", {}).get("id", ""))
            if not chat:
                continue
            if text == "/start":
                q("INSERT OR IGNORE INTO subscribers VALUES (?)", (chat,))
                send(chat, "Merhaba! 👋 Bayrampaşa, Gaziosmanpaşa ve Eyüpsultan'daki (Rami Kütüphanesi dahil) "
                     "<b>0-3 yaş</b> etkinliklerini saatte bir tarayıp yenilerini buraya göndereceğim.\n\n"
                     "/tara – hemen tara\n/son – son bulunanlar\n/kaynaklar – taranan siteler\n"
                     "/stop – bildirimleri kapat")
            elif text == "/stop":
                q("DELETE FROM subscribers WHERE chat_id=?", (chat,))
                send(chat, "Bildirimler kapatıldı. Tekrar açmak için /start")
            elif text == "/tara":
                send(chat, "🔎 Tarama başlatıldı, birkaç dakika sürebilir…")
                if scan_requests is not None:
                    scan_requests.append(chat)
                else:
                    threading.Thread(target=run_scan, kwargs={"notify_chat": chat}, daemon=True).start()
            elif text == "/son":
                rows = q("SELECT url,title,reg_url,source,snippet FROM events ORDER BY found_at DESC LIMIT 10",
                         fetch=True)
                last = q("SELECT v FROM kv WHERE k='last_scan'", fetch=True)
                if not rows:
                    send(chat, "Henüz etkinlik bulunmadı." + (f"\nSon tarama: {last[0][0]}" if last else ""))
                for r in rows:
                    send(chat, format_event(dict(zip(["url", "title", "reg_url", "source", "snippet"], r)),
                                            header="📌 <b>Kayıtlı etkinlik</b>"))
            elif text == "/kaynaklar":
                lines = ["• Rami Kütüphanesi etkinlik takvimi (API)"]
                lines += [f"• {s['url']}" for s in SEED_PAGES]
                lines.append("• Google Haberler: " + ", ".join(NEWS_DISTRICTS))
                send(chat, "<b>Taranan kaynaklar</b>\n" + html.escape("\n".join(lines)))
    return offset, bool(res)


def handle_updates():
    offset = None
    while True:
        offset, ok = process_updates(offset)
        if not ok:
            time.sleep(5)


def run_once():
    """GitHub Actions gibi zamanlanmış ortamlar için: komutları işle, bir kez tara, çık."""
    row = q("SELECT v FROM kv WHERE k='tg_offset'", fetch=True)
    offset = int(row[0][0]) if row else None
    scan_requests = []
    offset, _ = process_updates(offset, timeout=0, scan_requests=scan_requests)
    run_scan(notify_chat=scan_requests[0] if scan_requests else None)
    for chat in scan_requests[1:]:
        send(chat, "✅ Tarama tamamlandı.")
    # Tarama sırasında gelen komutlar (/tara burada ayrıca tarama başlatmaz)
    offset, _ = process_updates(offset, timeout=0, scan_requests=[])
    if offset is not None:
        tg("getUpdates", offset=offset, timeout=0)  # işlenenleri Telegram tarafında onayla
        q("INSERT OR REPLACE INTO kv VALUES ('tg_offset', ?)", (str(offset),))


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  logging.FileHandler(os.path.join(BASE_DIR, "bot.log"), encoding="utf-8")],
    )
    if "--test" in sys.argv:
        # Telegram'a göndermeden sadece taramayı dener ve sonuçları ekrana yazar
        sys.stdout.reconfigure(encoding="utf-8")
        for name, fn in SOURCES:
            res = fn()
            print(f"\n===== {name}: {len(res)} eşleşme =====")
            for ev in res:
                print(f"- {ev['title']}\n  {ev['url']}\n  kayıt: {ev['reg_url']}")
        return
    if not TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN tanımlı değil. .env dosyasını doldurun.")
    if "--once" in sys.argv:
        run_once()
        return
    threading.Thread(target=handle_updates, daemon=True).start()
    log.info("Bot çalışıyor. Tarama aralığı: %d sn", SCAN_INTERVAL)
    while True:
        try:
            run_scan()
        except Exception:
            log.exception("Tarama sırasında hata")
        time.sleep(SCAN_INTERVAL)


if __name__ == "__main__":
    main()
