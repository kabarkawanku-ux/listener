"""Listener: aplikasi lokal pemantau media sosial dan berita.

Pakai: python3 app.py   (atau klik dua kali "Buka Listener.command")
Hanya bisa dibuka dari komputer ini. Data tersimpan di data.db, kunci di .env.
"""
import json, os, re, sqlite3, sys, threading, urllib.request, webbrowser
from datetime import date, datetime, time, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sosmed, weekly_pull
from listener import HERE, WIB, load_env
from weekly_report import rentang

PORT = 8765
DB = HERE / "data.db"
ENV = HERE / ".env"
KEYS = {"youtube": "YOUTUBE_API_KEY", "meta": "META_ACCESS_TOKEN", "threads": "THREADS_ACCESS_TOKEN", "x": "X_BEARER_TOKEN"}
SOURCES = ("youtube", "meta", "threads", "x", "tiktok", "berita")
SENT = ("positif", "netral", "negatif")
COLS = "platform kind ext_id title text url published source author views likes comments shares followers parent parent_url matched country lang hits".split()
JOB = dict(running=False, note="", project=None)
LOCK = threading.Lock()


def db():
    c = sqlite3.connect(str(DB), timeout=20)
    c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, name TEXT UNIQUE, config TEXT);
    CREATE TABLE IF NOT EXISTS mentions(id INTEGER PRIMARY KEY, project INTEGER, %s, fetched TEXT, sentiment TEXT,
      manual INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, UNIQUE(project, platform, ext_id));
    CREATE TABLE IF NOT EXISTS runs(project INTEGER PRIMARY KEY, time TEXT, period TEXT, status TEXT);
    CREATE TABLE IF NOT EXISTS audience(project INTEGER, platform TEXT, account TEXT, metric TEXT, by TEXT, data TEXT, time TEXT,
      PRIMARY KEY(project, account, platform, metric, by));""" % ",".join(COLS))
    have = {r[1] for r in c.execute("PRAGMA table_info(mentions)")}
    if "hits" not in have:  # basis data versi lama
        for k in ("country", "lang", "hits"):
            c.execute("ALTER TABLE mentions ADD COLUMN %s" % k)
        words = {r["id"]: json.loads(r["config"])["keywords"] for r in c.execute("SELECT * FROM projects")}
        for r in c.execute("SELECT * FROM mentions").fetchall():
            t = r["title"] + " " + r["text"]
            c.execute("UPDATE mentions SET country='', lang=?, hits=? WHERE id=?", (sosmed.language(t), json.dumps(find_hits(words.get(r["project"], []), r)), r["id"]))
        c.commit()
    return c


def find_hits(keywords, r):
    """Kata kunci mana yang disebut; komentar tanpa kata kunci mengikuti konten induknya."""
    for t in (r["title"] + " " + r["text"], r["parent"]):
        got = [k for k in keywords if sosmed.matched([k], t)]
        if got:
            return got
    return list(keywords) if len(keywords) == 1 else []


def save(c, pid, rows, now, keywords=()):
    """Tambah atau perbarui; koreksi sentimen dan status sembunyi dari pengguna tidak pernah ditimpa. Kembalikan jumlah baru."""
    before = c.execute("SELECT count(*) FROM mentions").fetchone()[0]
    for r in rows:
        r = dict(r, published=r["published"].astimezone(timezone.utc).isoformat() if r["published"] else "")
        if not r["published"] or not r["ext_id"]:
            continue
        text = r["title"] + " " + r["text"]
        # Balasan pemilik kanal bukan pendapat publik, jadi tidak diberi nilai positif atau negatif.
        s = r.get("sentiment") or ("netral" if r["kind"] == "balasan kreator" else sosmed.sentiment(text))
        r["lang"] = r["lang"] or sosmed.language(text)
        old = c.execute("SELECT hits FROM mentions WHERE project=? AND platform=? AND ext_id=?", (pid, r["platform"], r["ext_id"])).fetchone()
        r["hits"] = json.dumps(sorted(set(r["hits"] or find_hits(keywords, r)) | set(json.loads(old["hits"] or "[]") if old else [])))
        c.execute("INSERT INTO mentions(project,%s,fetched,sentiment,manual) VALUES(%s) ON CONFLICT(project,platform,ext_id) DO UPDATE SET %s,"
                  "fetched=excluded.fetched, sentiment=CASE WHEN manual THEN sentiment ELSE excluded.sentiment END" % (
                      ",".join(COLS), ",".join("?" * (len(COLS) + 4)),
                      ",".join("%s=excluded.%s" % (k, k) for k in COLS if k not in ("platform", "ext_id"))),
                  [pid] + [r[k] for k in COLS] + [now.isoformat(), s, int(bool(r.get("sentiment")))])
    # Kebijakan YouTube: data publik tidak disimpan lebih dari 30 hari tanpa diperbarui.
    c.execute("DELETE FROM mentions WHERE platform='youtube' AND fetched<?", ((now - timedelta(days=30)).isoformat(),))
    c.commit()
    return c.execute("SELECT count(*) FROM mentions").fetchone()[0] - before


def excerpt(a, keywords):
    """Kutipan di sekitar kata kunci, supaya terlihat mengapa artikel ini masuk."""
    lead = a.get("lead") or ""
    text = a["body"]
    m = re.search("|".join(map(re.escape, keywords)), text, re.I)
    if not m or any(k.lower() in lead.lower() for k in keywords):
        return lead or text[:400]
    lo, hi = max(0, m.start() - 160), min(len(text), m.end() + 160)
    return (lead + "\n" if lead else "") + "…" + text[lo:hi].strip() + "…"


def news_rows(arts, keywords):
    out = []
    for a in arts:
        d = a["published"] if isinstance(a["published"], datetime) else datetime.fromisoformat(a["published"])
        out.append(sosmed.row("berita", "artikel", a["url"], excerpt(a, keywords), a["url"], d, title=a["title"],
                              source=a["source"], sentiment=a.get("sentiment"), hits=list(keywords)))
    return out


def collect(c, pid, cfg, d0, d1, sources, note=lambda s: None):
    """Tarik semua sumber lalu simpan. Dipakai aplikasi lokal dan versi online. Kembalikan jumlah mention baru."""
    run = sosmed.Run(note)
    a, b = (datetime.combine(d, time(), WIB).astimezone(timezone.utc) for d in (d0, d1 + timedelta(days=1)))
    kw, key = cfg["keywords"], {k: os.environ.get(v) for k, v in KEYS.items()}
    now = datetime.now(timezone.utc)

    def use(name, label, fn):
        if name in sources:
            if key[name]:
                fn()
            else:
                run.status.append([label, 0, "Dilewati: kunci belum diisi"])
    use("youtube", "YouTube", lambda: sosmed.youtube(run, kw, cfg.get("channels", []), a, min(b, now), key["youtube"]))
    use("meta", "Facebook dan Instagram", lambda: sosmed.meta(run, cfg, a, b, key["meta"]))
    use("threads", "Threads", lambda: sosmed.threads_app(run, kw, a, b, key["threads"]))
    if cfg.get("x_max"):
        # Lanjutkan dari posting terakhir supaya posting yang sama tidak dibayar dua kali.
        last = c.execute("SELECT max(published) m FROM mentions WHERE project=? AND platform='x'", (pid,)).fetchone()["m"]
        start = max(a, datetime.fromisoformat(last) + timedelta(seconds=1)) if last else a
        use("x", "X", lambda: sosmed.x_search(run, kw, start, b, key["x"], cfg["x_max"]))
    elif "x" in sources:
        run.status.append(["X", 0, "Dimatikan: batas posting berbayar masih 0"])
    if "tiktok" in sources:
        if cfg.get("tiktok"):
            sosmed.tiktok(run, kw, cfg["tiktok"], a, b)
        else:
            run.status.append(["TikTok", 0, "Belum ada tautan video yang didaftarkan"])
    if "berita" in sources:
        def news(k):
            arts, _, st, _ = weekly_pull.collect(dict(keyword=k), d0, d1)
            bad = [x[0] for x in st if x[2].startswith("Gagal")]
            return news_rows(arts, [k]), "OK, tetapi gagal dibaca: " + ", ".join(bad) if bad else ""
        for k in kw:
            run.step("Berita: " + k, news, k)
    new = save(c, pid, run.rows, now, kw)
    for x in run.audience:
        c.execute("REPLACE INTO audience VALUES(?,?,?,?,?,?,?)", (pid, x["platform"], x["account"], x["metric"], x["by"], json.dumps(x["data"]), now.isoformat()))
    for x in run.status:  # jangan pernah menampilkan kunci dalam pesan galat
        for v in filter(None, key.values()):
            x[2] = re.sub(r"\b(EAA|TH[A-Z]|sk_|zrk_)\w{16,}", "***", x[2].replace(v, "***"))
    c.execute("REPLACE INTO runs VALUES(?,?,?,?)", (pid, now.isoformat(), rentang(d0, d1), json.dumps(run.status)))
    c.commit()
    return new


def pull(pid, cfg, d0, d1, sources):
    try:
        c = db()
        new = collect(c, pid, cfg, d0, d1, sources, lambda s: JOB.update(note=s))
        c.close()
        JOB.update(note="Selesai. %d mention baru." % new)
    except Exception as ex:
        JOB.update(note="Gagal: %s: %s" % (type(ex).__name__, str(ex)[:200]))
    finally:
        JOB["running"] = False


def set_key(name, value):
    value = value.strip()
    if not re.fullmatch(r"[\w\-.|%]{0,40000}", value):
        raise ValueError("Kunci memuat karakter yang tidak dikenal")
    var = KEYS[name]
    lines = [l for l in (ENV.read_text().splitlines() if ENV.exists() else []) if l.partition("=")[0].strip() != var]
    fd = os.open(str(ENV), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines + ["%s=%s" % (var, value)]) + "\n")
    os.chmod(str(ENV), 0o600)
    os.environ[var] = value


def clean_config(p):
    lst = lambda k, n=20: list(dict.fromkeys(x.strip() for x in p.get(k) or [] if isinstance(x, str) and x.strip()))[:n]
    cfg = dict(keywords=lst("keywords"), channels=lst("channels"), pages=lst("pages"),
               hashtags=[re.sub(r"[^\w]", "", h).lower() for h in lst("hashtags")], dm=bool(p.get("dm")),
               tiktok=lst("tiktok", 300), x_max=max(0, min(1000, int(p.get("x_max") or 0))))
    if not p.get("name", "").strip() or not cfg["keywords"]:
        raise ValueError("Nama proyek dan minimal satu kata kunci wajib diisi")
    return p["name"].strip()[:80], cfg


def links():
    """Nama akun yang terhubung, tanpa tokennya."""
    out = {}
    for k, v in KEYS.items():
        try:
            d = sosmed.unpack(os.environ.get(v))
        except ValueError:
            d = None
        if d and d.get("zernio"):
            out[k] = [{x: u.get(x, "") for x in ("id", "name", "platform")} for u in d["zernio"]["accounts"]]
        elif d and k == "meta":
            out[k] = [dict(id=p["id"], name=p["name"], ig=(p.get("instagram_business_account") or {}).get("username", "")) for p in d["pages"]]
        elif d:
            out[k] = {x: d.get(x, "") for x in ("user", "until")}
    return out


def dump(c):
    """Semua yang dibutuhkan halaman, tanpa kunci."""
    runs = {r["project"]: dict(time=r["time"], period=r["period"], status=json.loads(r["status"])) for r in c.execute("SELECT * FROM runs")}
    aud = {}
    for r in c.execute("SELECT * FROM audience"):
        aud.setdefault(r["project"], []).append(dict(r, data=json.loads(r["data"])))
    drop = ("search_feeds", "tag_pages")
    stats = {r["project"]: dict(r) for r in c.execute("SELECT project, count(*) n, sum(sentiment='positif') positif, sum(sentiment='negatif') negatif FROM mentions WHERE hidden=0 GROUP BY project")}
    return [dict({k: v for k, v in json.loads(p["config"]).items() if k not in drop}, id=p["id"], name=p["name"], run=runs.get(p["id"]), audience=aud.get(p["id"], []),
                 stats=stats.get(p["id"]) or dict(n=0, positif=0, negatif=0))
            for p in c.execute("SELECT * FROM projects ORDER BY id")]


# ---------- Server ----------
class Handler(BaseHTTPRequestHandler):
    server_version = "Listener"

    def log_message(self, *a):
        pass

    def send(self, body, ctype="application/json; charset=utf-8", code=200, name=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self' https://graph.facebook.com https://www.googleapis.com https://api.zernio.com; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if name:
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % name)
        self.end_headers()
        self.wfile.write(body)

    def guard(self):
        """Tolak situs lain yang mencoba memakai aplikasi ini lewat browser."""
        port = self.server.server_address[1]
        ok = self.headers.get("Host") in ("127.0.0.1:%d" % port, "localhost:%d" % port)
        if self.command == "POST" or self.path.startswith("/api"):
            ok = ok and self.headers.get("X-Listener") == "1"
        if not ok:
            self.send({"error": "ditolak"}, code=403)
        return ok

    def do_GET(self):
        if not self.guard():
            return
        if self.path.split("?")[0] == "/":
            return self.send((HERE / "app.html").read_bytes(), "text/html; charset=utf-8")
        if self.path != "/api/state":
            return self.send({"error": "tidak ditemukan"}, code=404)
        c = db()
        self.send(dict(app="listener", projects=dump(c), keys={k: bool(os.environ.get(v)) for k, v in KEYS.items()}, job=JOB, links=links(),
                       today=datetime.now(WIB).date().isoformat()))
        c.close()

    def do_POST(self):
        if not self.guard():
            return
        c = db()
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n > 5_000_000:
                raise ValueError("permintaan terlalu besar")
            p = json.loads(self.rfile.read(n) or b"{}")
            fn = {"/api/mentions": self.mentions, "/api/project": self.project, "/api/keys": self.keys, "/api/pull": self.pull,
                  "/api/mention": self.mention, "/api/delete": self.delete}.get(self.path)
            if not fn:
                return self.send({"error": "tidak ditemukan"}, code=404)
            fn(c, p)
        except (ValueError, KeyError, TypeError, sqlite3.IntegrityError) as ex:
            self.send({"error": "Nama proyek sudah dipakai" if isinstance(ex, sqlite3.IntegrityError) else str(ex)}, code=400)
        finally:
            c.close()

    @staticmethod
    def period(p):
        a, b = date.fromisoformat(p["from"]), date.fromisoformat(p["to"])
        if a > b or (b - a).days > 366:
            raise ValueError("Periode tidak valid (maksimal 1 tahun)")
        return a, b

    def rows(self, c, p):
        a, b = self.period(p)
        lo, hi = (datetime.combine(d, time(), WIB).astimezone(timezone.utc).isoformat() for d in (a, b + timedelta(days=1)))
        return [dict(r) for r in c.execute("SELECT * FROM mentions WHERE project=? AND hidden=0 AND published>=? AND published<? ORDER BY published DESC", (p["project"], lo, hi))]

    def mentions(self, c, p):
        self.send(self.rows(c, p))

    def project(self, c, p):
        name, cfg = clean_config(p)
        if p.get("id"):
            old = c.execute("SELECT config FROM projects WHERE id=?", (p["id"],)).fetchone()
            cfg = dict(json.loads(old["config"]), **cfg)
            c.execute("UPDATE projects SET name=?, config=? WHERE id=?", (name, json.dumps(cfg), p["id"]))
            pid = p["id"]
        else:
            pid = c.execute("INSERT INTO projects(name,config) VALUES(?,?)", (name, json.dumps(cfg))).lastrowid
        c.commit()
        self.send({"id": pid})

    def delete(self, c, p):
        with LOCK:
            if JOB["running"] and JOB["project"] == p["project"]:
                raise ValueError("Tunggu penarikan data proyek ini selesai dulu")
            for t in ("mentions", "runs", "audience"):
                c.execute("DELETE FROM %s WHERE project=?" % t, (p["project"],))
            c.execute("DELETE FROM projects WHERE id=?", (p["project"],))
            c.commit()
        self.send({"ok": True})

    def keys(self, c, p):
        set_key(p["name"], p["value"])
        self.send({"ok": True})

    def pull(self, c, p):
        a, b = self.period(p)
        cfg = json.loads(c.execute("SELECT config FROM projects WHERE id=?", (p["project"],)).fetchone()["config"])
        with LOCK:
            if JOB["running"]:
                raise ValueError("Penarikan lain masih berjalan")
            JOB.update(running=True, note="Memulai", project=p["project"])
        threading.Thread(target=pull, args=(p["project"], cfg, a, b, [x for x in p["sources"] if x in SOURCES]), daemon=True).start()
        self.send({"ok": True})

    def mention(self, c, p):
        if "sentiment" in p:
            if p["sentiment"] not in SENT:
                raise ValueError("sentimen tidak dikenal")
            c.execute("UPDATE mentions SET sentiment=?, manual=1 WHERE id=?", (p["sentiment"], p["id"]))
        if "hidden" in p:
            c.execute("UPDATE mentions SET hidden=? WHERE id=?", (int(bool(p["hidden"])), p["id"]))
        c.commit()
        self.send({"ok": True})


def seed(c):
    """Isi pertama kali: proyek dari proyek.json beserta laporan mingguan yang sudah ada."""
    if c.execute("SELECT 1 FROM projects").fetchone() or not (HERE / "proyek.json").exists():
        return
    base = json.loads((HERE / "proyek.json").read_text(encoding="utf-8"))
    cfg = dict(keywords=[base["keyword"]], channels=[], pages=[], hashtags=base.get("hashtags", []), dm=True, tiktok=[], x_max=0)
    pid = c.execute("INSERT INTO projects(name,config) VALUES(?,?)", (base["judul"], json.dumps(cfg))).lastrowid
    for f in sorted((HERE / "weekly").glob("*/artikel.json")):
        arts = json.loads(f.read_text(encoding="utf-8"))["artikel"]
        an = f.with_name("analisis.json")
        info = json.loads(an.read_text(encoding="utf-8"))["artikel"] if an.exists() else {}
        save(c, pid, news_rows([dict(x, sentiment=info.get(x["url"], {}).get("sentimen")) for x in arts], cfg["keywords"]), datetime.now(timezone.utc))
    c.commit()


def main():
    url = "http://localhost:%d/" % PORT  # Facebook hanya menerima localhost, bukan 127.0.0.1
    load_env(ENV)
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        try:
            req = urllib.request.Request(url + "api/state", headers={"X-Listener": "1"})
            same = json.loads(urllib.request.urlopen(req, timeout=3).read()).get("app") == "listener"
        except Exception:
            same = False
        if not same:
            raise SystemExit("Port %d dipakai aplikasi lain. Tutup aplikasi itu lalu coba lagi." % PORT)
        print("Listener sudah berjalan di", url)
        return "--no-open" in sys.argv or webbrowser.open(url)
    c = db()
    seed(c)
    c.close()
    os.chmod(str(DB), 0o600)
    print("Listener berjalan di %s\nBiarkan jendela ini terbuka. Tekan Control+C untuk berhenti." % url, flush=True)
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
