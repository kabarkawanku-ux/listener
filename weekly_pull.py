"""Tarik artikel berisi kata kunci untuk satu minggu (Senin-Minggu, WIB).

Pakai: python3 weekly_pull.py [YYYY-MM-DD Senin] [config]
Hasil: weekly/<Senin>/artikel.json (belum bersentimen; lihat weekly_report.py)
"""
import json, re, sys, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from listener import HERE, WIB, canonical, clean, fetch, get_gdelt, parse_date, parse_feed


def week(start=None, today=None):
    """Senin minggu lengkap terakhir, atau minggu yang diminta."""
    today = today or datetime.now(WIB).date()
    s = date.fromisoformat(start) if start else today - timedelta(days=today.weekday() + 7)
    if s.weekday() != 0:
        raise SystemExit("Tanggal mulai harus hari Senin.")
    return s, s + timedelta(days=6)


def links(page, base, pattern):
    found = [urllib.parse.urljoin(base, h) for h in re.findall(r'<a\b[^>]*?href=["\']([^"\'#]+)', page)]
    host = ".".join(urllib.parse.urlsplit(base).netloc.split(".")[-2:])
    keep = [u for u in found if re.search(pattern, u) and urllib.parse.urlsplit(u).netloc.endswith(host)
            and not re.search(r"/(tag|category|author|search)/|\?s=", u)]
    return list(dict.fromkeys(canonical(u) for u in keep))[:30]


def meta(page, *names):
    for tag in re.findall(r"<meta\b[^>]*>", page, re.I):
        a = {k.lower(): v for k, _, v in re.findall(r'([\w:-]+)\s*=\s*(["\'])(.*?)\2', tag, re.S)}
        if (a.get("property") or a.get("name") or a.get("itemprop") or "").lower() in names and a.get("content"):
            return clean(a["content"])
    return ""


def published(page):
    m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', page)
    raw = (m.group(1) if m else "") or meta(page, "article:published_time", "publishdate", "content_publisheddate",
                                            "datepublished", "pubdate", "content_date")
    raw = raw.replace("/", "-") if re.match(r"\d{4}/", raw) else raw
    return parse_date(raw) if len(raw) > 10 else None  # tanggal tanpa jam tidak dianggap jam primer


def paragraphs(page):
    page = re.sub(r"(?s)<(script|style|nav|footer|aside|header)\b.*?</\1>", " ", page)
    ps = [clean(re.sub(r"(?s)<a\b[^>]*>\s*<strong>.*?</a>", "", p)) for p in re.findall(r"(?s)<p\b[^>]*>(.*?)</p>", page)]
    return [p for p in ps if len(p) > 40 and not re.match(r"(baca juga|simak juga)", p, re.I)]


def best_title(page, title):
    title = re.sub(r"\s+[|–»-]\s+(LPP RRI|RRI\.co\.id|ANTARA News|Kompas\.com|JOGLOSEMAR NEWS|JatengOnline\.Com|Solokini).*$", "", title, flags=re.I)
    for h in re.findall(r"(?s)<h1\b[^>]*>(.*?)</h1>", page):  # og:title kadang terpotong
        h = clean(h)
        if len(h) > len(title) and h.lower().startswith(title[:30].lower()):
            return h
    return title


def examine(c, kw):
    try:
        page = fetch(c["url"]).decode("utf-8", "replace")
    except Exception as ex:
        return dict(c, error=type(ex).__name__ + ": " + str(ex)[:80], body="", hits=0)
    body = "\n".join(paragraphs(page))
    title = best_title(page, meta(page, "og:title") or c["title"])
    d = published(page)
    c = dict(c, title=title, lead=meta(page, "og:description", "description"), body=body,
             time_source="halaman" if d else ("feed" if c["published"] else ""), published=d or c["published"])
    c["hits"] = len(re.findall(re.escape(kw), title + " " + body, re.I))
    c["in_title"] = kw.lower() in title.lower()
    return c


def earlier(s, root=HERE):
    f = root / "weekly" / s.isoformat() / "artikel.json"
    return json.loads(f.read_text(encoding="utf-8"))["artikel"] if f.exists() else []


def collect(cfg, s, e, before=()):
    """Artikel berisi cfg["keyword"] yang terbit s sampai e (tanggal WIB). Kembalikan (artikel, perlu dicek, status, jumlah diperiksa)."""
    kw = cfg["keyword"]
    cfg = dict(json.loads((HERE / "media.json").read_text(encoding="utf-8")), **cfg)
    q = urllib.parse.quote(kw.lower())
    status, cand = [], {}

    def feed(f):
        return parse_feed(fetch(f[1].format(q=q)), "berita", f[0])

    def tag(t):
        base = t[1].format(q=q)
        return [dict(source=t[0], title="", url=u, published=None) for u in links(fetch(base).decode("utf-8", "replace"), base, t[2].replace("KATA", re.escape(kw.lower().replace(" ", "-"))))]
    jobs = [(f[0], feed, f) for f in cfg["search_feeds"]] + [(t[0], tag, t) for t in cfg["tag_pages"]]
    days = (datetime.now(WIB).date() - s).days + 1
    jobs.append(("GDELT", lambda _: get_gdelt([kw], days), None))

    def run(j):
        try:
            got = j[1](j[2])
            return got, [j[0], len(got), "OK" if got else "Kosong"]
        except Exception as ex:
            return [], [j[0], 0, "Gagal: %s %s" % (type(ex).__name__, str(ex)[:80])]
    with ThreadPoolExecutor(8) as pool:
        for got, st in pool.map(run, jobs):
            status.append(st)
            for g in got:
                # Buang yang jelas di luar periode; tanpa tanggal tetap diperiksa di halamannya.
                if g["published"] and not s - timedelta(days=1) <= g["published"].astimezone(WIB).date() <= e + timedelta(days=1):
                    continue
                if g["url"]:
                    cand.setdefault(g["url"], dict(source=g["source"], title=g["title"], url=g["url"], published=g["published"]))
        for a in before:  # tarikan ulang menambah, tidak pernah menghilangkan artikel
            cand.setdefault(a["url"], dict(source=a["source"], title=a["title"], url=a["url"],
                                           published=datetime.fromisoformat(a["published"])))
        done = list(pool.map(lambda c: examine(c, kw), cand.values()))
    old = {a["url"]: a for a in before}
    done = [dict(old[a["url"]], published=datetime.fromisoformat(old[a["url"]]["published"])) if a.get("error") and a["url"] in old else a for a in done]
    keep, review, seen = [], [], set()
    for a in sorted(done, key=lambda a: a["published"].isoformat() if a["published"] else ""):
        d = a["published"].astimezone(WIB) if a["published"] else None
        if d and not s <= d.date() <= e:
            continue
        a["published"] = d.isoformat() if d else ""
        key = urllib.parse.urlsplit(a["url"]).netloc + re.sub(r"\W+", "", a["title"].lower())
        if key in seen:
            continue
        seen.add(key)
        ok = d and a["hits"] and not a.get("error")
        (keep if ok else review).append(a)
    return keep, review, status, len(done)


def main(start, cfg_path):
    cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
    kw = cfg["keyword"]
    s, e = week(start)
    keep, review, status, checked = collect(cfg, s, e, earlier(s))
    out = HERE / "weekly" / s.isoformat()
    out.mkdir(parents=True, exist_ok=True)
    (out / "artikel.json").write_text(json.dumps(dict(keyword=kw, mulai=s.isoformat(), selesai=e.isoformat(),
        ditarik=datetime.now(WIB).isoformat(timespec="minutes"), sumber=status, artikel=keep, perlu_dicek=review),
        ensure_ascii=False, indent=1), encoding="utf-8")
    for x in status:
        print("%-18s %3d %s" % tuple(x))
    print("\nPeriode %s s.d. %s | diperiksa %d | masuk %d | perlu dicek %d" % (s, e, checked, len(keep), len(review)))
    for a in keep:
        print(a["published"][5:16], a["hits"], "J" if a["in_title"] else "-", a["time_source"], a["source"], "|", a["title"][:95])
    print("-- perlu dicek")
    for a in review:
        print(a["published"][5:16], a["hits"], a.get("error", ""), a["url"][:110])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None, sys.argv[2] if len(sys.argv) > 2 else HERE / "proyek.json")
