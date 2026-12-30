"""Versi online: tarik data, enkripsi dengan sandi, tulis situs statis ke _site/ untuk GitHub Pages.

Dijalankan GitHub Actions (.github/workflows/tarik.yml). Isi data hanya bisa dibuka dengan SITE_PASSWORD.
"""
import gzip, hashlib, hmac, json, os, subprocess, tempfile, urllib.error, urllib.request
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


def restore(c, old, wanted):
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


def main():
    env = os.environ.get
    password = env("SITE_PASSWORD", "")
    if len(password) < 16:
        raise SystemExit("Secret SITE_PASSWORD wajib diisi, minimal 16 karakter. Datanya berada di alamat publik, jadi sandi inilah pelindungnya.")
    try:
        projects = [app.clean_config(p) for p in json.loads(env("LISTENER_PROJECTS", "") or "[]")]
    except ValueError as ex:
        raise SystemExit("Secret LISTENER_PROJECTS tidak terbaca: %s" % ex)
    if not projects:
        raise SystemExit("Secret LISTENER_PROJECTS belum diisi. Salin dari Pengaturan di aplikasi Listener.")
    d1 = date.fromisoformat(env("SAMPAI") or datetime.now(WIB).date().isoformat())
    d0 = date.fromisoformat(env("DARI") or (d1 - timedelta(days=29)).isoformat())
    if d0 > d1 or (d1 - d0).days > 366:
        raise SystemExit("Periode tidak valid (maksimal 1 tahun).")
    with tempfile.TemporaryDirectory() as tmp:
        app.DB = Path(tmp) / "data.db"
        c = app.db()
        for name, cfg in projects:
            if env("SERTAKAN_DM") != "ya":
                cfg["dm"] = False  # DM pelanggan tidak ikut versi online kecuali diminta
            c.execute("INSERT INTO projects(name,config) VALUES(?,?)", (name, json.dumps(cfg)))
        c.commit()
        blob = None if env("MULAI_DARI_NOL") == "ya" else previous(env("SITE_URL", ""))
        if blob:
            restore(c, unlock(blob, password), {n for n, _ in projects})
        for i, p in enumerate(app.dump(c), 1):
            new = app.collect(c, p["id"], p, d0, d1, app.SOURCES)
            bad = sum(s[2].startswith(("Gagal", "Belum lengkap")) for s in app.dump(c)[i - 1]["run"]["status"])
            print("Proyek %d: %d mention baru, %d sumber bermasalah" % (i, new, bad))  # log Actions publik: tanpa nama atau isi
        rows = [dict(r) for r in c.execute("SELECT * FROM mentions WHERE kind!='DM' OR ?", (env("SERTAKAN_DM") == "ya",))]
        data = dict(projects=app.dump(c), rows=rows, made=datetime.now(timezone.utc).isoformat(),
                    keys={k: bool(env(v)) for k, v in app.KEYS.items()})
        c.close()
    write(data, password, HERE / "_site")


def write(data, password, out):
    out.mkdir(exist_ok=True)
    (out / "data.enc").write_bytes(lock(data, password))
    page = (HERE / "app.html").read_text(encoding="utf-8")
    csp = ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; '
           'connect-src \'self\'; base-uri \'none\'; form-action \'none\'"><meta name="robots" content="noindex,nofollow">')
    page = page.replace('<meta charset="utf-8">', '<meta charset="utf-8">' + csp, 1).replace("const ONLINE=false", "const ONLINE=true", 1)
    assert "const ONLINE=true" in page
    (out / "index.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
