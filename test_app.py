import base64, io, json, os, tempfile, threading, unittest, urllib.error, urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
import app, build_site, sosmed

A, B = datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 31, tzinfo=timezone.utc)
ONLY_OWN, XQ = 0, []
T1 = "2026-12-20T03:00:00Z"
PAGE = {"id": "10", "name": "Pura Contoh", "access_token": "PT", "instagram_business_account": {"id": "20", "username": "pura"}}


def signed(**d):
    return "LS1." + base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


def snip(id, text):
    return {"id": id, "snippet": {"textOriginal": text, "publishedAt": T1, "authorDisplayName": "Ani", "likeCount": 2}}


def fake(endpoint, headers, **p):
    path = endpoint.split("/v3/")[-1].split("/v24.0/")[-1].split("/v1.0/")[-1]
    if path == "search":
        return {"items": [{"id": {"videoId": "v1"}}, {"id": {"videoId": "v2"}}]}
    if path == "videos":
        v = lambda i, t: {"id": i, "snippet": {"title": t, "description": "", "publishedAt": T1, "channelTitle": "K", "channelId": "c"},
                          "statistics": {"viewCount": "9", "commentCount": "2"}, "liveStreamingDetails": {"activeLiveChatId": "L"}}
        return {"items": [v("v1", "Tari di Kopikita"), v("v2", "Tidak relevan")]}
    if path == "channels":
        return {"items": [{"id": "c", "statistics": {"subscriberCount": "77"}}]}
    if path == "commentThreads":
        return {"items": [{"snippet": {"videoId": "v1", "topLevelComment": snip("k1", "Bagus sekali")}, "replies": {"comments": [snip("k2", "kopikita tidak bagus"), dict(snip("k3", "makasih, bagus"), snippet=dict(snip("k3", "makasih, bagus")["snippet"], authorChannelId={"value": "c"}))]}}]}
    if path == "liveChat/messages":
        return {"items": [{"id": "l1", "snippet": {"displayMessage": "halo", "publishedAt": T1}, "authorDetails": {"displayName": "Budi"}}]}
    if path == "me":
        return {"id": "1", "username": "saya"}
    if path == "keyword_search":
        return {"data": [{"id": "th1", "text": "ngopi di Kopikita", "username": "gita", "permalink": "https://t/1", "timestamp": T1},
                         {"id": "th2", "text": "Kopikita promo", "username": "saya", "timestamp": T1}][ONLY_OWN:]}
    if path == "me/mentions":
        return {"data": []}
    if path in ("me/threads_insights", "20/insights"):
        if p["breakdown"] != "age":
            raise sosmed.ApiError("tidak ada")
        return {"data": [{"total_value": {"breakdowns": [{"results": [{"dimension_values": ["25-34"], "value": 7}]}]}}]}
    if path.endswith("tweets/search/recent"):
        XQ.append(p)
        return {"data": [{"id": "x%d" % (len(XQ) * 10 + i), "text": "Kopikita", "created_at": T1, "lang": "in", "public_metrics": {"like_count": 3}} for i in range(10)], "meta": {"next_token": "n"}}
    if path.endswith("/oembed"):
        return {"title": "Ngopi #kopikita", "author_name": "hani"}
    if path == "me/accounts":
        return {"data": [PAGE, {"id": "99", "name": "Klien Lain", "access_token": "X"}]}
    assert headers["Authorization"] == "Bearer PT", path
    if path == "10/feed":
        return {"data": [{"id": "p", "message": "Jadwal", "created_time": T1, "permalink_url": "https://f/p", "from": {"id": "10"}, "comments": {"data": [
            {"id": "f1", "message": "Kapan buka?", "created_time": T1, "from": {"id": "5", "name": "Cici"}}, {"id": "f2", "message": "Besok", "created_time": T1, "from": {"id": "10"}}]}}]}
    if path == "10/tagged":
        raise sosmed.ApiError("izin kurang", "10")
    if path == "20/media":
        return {"data": [{"id": "m", "caption": "Foto", "permalink": "https://i/m", "timestamp": T1, "comments": {"data": [
            {"id": "i1", "text": "indah", "timestamp": T1, "username": "dedi", "replies": {"data": [{"id": "i2", "text": "makasih", "timestamp": T1, "username": "pura"}]}}]}}]}
    if path == "20/tags":
        return {"data": [{"id": "t", "caption": "di pura", "permalink": "https://i/t", "timestamp": T1, "username": "eka"}]}
    if path == "10/conversations":
        n = p["platform"]
        return {"data": [{"id": n, "updated_time": T1, "messages": {"data": [{"id": n + "1", "message": "tiket Kopikita?", "created_time": T1, "from": {"id": "7", "name": "Fani"}},
                {"id": n + "2", "message": "rahasia lain", "created_time": T1, "from": {"id": "7"}}, {"id": n + "3", "message": "Kopikita buka", "created_time": T1, "from": {"id": "10"}}]}}]}
    if path == "ig_hashtag_search":
        return {"data": [{"id": "H"}]}
    if path.startswith("H/"):
        return {"data": [{"id": "h1", "caption": "#x", "permalink": "https://i/h", "timestamp": T1}]}
    raise AssertionError(path)


class Collect(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(sosmed, "call", fake); p.start(); self.addCleanup(p.stop)
        self.run_ = sosmed.Run()

    def ids(self):
        return {r["ext_id"]: r for r in self.run_.rows}

    def test_youtube(self):
        sosmed.youtube(self.run_, ["kopikita"], [], A, B, "k")
        r = self.ids()
        self.assertEqual(set(r), {"v1", "k1", "k2", "k3", "l1"})
        self.assertEqual((r["v1"]["views"], r["v1"]["followers"], r["k1"]["matched"], r["k2"]["matched"]), (9, 77, 0, 1))
        self.assertEqual((r["k3"]["kind"], r["v1"]["hits"]), ("balasan kreator", ["kopikita"]))

    def test_meta(self):
        sosmed.meta(self.run_, dict(keywords=["kopikita"], pages=["pura contoh"], hashtags=["x"], dm=True), A, B, "UT")
        self.assertEqual(set(self.ids()), {"f1", "i1", "t", "messenger1", "instagram1", "h1"})
        self.assertIn("izin kurang", dict((s[0], s[2]) for s in self.run_.status)["Facebook: tag Pura Contoh"])

    def test_meta_needs_page_choice(self):
        sosmed.meta(self.run_, dict(keywords=["x"], pages=[]), A, B, "UT")
        self.assertEqual(self.run_.rows, [])
        self.assertIn("Klien Lain", self.run_.status[0][2])

    def test_threads(self):
        global ONLY_OWN
        sosmed.threads_app(self.run_, ["kopikita"], A, B, "t")
        self.assertEqual(set(self.ids()), {"th1"})
        self.assertEqual(self.run_.audience[0]["data"], [["25-34", 7]])
        ONLY_OWN = 1
        self.addCleanup(globals().update, ONLY_OWN=0)
        r = sosmed.Run(); sosmed.threads_app(r, ["kopikita"], A, B, "t")
        self.assertIn("belum disetujui", r.status[0][2])

    def test_x_stops_at_paid_limit(self):
        XQ.clear()
        now = datetime.now(timezone.utc)
        sosmed.x_search(self.run_, ["kopikita"], now - timedelta(days=30), now, "t", 20)
        self.assertEqual((len(self.run_.rows), len(XQ)), (20, 2))

    def test_tiktok(self):
        vid = str(int(datetime(2026, 12, 20, tzinfo=timezone.utc).timestamp()) << 32)
        sosmed.tiktok(self.run_, ["kopikita"], ["https://www.tiktok.com/@a/video/%s?x=1" % vid, "https://jahat.test/1"], A, B)
        r = self.ids()[vid]
        self.assertEqual((r["published"].day, r["matched"], self.run_.status[0][2]), (20, 1, "1 tautan tidak terbaca"))

    def test_language(self):
        for t, l in (("tempat ini bagus dan bersih", "id"), ("aku wong solo", "jv"), ("what a place for you", "en"), ("ok", "")):
            self.assertEqual(sosmed.language(t), l)

    def test_sentiment(self):
        for t, s in (("tempatnya bagus", "positif"), ("tidak bagus", "negatif"), ("tidak mengecewakan", "positif"), ("buka jam berapa", "netral")):
            self.assertEqual(sosmed.sentiment(t), s)


def zfake(limit_once=[], **change):
    """Tiruan API Zernio menurut dokumentasi v2. change: jawaban pengganti atau galat per alamat."""
    acc = lambda i, p, u, **k: dict(dict(id=i, platform=p, username=u, displayName=u.title(), status="connected", needsReconnection=False), **k)
    done = dict(nextCursor=None, hasMore=False)
    com = lambda i, text, who="ani", at=T1, **k: dict(dict(id="z:" + i, platformCommentId=i, message=text, createdTime=at, likeCount=3, url=None, replies=[],
                                                      **{"from": dict(username=who, name=who, isOwner=who == "kopi")}), **k)

    def answer(endpoint, headers, **p):
        assert headers == {"Authorization": "Bearer sk_uji"} and "sk_uji" not in endpoint + json.dumps(p)
        path = endpoint.split("/v2/")[1]
        if limit_once:
            raise limit_once.pop()
        if path in change:
            if isinstance(change[path], Exception):
                raise change[path]
            return change[path]
        if path == "accounts":
            return dict(data=[acc("z1", "instagram", "kopi"), acc("z2", "facebook", "kopikita"), acc("z3", "tiktok", "kopi", needsReconnection=True), acc("z4", "linkedin", "kopi")], pagination=done)
        if path == "comments/posts":
            assert p["since"] == "2026-09-02T00:00:00Z"
            post = dict(id="p-" + p["accountId"], content="Menu baru", permalink="https://ig/p", createdTime=T1, commentCount=4)
            return dict(data=[post, dict(post, id="kosong", commentCount=0), dict(post, id="iklan", isAd=True)], pagination=done, meta=dict(failedAccounts=[]))
        if path == "comments":
            if p.get("parentCommentId"):
                return dict(data=[com(p["accountId"] + "r1", "balasan satu"), com(p["accountId"] + "r2", "balasan dua")], pagination=done)
            if not p.get("cursor"):
                return dict(data=[com(p["accountId"] + "c1", "Kopikita enak", repliesHasMore=True), com(p["accountId"] + "c2", "terima kasih", "kopi")], pagination=dict(nextCursor="2", hasMore=True))
            return dict(data=[com(p["accountId"] + "c3", "lama", at="2026-10-01T00:00:00Z"), com(p["accountId"] + "c4", None), com(p["accountId"] + "c5", "dua kali"), com(p["accountId"] + "c5", "dua kali")], pagination=done)
        if path == "accounts/z1/mentions":
            return dict(data=[dict(id="t1", caption="bareng kopi", username="budi", permalink="https://ig/t1", timestamp=T1, likeCount=5, commentsCount=1), dict(id="t0", caption="lama", timestamp="2026-01-01T00:00:00Z")], pagination=done)
        if path == "accounts/z2/mentions":
            return dict(data=[dict(id=p["type"], message="Halo Kopikita", createdTime=T1, permalinkUrl="https://fb/1", **{"from": {"name": "Cici"}})], pagination=done)
        if path.startswith("accounts/z1/hashtags/"):
            m = dict(id="h1", caption="#kopikita ramai", permalink="https://ig/h1", timestamp=T1, likeCount=9, commentsCount=2)
            return dict(topMedia=[m], recentMedia=[m, dict(m, id="h2")])
        if path == "metrics/insights":
            return dict(data=[dict(breakdown=b, dimension=v, metrics=dict(follower_demographics=n)) for b, v, n in (("age", "25-34", .456), ("age", "18-24", .3), ("city", "Solo", None))], meta=dict(units=dict(follower_demographics="share")))
        raise AssertionError(path)
    return answer


class Zernio(unittest.TestCase):
    def pull(self, fn, **project):
        run = sosmed.Run()
        with mock.patch("sosmed.call", fn), mock.patch("sosmed.sleep") as self.sleep:
            sosmed.meta(run, dict(dict(keywords=["Kopikita"], pages=["z1", "z2", "z3"], hashtags=[]), **project), A, B, signed(zernio=dict(key="sk_uji", accounts=[])))
        self.status = {s[0]: s[2] for s in run.status}
        return run, {(r["platform"], r["kind"], r["ext_id"]) for r in run.rows}

    def test_everything_is_read(self):
        run, got = self.pull(zfake())
        want = {(p, k, z + c) for p, z in (("instagram", "z1"), ("facebook", "z2")) for k, c in (("komentar", "c1"), ("komentar", "c5"), ("balasan", "r1"), ("balasan", "r2"))}
        want |= {("instagram", "tag", "t1"), ("facebook", "tag", "tagged"), ("facebook", "posting", "visitor"), ("instagram", "hashtag", "h1"), ("instagram", "hashtag", "h2")}
        self.assertEqual(got, want)
        self.assertEqual(len(run.rows), len(want))
        r = [x for x in run.rows if x["ext_id"] == "z1c1"][0]
        self.assertEqual((r["source"], r["author"], r["likes"], r["parent"], r["url"], r["matched"]), ("@kopi", "ani", 3, "Menu baru", "https://ig/p", 1))
        self.assertIn(dict(platform="instagram", account="@kopi", metric="follower_demographics", by="age", data=[["25-34", 45.6], ["18-24", 30.0]]), run.audience)
        self.assertIn("Hubungkan ulang", self.status["TikTok: @kopi"])
        self.assertNotIn("LinkedIn", json.dumps(run.status))

    def test_only_chosen_accounts(self):
        run, got = self.pull(zfake(), pages=["z2"])
        self.assertEqual({p for p, _, _ in got}, {"facebook"})
        run, got = self.pull(zfake(), pages=[])
        self.assertFalse(got)
        self.assertIn("Tersedia: Instagram @kopi, Facebook Kopikita", self.status["Akun terhubung"])

    def test_limits_and_refusals(self):
        E = sosmed.ApiError
        self.pull(zfake(limit_once=[E("pelan", "rate_limited", 429, 7)]))
        self.sleep.assert_called_once_with(7)
        self.pull(zfake(accounts=E("Invalid API key", "invalid_credentials", 401)))
        self.assertIn("kunci Zernio ditolak", self.status["Akun lewat Zernio"])
        run, got = self.pull(zfake(**{"accounts/z1/hashtags/kopikita": E("Connect this account with Facebook Login", "x", 400), "accounts/z1/mentions": E("Budget used", "rate_limited", 429, 400000),
                                      "metrics/insights": E("Too few", "tiktok_insufficient_followers", 400), "comments": E("Not found", "post_not_found", 404)}))
        self.assertEqual(self.status["Instagram: #kopikita"], "Belum tersedia: hubungkan Instagram lewat login Facebook")
        self.assertEqual(self.status["Instagram: tag @kopi"], "Gagal: Budget used")
        self.assertEqual(self.status["Instagram: demografi @kopi"], "Belum tersedia; minimal 100 pengikut")
        self.assertEqual(self.status["Instagram: komentar @kopi"], "Gagal: Not found")
        self.sleep.assert_not_called()
        self.pull(zfake(**{"comments/posts": dict(data=[], pagination=dict(nextCursor=None), meta=dict(failedAccounts=[dict(accountId="z1", error="Token expired")]))}))
        self.assertEqual(self.status["Facebook: komentar Kopikita"], "Gagal: Token expired")

    def test_error_details(self):
        err = urllib.error.HTTPError("https://x", 429, "", {"Retry-After": "12"}, io.BytesIO(b'{"error":{"code":"rate_limited","message":"Slow down"}}'))
        with mock.patch.object(sosmed.OPENER, "open", side_effect=err), self.assertRaises(sosmed.ApiError) as e:
            sosmed.call("https://x", {})
        self.assertEqual((str(e.exception), e.exception.reason, e.exception.status, e.exception.wait), ("Slow down", "rate_limited", 429, 12))


class Site(unittest.TestCase):
    def setUp(self):  # putaran asli hanya memperlambat tes
        p = mock.patch.object(build_site, "ROUNDS", 1000); p.start(); self.addCleanup(p.stop)

    def run_site(self, tmp, prev=None, **env):
        saved = {}
        base = dict(SITE_PASSWORD="sandi-yang-panjang-sekali", LISTENER_PROJECTS=json.dumps([dict(name="Uji", keywords=["kopikita"], dm=True)]),
                    SITE_URL="https://x.test", DARI="2026-12-01", SAMPAI="2026-12-30")
        base.update(env)
        rows = [sosmed.row("youtube", "komentar", "a" if prev is None else "b", "bagus", "https://y/a", A + timedelta(days=5)),
                sosmed.row("facebook", "DM", "d", "rahasia", "https://y/b", A + timedelta(days=5))]

        def collect(c, pid, cfg, *a):
            self.assertFalse(cfg["dm"])
            c.execute("REPLACE INTO runs VALUES(?,?,?,?)", (pid, "2026-12-30T00:00:00+00:00", "p", "[]"))
            return app.save(c, pid, rows, datetime.now(timezone.utc), cfg["keywords"])
        with mock.patch.dict(os.environ, base), mock.patch.object(app, "collect", collect), mock.patch.object(app, "DB", app.DB), \
                mock.patch.object(build_site, "previous", lambda u: prev), mock.patch.object(build_site, "HERE", Path(tmp)):
            (Path(tmp) / "app.html").write_text((app.HERE / "app.html").read_text())
            build_site.main()
        return (Path(tmp) / "_site/data.enc").read_bytes()

    def test_site_keeps_old_data_and_hides_dm(self):
        with tempfile.TemporaryDirectory() as t:
            first = self.run_site(t)
            self.assertNotIn(b"bagus", first)
            data = build_site.unlock(self.run_site(t, first), "sandi-yang-panjang-sekali")
            self.assertEqual({r["ext_id"] for r in data["rows"]}, {"a", "b"})
            with self.assertRaises(SystemExit):
                build_site.unlock(first, "salah")
            with self.assertRaises(SystemExit):
                build_site.unlock(first[:-40] + b"x" + first[-39:], "sandi-yang-panjang-sekali")

    def test_settings_written_by_app(self):
        """Ganti nama proyek, koreksi, dan akun terhubung dari aplikasi ikut ke penarikan berikutnya."""
        token = signed(pages=[PAGE])
        with tempfile.TemporaryDirectory() as t:
            first = self.run_site(t)
            new = dict(saved="2026-12-30T01:00:00Z", projects=[dict(name="Nama Baru", keywords=["kopikita"], was="Uji")],
                       fixes={"youtube|a": dict(sentiment="negatif", hidden=True)})
            data = build_site.unlock(self.run_site(t, first, LISTENER_PROJECTS=json.dumps(new), META_ACCESS_TOKEN=token), "sandi-yang-panjang-sekali")
            page = (Path(t) / "_site/index.html").read_text()
            self.assertEqual(json.loads((Path(t) / "_site/manifest.webmanifest").read_text())["display"], "standalone")
            self.assertTrue((Path(t) / "_site/icon-192.png").read_bytes().startswith(b"\x89PNG"))
        a = [r for r in data["rows"] if r["ext_id"] == "a"][0]
        self.assertEqual((a["sentiment"], a["manual"], a["hidden"]), ("negatif", 1, 1))
        self.assertEqual([p["name"] for p in data["projects"]], ["Nama Baru"])
        self.assertEqual((data["saved"], data["links"]["meta"][0]["ig"]), (new["saved"], "pura"))
        self.assertNotIn("PT", json.dumps(data["links"]))
        self.assertIn("const ONLINE=true", page)

    def test_deleted_project_leaves_no_data(self):
        with tempfile.TemporaryDirectory() as t:
            data = build_site.unlock(self.run_site(t, self.run_site(t), LISTENER_PROJECTS=""), "sandi-yang-panjang-sekali")
        self.assertEqual((data["projects"], data["rows"]), ([], []))

    def test_settings_formats(self):
        self.assertEqual(build_site.settings('[{"name":"A","keywords":["x"]}]')[0][0][0], "A")
        with self.assertRaises(ValueError):
            build_site.settings('[{"name":"A","keywords":["x"]},{"name":"A","keywords":["y"]}]')

    def test_short_password_refused(self):
        with mock.patch.dict(os.environ, SITE_PASSWORD="pendek"), self.assertRaises(SystemExit):
            build_site.main()


class App(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        for k, v in (("DB", Path(t.name) / "d.db"), ("ENV", Path(t.name) / ".env")):
            p = mock.patch.object(app, k, v); p.start(); self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ); p.start(); self.addCleanup(p.stop)
        self.srv = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close); self.addCleanup(self.srv.shutdown)
        self.base = "http://127.0.0.1:%d/" % self.srv.server_address[1]

    def req(self, path, body=None, **h):
        h = {"X-Listener": "1", **h}
        with urllib.request.urlopen(urllib.request.Request(self.base + path, None if body is None else json.dumps(body).encode(), h)) as r:
            return r.read()

    def rows(self, **k):
        return [sosmed.row("youtube", "komentar", "a", "=bagus <b>\x01 😍", "https://y/a", A + timedelta(days=5), **k),
                sosmed.row("instagram", "DM", "b", "isi rahasia", "https://y/b", A + timedelta(days=6), author="Fani")]

    def test_flow(self):
        pid = json.loads(self.req("api/project", dict(name="Uji/..", keywords=["bagus"], dm=True)))["id"]
        c = app.db(); now = datetime.now(timezone.utc)
        self.assertEqual(app.save(c, pid, self.rows(), now), 2)
        q = {"project": pid, "from": "2026-12-01", "to": "2026-12-30"}
        got = json.loads(self.req("api/mentions", q))
        a = [r for r in got if r["ext_id"] == "a"][0]
        self.req("api/mention", dict(id=a["id"], sentiment="negatif"))
        self.assertEqual(app.save(c, pid, self.rows(likes=9), now), 0)
        a = [r for r in json.loads(self.req("api/mentions", q)) if r["ext_id"] == "a"][0]
        self.assertEqual((a["sentiment"], a["likes"]), ("negatif", 9))
        app.save(c, pid, [], now + timedelta(days=31))
        self.assertEqual([r["platform"] for r in json.loads(self.req("api/mentions", q))], ["instagram"])
        c.close()

    def test_excerpt(self):
        a = dict(lead="Ringkasan", body="x" * 500 + " ke Pura Kopikita besok")
        self.assertIn("Kopikita", app.excerpt(a, ["kopikita"]))
        self.assertEqual(app.excerpt(dict(a, lead="Kopikita ramai"), ["kopikita"]), "Kopikita ramai")

    def test_key_not_exposed(self):
        self.req("api/keys", dict(name="youtube", value="RAHASIA123"))
        self.assertNotIn(b"RAHASIA123", self.req("api/state"))
        self.assertEqual(app.ENV.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(urllib.error.HTTPError):
            self.req("api/keys", dict(name="youtube", value="a\nMETA=1"))

    def test_connected_account_and_delete(self):
        self.req("api/keys", dict(name="meta", value=signed(pages=[PAGE])))
        self.req("api/keys", dict(name="threads", value=signed(token="THrahasia", user="pura", until="2027-02-28")))
        got = self.req("api/state")
        self.assertEqual(json.loads(got)["links"], {"meta": [{"id": "10", "name": "Pura Contoh", "ig": "pura"}], "threads": {"user": "pura", "until": "2027-02-28"}})
        self.assertNotIn(b"THrahasia", got)
        self.req("api/keys", dict(name="meta", value=signed(zernio=dict(key="sk_rahasia", accounts=[dict(id="z1", platform="instagram", name="@kopi", extra=1)]))))
        got = self.req("api/state")
        self.assertEqual(json.loads(got)["links"]["meta"], [{"id": "z1", "name": "@kopi", "platform": "instagram"}])
        self.assertNotIn(b"sk_rahasia", got)
        ids = [json.loads(self.req("api/project", dict(name=n, keywords=["bagus"])))["id"] for n in ("Satu", "Dua")]
        c = app.db(); [app.save(c, i, self.rows(), datetime.now(timezone.utc)) for i in ids]
        self.req("api/delete", dict(project=ids[0]))
        self.assertEqual([p["name"] for p in json.loads(self.req("api/state"))["projects"]], ["Dua"])
        self.assertEqual({r["project"] for r in c.execute("SELECT project FROM mentions")}, {ids[1]})
        c.close()

    def test_foreign_site_blocked(self):
        for h in ({"X-Listener": "0"}, {"Host": "jahat.test"}):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.req("api/state", **h)
            self.assertEqual(e.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
