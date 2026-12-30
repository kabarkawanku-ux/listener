"""Fase 0: ambil mention dari sumber gratis, simpan ke SQLite, buat laporan.

Pakai: python3 listener.py [config.json]
"""
import csv, email.utils, html, json, os, re, sqlite3, sys, time
import urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIB = timezone(timedelta(hours=7))
UA = "Mozilla/5.0 (compatible; feed-reader/0.1)"
MAX_BYTES = 10_000_000


def fetch(url):
    if not url.startswith("https://"):
        raise ValueError("hanya https yang didukung")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("respons terlalu besar")
    return data


def clean(text):
    text = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(text or "")))
    return re.sub(r"\s+", " ", text).strip()


def parse_date(text):
    """Kembalikan waktu UTC, atau None bila tidak terbaca."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        d = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        d = None
    if d is None:
        iso = re.sub(r"\.\d+", "", text.replace("Z", "+00:00"))
        iso = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", iso)
        try:
            d = datetime.fromisoformat(iso)
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=WIB)
    return d.astimezone(timezone.utc)


def canonical(url):
    p = urllib.parse.urlsplit(url.strip())
    if p.scheme not in ("http", "https") or not p.netloc:
        return ""
    drop = ("utm_", "fbclid", "gclid")
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query)
         if not k.startswith(drop) and not (k == "source" and "medium.com" in p.netloc)]
    return urllib.parse.urlunsplit(("https", p.netloc.lower(), p.path.rstrip("/"), urllib.parse.urlencode(q), ""))


def has(term, text):
    return re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.I) is not None


def matches(brand, text):
    if not any(has(k, text) for k in brand["keywords"]):
        return False
    need = brand.get("require_any") or []
    if need and not any(has(k, text) for k in need):
        return False
    return not any(has(k, text) for k in brand.get("exclude") or [])


ID_WORDS = set("yang dan di dengan untuk dari ini itu pada adalah tidak akan atau ke juga bisa dalam oleh saat karena".split())


def looks_indonesian(text):
    """Perkiraan kasar: minimal dua kata tugas berbeda. Bahasa Melayu bisa ikut lolos."""
    return len(ID_WORDS & set(re.findall(r"\w+", text.lower()))) >= 2


def item(platform, source, title, text, url, published, author=""):
    return dict(platform=platform, source=source, title=clean(title), text=clean(text)[:500],
                url=canonical(url or ""), published=published, author=clean(author))


def parse_feed(data, platform, source):
    if b"<!ENTITY" in data:
        raise ValueError("feed berisi ENTITY, ditolak")
    out = []
    for el in ET.fromstring(data.strip()).iter():
        if el.tag.split("}")[-1] not in ("item", "entry"):
            continue
        f, link = {}, ""
        for c in el:
            tag = c.tag.split("}")[-1]
            if tag == "link":
                link = link or (c.text or "").strip() or c.get("href", "")
            else:
                f.setdefault(tag, c.text or "")
        date = parse_date(f.get("pubDate") or f.get("published") or f.get("updated") or f.get("date"))
        out.append(item(platform, source, f.get("title"),
                        f.get("description") or f.get("summary") or f.get("encoded"),
                        link, date, f.get("creator", "")))
    return out


def get_feed(feed):
    return parse_feed(fetch(feed["url"]), "berita", feed["name"])


def get_medium(term):
    tag = re.sub(r"[^\w]+", "-", term.lower()).strip("-")
    return parse_feed(fetch("https://medium.com/feed/tag/" + urllib.parse.quote(tag)), "blog", "Medium")


def get_wordpress(term):
    tag = re.sub(r"[^\w]+", "-", term.lower()).strip("-")
    d = json.loads(fetch("https://public-api.wordpress.com/rest/v1.2/read/tags/%s/posts?number=40" % urllib.parse.quote(tag)))
    return [item("blog", "WordPress.com", p.get("title"), p.get("excerpt"), p.get("URL"),
                 parse_date(p.get("date")), (p.get("author") or {}).get("name", "")) for p in d.get("posts", [])]


def get_gdelt(terms, days):
    """Satu permintaan untuk semua brand; GDELT membatasi laju permintaan."""
    q = " OR ".join('"%s"' % t for t in terms)
    q = ("(%s)" % q if len(terms) > 1 else q) + " sourcecountry:ID"
    url = "https://api.gdeltproject.org/api/v2/doc/doc?" + urllib.parse.urlencode(
        dict(query=q, mode="artlist", format="json", maxrecords=250, timespan="%dd" % days, sort="datedesc"))
    for wait in (6, 12, 0):
        try:
            raw = fetch(url)
            break
        except urllib.error.HTTPError as e:
            if e.code != 429 or not wait:
                raise
            time.sleep(wait)
    try:
        arts = json.loads(raw).get("articles", [])
    except ValueError:
        raise ValueError("GDELT: " + raw[:120].decode("utf-8", "replace"))
    out = []
    for a in arts:
        try:
            d = datetime.strptime(a["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except (KeyError, ValueError):
            d = None
        out.append(item("berita", a.get("domain", "GDELT"), a.get("title"), "", a.get("url"), d))
    return out


def get_youtube(term, days, key):
    after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    d = json.loads(fetch("https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode(
        dict(part="snippet", type="video", order="date", maxResults=50, q=term, regionCode="ID",
             relevanceLanguage="id", publishedAfter=after, key=key))))
    return [item("youtube", "YouTube", v["snippet"]["title"], v["snippet"]["description"],
                 "https://www.youtube.com/watch?v=" + v["id"]["videoId"],
                 parse_date(v["snippet"]["publishedAt"]), v["snippet"]["channelTitle"]) for v in d.get("items", [])]


def open_db(path):
    db = sqlite3.connect(str(path))
    db.execute("""CREATE TABLE IF NOT EXISTS mentions(
        brand TEXT, platform TEXT, source TEXT, title TEXT, text TEXT, url TEXT, author TEXT,
        published TEXT, fetched TEXT, title_key TEXT, UNIQUE(brand, url), UNIQUE(brand, title_key))""")
    return db


def store(db, brands, items, now, days):
    new = 0
    cutoff = now - timedelta(days=days)
    for it in items:
        if not it["url"] or not it["title"] or (it["published"] and it["published"] < cutoff):
            continue
        if it["platform"] == "blog" and not looks_indonesian(it["title"] + " " + it["text"]):
            continue
        for b in brands:
            if not matches(b, it["title"] + " " + it["text"]):
                continue
            domain = urllib.parse.urlsplit(it["url"]).netloc
            key = domain + "|" + it["author"].lower() + "|" + re.sub(r"\W+", "", it["title"].lower())
            new += db.execute("INSERT OR IGNORE INTO mentions VALUES(?,?,?,?,?,?,?,?,?,?)", (
                b["name"], it["platform"], it["source"], it["title"], it["text"], it["url"], it["author"],
                it["published"].isoformat() if it["published"] else "", now.isoformat(), key)).rowcount
    # Kebijakan YouTube: data publik tidak disimpan lebih dari 30 hari tanpa diperbarui.
    db.execute("DELETE FROM mentions WHERE platform='youtube' AND fetched < ?", ((now - timedelta(days=30)).isoformat(),))
    db.commit()
    return new


def load_env(path):
    if path.exists():
        for line in path.read_text().splitlines():
            k, sep, v = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def report(db, cfg, status, out, now):
    out.mkdir(exist_ok=True)
    since = (now - timedelta(days=cfg["days"])).isoformat()
    names = [b["name"] for b in cfg["brands"]]
    rows = [r for r in db.execute(
        "SELECT brand,platform,source,title,text,url,author,published FROM mentions "
        "WHERE published='' OR published>=? ORDER BY published DESC", (since,)) if r[0] in names]

    def safe(v):  # cegah isi mention dibaca sebagai rumus oleh Excel
        return "'" + v if v[:1] in ("=", "+", "-", "@") else v
    with open(out / "mentions.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["brand", "platform", "sumber", "judul", "cuplikan", "tautan", "penulis", "terbit_utc",
                    "relevan(ya/tidak)", "sentimen(positif/netral/negatif)"])
        w.writerows([safe(v) for v in r] + ["", ""] for r in rows)
    e = html.escape
    plats = ["berita", "blog", "youtube"]
    total = len(rows)
    h = ["<!doctype html><html lang=id><meta charset=utf-8><meta name=viewport content='width=device-width'>"
         "<title>Uji sumber data</title><style>body{font:15px/1.5 system-ui;max-width:960px;margin:32px auto;"
         "padding:0 16px;color:#1c1c1c;background:#fff}table{border-collapse:collapse;width:100%;margin:12px 0 28px}"
         "td,th{text-align:left;padding:8px;border-bottom:1px solid #ddd;vertical-align:top}small{color:#555}"
         "a{color:#0b57d0}</style><h1>Uji sumber data</h1><p>",
         e("%d hari terakhir, dibuat %s WIB." % (cfg["days"], now.astimezone(WIB).strftime("%d-%m-%Y %H:%M"))),
         "</p><h2>Jumlah mention</h2><table><tr><th>Brand<th>Berita<th>Blog<th>YouTube<th>Total<th>Porsi"]
    for n in names:
        c = [sum(r[0] == n and r[1] == p for r in rows) for p in plats]
        h.append("<tr><td>%s%s<td>%d<td>%.0f%%" % (e(n), "".join("<td>%d" % x for x in c), sum(c), 100 * sum(c) / total if total else 0))
    h.append("</table><h2>Status sumber</h2><table><tr><th>Sumber<th>Item dibaca<th>Status")
    h += ["<tr><td>%s<td>%s<td>%s" % (e(a), b, e(c)) for a, b, c in status]
    h.append("</table><h2>Mention terbaru</h2><table><tr><th>Waktu (WIB)<th>Brand<th>Mention")
    for b, p, s, t, x, u, a, d in rows[:200]:
        when = datetime.fromisoformat(d).astimezone(WIB).strftime("%d-%m-%Y %H:%M") if d else "-"
        h.append("<tr><td>%s<td>%s<td><a href=\"%s\" rel=noreferrer>%s</a><br><small>%s</small><br>%s" % (
            when, e(b), e(u, quote=True), e(t), e(" · ".join(filter(None, [p, s, a]))), e(x[:220])))
    (out / "laporan.html").write_text("".join(h) + "</table></html>", encoding="utf-8")
    return rows


def main(path):
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    load_env(HERE / ".env")
    key = os.environ.get("YOUTUBE_API_KEY", "")
    now = datetime.now(timezone.utc)
    terms = list(dict.fromkeys(k for b in cfg["brands"] for k in b["keywords"]))
    jobs = [(f["name"], get_feed, (f,)) for f in cfg["feeds"]]
    for t in terms:
        jobs += [("Medium: " + t, get_medium, (t,)), ("WordPress.com: " + t, get_wordpress, (t,))]
    jobs.append(("GDELT", get_gdelt, (terms, cfg["days"])))
    if key:
        jobs += [("YouTube: " + t, get_youtube, (t, cfg["days"], key)) for t in terms[:cfg["youtube_max_searches"]]]

    def run(job):
        try:
            got = job[1](*job[2])
            return got, (job[0], len(got), "OK" if got else "Kosong")
        except Exception as ex:  # satu sumber gagal tidak menghentikan yang lain
            msg = "%s: %s" % (type(ex).__name__, ex)
            return [], (job[0], 0, "Gagal: " + (msg.replace(key, "***") if key else msg)[:160])
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(run, jobs))
    status = [s for _, s in results]
    if not key:
        status.append(("YouTube", 0, "Dilewati: YOUTUBE_API_KEY belum diisi"))
    db = open_db(HERE / "mentions.db")
    new = store(db, cfg["brands"], [i for got, _ in results for i in got], now, cfg["days"])
    rows = report(db, cfg, status, HERE / "output", now)
    for s in status:
        print("%-28s %4d  %s" % s)
    print("\nMention baru: %d, total periode ini: %d" % (new, len(rows)))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else HERE / "config.json")
