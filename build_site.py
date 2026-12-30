"""Versi online: tarik data, enkripsi dengan sandi, tulis situs statis ke _site/ untuk GitHub Pages.

Dijalankan GitHub Actions (.github/workflows/tarik.yml). Isi data hanya bisa dibuka dengan SITE_PASSWORD.
"""
import gzip, hashlib, hmac, json, os, struct, subprocess, tempfile, urllib.error, urllib.request, zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import app
from listener import HERE, WIB

ROUNDS = 600_000


def keys(password, salt):
    k = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ROUNDS, 64)
    return k[:32], k[32:]


def openssl(mode, data, key, iv):
    return subprocess.run(["openssl", "enc", "-aes-256-cbc", mode, "-K", key.hex(), "-iv", iv.hex()], input=data, stdout=subprocess.PIPE, check=True).stdout


def lock(obj, password):
    """LSN1 | salt | iv | AES-256-CBC(gzip(json)) | HMAC-SHA256 atas semuanya."""
    salt, iv = os.urandom(16), os.urandom(16)
    enc, mac = keys(password, salt)
    body = b"LSN1" + salt + iv + openssl("-e", gzip.compress(json.dumps(obj, ensure_ascii=False).encode()), enc, iv)
    return body + hmac.new(mac, body, hashlib.sha256).digest()


def unlock(blob, password):
    body, tag = blob[:-32], blob[-32:]
    enc, mac = keys(password, body[4:20])
    if body[:4] != b"LSN1" or not hmac.compare_digest(tag, hmac.new(mac, body, hashlib.sha256).digest()):
        raise SystemExit("Data lama tidak bisa dibuka dengan SITE_PASSWORD ini. Kembalikan sandi lama, atau jalankan dengan opsi mulai dari nol.")
    return json.loads(gzip.decompress(openssl("-d", body[36:], enc, body[20:36])))


def previous(url):
    """Situs yang sedang tayang adalah tempat penyimpanan; riwayat tidak ditaruh di repositori."""
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/data.enc", timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise  # gangguan sementara tidak boleh menghapus data yang sudah terkumpul


def restore(c, old, was):
    """was: nama baru -> nama lama, untuk proyek yang baru saja diganti namanya."""
    wanted = {p["name"] for p in c.execute("SELECT name FROM projects")}
    new_name = {b: a for a, b in was.items() if b not in wanted}
    old["projects"] = [dict(p, name=new_name.get(p["name"], p["name"])) for p in old["projects"]]
    ids = {p["id"]: p["name"] for p in old["projects"]}
    now = {p["name"]: p["id"] for p in c.execute("SELECT * FROM projects")}
    cols = app.COLS + ["fetched", "sentiment", "manual", "hidden"]
    for r in old["rows"]:
        if ids.get(r["project"]) in wanted:
            c.execute("INSERT OR IGNORE INTO mentions(project,%s) VALUES(%s)" % (",".join(cols), ",".join("?" * (len(cols) + 1))),
                      [now[ids[r["project"]]]] + [r.get(k) for k in cols])
    for p in old["projects"]:
        for x in p["audience"] if p["name"] in wanted else []:
            c.execute("REPLACE INTO audience VALUES(?,?,?,?,?,?,?)", (now[p["name"]], x["platform"], x["account"], x["metric"], x["by"], json.dumps(x["data"]), x["time"]))
    c.commit()


def settings(raw):
    """Isi secret LISTENER_PROJECTS: daftar proyek, atau {saved, projects, fixes} yang ditulis aplikasi online."""
    d = json.loads(raw or "[]")
    d = d if isinstance(d, dict) else dict(projects=d)
    projects = [app.clean_config(p) for p in d.get("projects", [])]
    if len({n for n, _ in projects}) < len(projects):
        raise ValueError("ada nama proyek yang sama")
    was = {n: p["was"] for (n, _), p in zip(projects, d.get("projects", [])) if p.get("was")}
    return projects, was, d.get("fixes") or {}, str(d.get("saved") or "")


def apply_fixes(c, fixes):
    for key, v in fixes.items():
        where = key.split("|", 1)
        if v.get("sentiment") in app.SENT:
            c.execute("UPDATE mentions SET sentiment=?, manual=1 WHERE platform=? AND ext_id=?", [v["sentiment"]] + where)
        if "hidden" in v:
            c.execute("UPDATE mentions SET hidden=? WHERE platform=? AND ext_id=?", [int(bool(v["hidden"]))] + where)
    c.commit()


def icon(n):
    """Ikon aplikasi: empat batang gelombang suara putih di atas biru tua. PNG ditulis langsung supaya tidak perlu pustaka gambar."""
    bars, w = ((.26, .13), (.42, .27), (.58, .19), (.74, .08)), .05
    out = bytearray()
    for y in range(n):
        out.append(0)
        for x in range(n):
            u, v = (x + .5) / n, (y + .5) / n
            a = max(max(0, min(1, (w - ((u - cx) ** 2 + max(0, abs(v - .5) - half) ** 2) ** .5) * n + .5)) for cx, half in bars)
            out += bytes(round(b + (f - b) * a) for b, f in zip((17, 28, 38), (255, 255, 255)))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(bytes(out), 9)) + chunk(b"IEND", b"")


def main():
    env = os.environ.get
    password = env("SITE_PASSWORD", "")
    if len(password) < 16:
        raise SystemExit("Secret SITE_PASSWORD wajib diisi, minimal 16 karakter. Datanya berada di alamat publik, jadi sandi inilah pelindungnya.")
    try:
        projects, was, fixes, saved = settings(env("LISTENER_PROJECTS", ""))
    except (ValueError, KeyError, TypeError, AttributeError) as ex:
        raise SystemExit("Secret LISTENER_PROJECTS tidak terbaca: %s" % ex)
    d1 = date.fromisoformat(env("SAMPAI") or datetime.now(WIB).date().isoformat())
    d0 = date.fromisoformat(env("DARI") or (d1 - timedelta(days=29)).isoformat())
    if d0 > d1 or (d1 - d0).days > 366:
        raise SystemExit("Periode tidak valid (maksimal 1 tahun).")
    with tempfile.TemporaryDirectory() as tmp:
        app.DB = Path(tmp) / "data.db"
        c = app.db()
        for name, cfg in projects:
            c.execute("INSERT INTO projects(name,config) VALUES(?,?)", (name, json.dumps(cfg)))
        c.commit()
        blob = None if env("MULAI_DARI_NOL") == "ya" else previous(env("SITE_URL", ""))
        if blob:
            restore(c, unlock(blob, password), was)
        dm = env("SERTAKAN_DM") == "ya"  # DM pelanggan tidak ikut versi online kecuali diminta

        def one(p):
            mine = app.db()
            try:
                return app.collect(mine, p["id"], dict(p, dm=p["dm"] and dm), d0, d1, app.SOURCES)
            finally:
                mine.close()
        with ThreadPoolExecutor(3) as pool:
            new = list(pool.map(one, app.dump(c)))
        apply_fixes(c, fixes)
        for i, p in enumerate(app.dump(c)):
            bad = sum(s[2].startswith(("Gagal", "Belum lengkap")) for s in p["run"]["status"])
            print("Proyek %d: %d mention baru, %d sumber bermasalah" % (i + 1, new[i], bad))  # log Actions publik: tanpa nama atau isi
        rows = [dict(r) for r in c.execute("SELECT * FROM mentions WHERE kind!='DM' OR ?", (dm,))]
        data = dict(projects=app.dump(c), rows=rows, made=datetime.now(timezone.utc).isoformat(),
                    keys={k: bool(env(v)) for k, v in app.KEYS.items()}, links=app.links(), saved=saved, dm=dm)
        c.close()
    write(data, password, HERE / "_site")


def write(data, password, out):
    out.mkdir(exist_ok=True)
    (out / "data.enc").write_bytes(lock(data, password))
    page = (HERE / "app.html").read_text(encoding="utf-8")
    csp = ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; '
           'connect-src \'self\' https://api.github.com https://graph.facebook.com https://graph.threads.net https://www.googleapis.com https://api.zernio.com; '
           'img-src \'self\'; manifest-src \'self\'; base-uri \'none\'; form-action \'none\'"><meta name="robots" content="noindex,nofollow">'
           '<link rel="manifest" href="manifest.webmanifest"><link rel="icon" href="icon-192.png"><link rel="apple-touch-icon" href="icon-192.png">')
    for n in (192, 512):
        (out / ("icon-%d.png" % n)).write_bytes(icon(n))
    (out / "manifest.webmanifest").write_text(json.dumps(dict(
        name="Listener", short_name="Listener", lang="id", start_url="./", scope="./", display="standalone", background_color="#111c26", theme_color="#111c26",
        icons=[dict(src="icon-%d.png" % n, sizes="%dx%d" % (n, n), type="image/png", purpose="any maskable") for n in (192, 512)])))
    page = page.replace('<meta charset="utf-8">', '<meta charset="utf-8">' + csp, 1).replace("const ONLINE=false", "const ONLINE=true", 1)
    assert "const ONLINE=true" in page
    (out / "index.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
