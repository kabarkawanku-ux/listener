"""Pengumpul YouTube, Instagram, Facebook, Threads, X, dan TikTok lewat API resmi. Kunci dikirim di header, bukan di URL."""
import base64, json, os, re, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from listener import MAX_BYTES, WIB, clean, has, parse_date

YT = "https://www.googleapis.com/youtube/v3/"
THREADS = "https://graph.threads.net/v1.0/"
GRAPH = "https://graph.facebook.com/%s/" % os.environ.get("META_API_VERSION", "v24.0")


class ApiError(Exception):
    def __init__(self, msg, reason=""):
        super().__init__(msg)
        self.reason = reason


def unpack(value):
    """Kunci yang disimpan tombol Hubungkan: "LS1." + base64url(JSON), berisi token dan nama akunnya. Token biasa menghasilkan None."""
    if not (value or "").startswith("LS1."):
        return None
    raw = value[4:]
    return json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):  # kunci di header tidak boleh ikut ke alamat lain
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def call(endpoint, headers, **params):
    url = endpoint + "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    try:
        with OPENER.open(urllib.request.Request(url, headers=headers), timeout=30) as r:
            return json.loads(r.read(MAX_BYTES))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read(100_000))
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        err = body.get("error") if isinstance(body.get("error"), dict) else {}
        if not err.get("message"):
            err = dict(message=body.get("detail") or body.get("title") or "")
        reason = ((err.get("errors") or [{}])[0].get("reason") or str(err.get("code", "")))
        raise ApiError(clean(err.get("message") or "HTTP %d" % e.code)[:300], reason)


def matched(keywords, text):
    return any(has(k, text) or has("#" + re.sub(r"\s+", "", k), text) for k in keywords)


def row(platform, kind, ext_id, text, url, published, **k):
    base = dict(platform=platform, kind=kind, ext_id=ext_id, title="", text="\n".join(filter(None, map(clean, (text or "").split("\n"))))[:5000], url=url or "", published=published,
                source="", author="", views=None, likes=None, comments=None, shares=None, followers=None,
                parent="", parent_url="", matched=1, country="", lang="", hits=None)
    base.update(k)
    return base


def num(v):
    return int(v) if v not in (None, "") else None


class Run:
    """Kumpulkan hasil dan status tiap sumber; satu kegagalan tidak menghentikan yang lain."""
    def __init__(self, note=lambda s: None):
        self.rows, self.status, self.audience, self.note = [], [], [], note

    def step(self, name, fn, *a):
        self.note(name)
        try:
            got, extra = fn(*a)
            self.rows += got
            self.status.append([name, len(got), extra or ("OK" if got else "Tidak ada hasil pada periode ini")])
            return True
        except Exception as ex:
            self.status.append([name, 0, "Gagal: " + (str(ex) or type(ex).__name__)[:300]])
            return False


# ---------- YouTube ----------
def youtube(run, keywords, channels, a, b, key, max_videos=600, comment_pages=3):
    head = {"X-Goog-Api-Key": key}
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
    inside = lambda d: d and a <= d < b

    def get(path, **p):
        return call(YT + path, head, **p)

    def comment(c, title, vid, reply=False, owner=""):
        s = c["snippet"]
        own = owner and (s.get("authorChannelId") or {}).get("value") == owner
        author = s.get("authorDisplayName", "")
        return row("youtube", "balasan kreator" if own else "balasan" if reply else "komentar", c["id"], s.get("textOriginal") or s.get("textDisplay"),
                   "https://www.youtube.com/watch?v=%s&lc=%s" % (vid, c["id"]), parse_date(s["publishedAt"]), source="YouTube",
                   author=author, likes=num(s.get("likeCount")), parent=title, parent_url="https://www.youtube.com/watch?v=" + vid,
                   matched=int(matched(keywords, s.get("textOriginal") or s.get("textDisplay") or "")))

    def threads(title_of, pages, owner="", **p):
        out, token = [], None
        for _ in range(pages):
            d = get("commentThreads", part="snippet,replies", maxResults=100, order="time", textFormat="plainText", pageToken=token, **p)
            for t in d.get("items", []):
                vid = t["snippet"].get("videoId", "")
                if not vid:
                    continue
                out.append(comment(t["snippet"]["topLevelComment"], title_of(vid), vid, owner=owner))
                out += [comment(c, title_of(vid), vid, True, owner) for c in (t.get("replies") or {}).get("comments", [])]
            token = d.get("nextPageToken")
            if not token:
                return out, False
        return out, True
    titles, videos = {}, []

    def search():
        ids, cut = [], False
        share = max(50, max_videos // len(keywords))
        for kw in keywords:
            mine = set()
            token = None
            while True:
                d = get("search", part="id", type="video", order="date", maxResults=50, q='"%s"' % kw if " " in kw else kw,
                        publishedAfter=iso(a), publishedBefore=iso(b), pageToken=token)
                got = [i["id"]["videoId"] for i in d.get("items", []) if i["id"].get("videoId")]
                ids += got
                mine.update(got)
                token = d.get("nextPageToken")
                if not token or len(mine) >= share:
                    cut = cut or bool(token)
                    break
        ids = list(dict.fromkeys(ids))
        for i in range(0, len(ids), 50):
            videos.extend(get("videos", part="snippet,statistics,liveStreamingDetails", id=",".join(ids[i:i + 50])).get("items", []))
        chans, cid = {}, list({v["snippet"]["channelId"] for v in videos})
        for i in range(0, len(cid), 50):
            for c in get("channels", part="snippet,statistics", id=",".join(cid[i:i + 50])).get("items", []):
                hidden = c["statistics"].get("hiddenSubscriberCount")
                chans[c["id"]] = (None if hidden else num(c["statistics"].get("subscriberCount")), c.get("snippet", {}).get("country", ""))
        out = []
        for v in list(videos):
            s, t = v["snippet"], v.get("statistics", {})
            every = " ".join([s["title"], s.get("description", "")] + s.get("tags", []))
            if not matched(keywords, every):
                videos.remove(v)  # hasil pencarian yang tidak benar-benar memuat kata kunci
                continue
            titles[v["id"]] = s["title"]
            out.append(row("youtube", "video", v["id"], s.get("description"), "https://www.youtube.com/watch?v=" + v["id"],
                           parse_date(s["publishedAt"]), title=clean(s["title"]), source="YouTube", author=s["channelTitle"],
                           views=num(t.get("viewCount")), likes=num(t.get("likeCount")), comments=num(t.get("commentCount")),
                           followers=chans.get(s["channelId"], (None, ""))[0],
                           country=chans.get(s["channelId"], (None, ""))[1], hits=[k for k in keywords if matched([k], every)]))
        if cut and out:
            first = min(r["published"] for r in out).astimezone(WIB)
            return out, "Belum lengkap: batas %d video tercapai, hanya mencakup sejak %s" % (share, first.strftime("%d-%m-%Y"))
        return out, ""

    def comments():
        def one(v):
            try:
                return threads(titles.get, comment_pages, v["snippet"]["channelId"], videoId=v["id"]) + (None,)
            except ApiError as ex:
                return [], False, ex
        busy = [v for v in videos if num(v.get("statistics", {}).get("commentCount"))]
        with ThreadPoolExecutor(6) as pool:
            done = list(pool.map(one, busy))
        out = [r for got, _, _ in done for r in got if inside(r["published"])]
        errs = [ex for _, _, ex in done if ex]
        off = sum(ex.reason in ("commentsDisabled", "videoNotFound") for ex in errs)
        bad = [ex for ex in errs if ex.reason not in ("commentsDisabled", "videoNotFound")]
        if bad and not out:
            raise bad[0]
        cut = sum(more for _, more, _ in done)
        notes = (["%d video menutup komentar" % off] if off else []) + (["%d video diambil sebagian" % cut] if cut else [])
        if bad:
            return out, "Belum lengkap, %d video gagal: %s" % (len(bad), bad[0])
        return out, "OK. " + "; ".join(notes) if notes else ""

    def live():
        out = []
        for v in videos:
            chat = v.get("liveStreamingDetails", {}).get("activeLiveChatId")
            if not chat:
                continue
            for m in get("liveChat/messages", liveChatId=chat, part="snippet,authorDetails", maxResults=2000).get("items", []):
                text = m["snippet"].get("displayMessage", "")
                if text:
                    out.append(row("youtube", "live chat", m["id"], text, "https://www.youtube.com/watch?v=" + v["id"],
                                   parse_date(m["snippet"]["publishedAt"]), source="YouTube", author=m["authorDetails"]["displayName"],
                                   parent=titles[v["id"]], parent_url="https://www.youtube.com/watch?v=" + v["id"],
                                   matched=int(matched(keywords, text))))
        return out, "" if out else "Tidak ada siaran langsung yang sedang berjalan"

    def channel(ref):
        ref = ref.strip().rstrip("/").split("/")[-1]
        p = dict(id=ref) if re.fullmatch(r"UC[\w-]{22}", ref) else dict(forHandle=ref)
        found = get("channels", part="id", **p).get("items", [])
        if not found:
            raise ApiError("kanal tidak ditemukan")
        got, more = threads(lambda v: titles.get(v, "Video kanal " + ref), 5, allThreadsRelatedToChannelId=found[0]["id"])
        return [r for r in got if inside(r["published"])], "Diambil sebagian" if more else ""
    if run.step("YouTube: video", search):
        run.step("YouTube: komentar", comments)
        run.step("YouTube: live chat", live)
    for c in channels:
        run.step("YouTube: kanal " + c, channel, c)


# ---------- Demografi audiens akun sendiri ----------
def audience(run, platform, account, get, metrics):
    """Usia, gender, kota, negara. Hanya tersedia untuk akun yang dihubungkan, bukan untuk penulis mention."""
    found, last = 0, None
    for metric in metrics:
        for by in ("age", "gender", "city", "country"):
            try:
                for d in get(metric, by).get("data", []):
                    res = ((d.get("total_value") or {}).get("breakdowns") or [{}])[0].get("results") or []
                    if res:
                        found += 1
                        run.audience.append(dict(platform=platform, account=account, metric=metric, by=by,
                                                 data=[[r["dimension_values"][0], r["value"]] for r in res]))
            except ApiError as ex:
                last = ex
    if last and not found:
        raise last
    return found


# ---------- Threads ----------
def threads_app(run, keywords, a, b, token):
    token = (unpack(token) or {}).get("token") or token
    inside = lambda d: d and a <= d < b
    fields = "id,text,username,permalink,timestamp,is_reply"
    get = lambda path, **p: call(THREADS + path, {"Authorization": "Bearer " + token}, **p)
    try:
        run.note("Threads: akun")
        me = get("me", fields="id,username")
    except Exception as ex:
        run.status.append(["Threads", 0, "Gagal: %s" % ex])
        return

    def pages(path, limit=10, **p):
        after = None
        for _ in range(limit):
            d = get(path, after=after, limit=100, fields=fields, **p)
            yield from d.get("data", [])
            after = (d.get("paging", {}).get("cursors") or {}).get("after")
            if not after or not d.get("data"):
                return

    def post(m, kind):
        return row("threads", kind, m["id"], m.get("text"), m.get("permalink"), parse_date(m.get("timestamp")), source="Threads",
                   author=m.get("username", ""), matched=int(matched(keywords, m.get("text") or "")))

    def search(kw):
        got = list(pages("keyword_search", q=kw, search_type="RECENT", since=int(a.timestamp()), until=int(min(b, datetime.now(timezone.utc)).timestamp())))
        other = [m for m in got if m.get("username") != me.get("username")]
        out = [r for r in (post(m, "balasan" if m.get("is_reply") else "posting") for m in other) if inside(r["published"]) and r["matched"]]
        # Tanpa persetujuan, Meta hanya mengembalikan posting milik sendiri.
        return out, "Hanya posting sendiri yang terbaca; izin threads_keyword_search belum disetujui Meta" if got and not other else ""

    def tagged():
        got = pages("me/mentions", since=int(a.timestamp()))
        return [r for r in (dict(post(m, "tag"), matched=1) for m in got) if inside(r["published"])], ""

    def who():
        n = audience(run, "threads", "@" + me.get("username", ""), lambda metric, by: get("me/threads_insights", metric=metric, breakdown=by),
                     ("follower_demographics",))
        return [], "OK, %d rincian" % n if n else "Belum tersedia; Meta mensyaratkan minimal 100 pengikut"
    for kw in keywords:
        run.step("Threads: " + kw, search, kw)
    run.step("Threads: menyebut akun Anda", tagged)
    run.step("Threads: demografi", who)


# ---------- X ----------
def x_search(run, keywords, a, b, token, limit):
    """Berbayar per posting yang dibaca. Penulis tidak diminta karena X menagihnya terpisah."""
    def search():
        week = datetime.now(timezone.utc).timestamp() - 7 * 86400 + 60
        start = datetime.fromtimestamp(max(a.timestamp(), week), timezone.utc)
        if start >= b:
            return [], "X hanya menyediakan 7 hari terakhir"
        q = "(" + " OR ".join('"%s"' % k.replace('"', "") for k in keywords) + ") -is:retweet"
        out, token2 = [], None
        end = b if b.timestamp() < datetime.now(timezone.utc).timestamp() - 30 else None
        while len(out) < limit:
            d = call("https://api.x.com/2/tweets/search/recent", {"Authorization": "Bearer " + token}, query=q,
                     max_results=max(10, min(100, limit - len(out))), next_token=token2, start_time=start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                     end_time=end and end.strftime("%Y-%m-%dT%H:%M:%SZ"), **{"tweet.fields": "created_at,lang,public_metrics,in_reply_to_user_id"})
            for t in d.get("data", []):
                m = t.get("public_metrics", {})
                out.append(row("x", "balasan" if t.get("in_reply_to_user_id") else "posting", t["id"], t.get("text"),
                               "https://x.com/i/web/status/" + t["id"], parse_date(t["created_at"]), source="X", lang=t.get("lang", ""),
                               views=m.get("impression_count"), likes=m.get("like_count"), comments=m.get("reply_count"),
                               shares=(m.get("retweet_count") or 0) + (m.get("quote_count") or 0)))
            token2 = d.get("meta", {}).get("next_token")
            if not token2:
                break
        note = "%d posting dibaca, sekitar $%.2f" % (len(out), len(out) * 0.005)
        return out, note + ("; batas tercapai" if token2 else "")
    run.step("X: 7 hari terakhir", search)


# ---------- TikTok ----------
def tiktok(run, keywords, links, a, b):
    """TikTok menutup pencarian kata kunci untuk pemakaian komersial, jadi video didaftarkan lewat tautan."""
    def read():
        out, bad = [], 0
        for u in links:
            m = re.match(r"https://(?:www\.)?tiktok\.com/@[\w.-]+/(?:video|photo)/(\d+)", u)
            if not m:
                bad += 1
                continue
            when = datetime.fromtimestamp(int(m.group(1)) >> 32, timezone.utc)  # waktu unggah tersimpan di dalam ID
            if not a <= when < b:
                continue
            try:
                d = call("https://www.tiktok.com/oembed", {"User-Agent": "Mozilla/5.0 (compatible; feed-reader/0.1)"}, url=m.group(0))
            except ApiError:
                bad += 1
                continue
            text = d.get("title") or ""
            out.append(row("tiktok", "video", m.group(1), text, m.group(0), when, source="TikTok", author=d.get("author_name") or m.group(0).split("/")[3],
                           title="" if text else "Video TikTok (keterangan tidak tersedia)", matched=int(matched(keywords, text))))
        return out, "%d tautan tidak terbaca" % bad if bad else ""
    run.step("TikTok: tautan terdaftar", read)


# ---------- Instagram dan Facebook ----------
def meta(run, project, a, b, token):
    keywords = project["keywords"]
    inside = lambda d: d and a <= d < b
    unix = lambda d: int(d.timestamp())

    def get(path, tok, **p):
        return call(GRAPH + path, {"Authorization": "Bearer " + tok}, **p)

    def pages(path, tok, limit=10, stop=None, **p):
        after = None
        for _ in range(limit):
            d = get(path, tok, after=after, **p)
            data = d.get("data", [])
            yield from data
            after = d.get("paging", {}).get("cursors", {}).get("after")
            if not data or not after or not d["paging"].get("next") or (stop and stop(data[-1])):
                return
    try:
        run.note("Meta: daftar halaman")
        saved = unpack(token)
        accounts = saved["pages"] if saved else list(pages("me/accounts", token, fields="id,name,access_token,instagram_business_account{id,username}", limit=100))
    except Exception as ex:
        run.status.append(["Facebook dan Instagram", 0, "Gagal: %s" % ex])
        return
    want = {p.strip().lower() for p in project.get("pages", [])}
    chosen = [p for p in accounts if p["id"] in want or p["name"].lower() in want]
    if not chosen:
        names = ", ".join(p["name"] for p in accounts) or "tidak ada"
        run.status.append(["Facebook dan Instagram", 0, "Pilih halaman di Pengaturan. Tersedia: " + names])
        return

    def hit(text):
        return int(matched(keywords, text or ""))

    def fb_comments(pg):
        out = []
        # Komentar baru bisa muncul di posting lama, jadi posting 90 hari sebelum periode ikut dibaca.
        for post in pages(pg["id"] + "/feed", pg["access_token"], limit=10, since=unix(a) - 90 * 86400, until=unix(b),
                          fields="id,message,created_time,permalink_url,from,comments.limit(100).order(reverse_chronological).filter(stream)"
                                 "{id,message,created_time,from,like_count,permalink_url}"):
            title = clean(post.get("message"))[:140] or "Posting tanpa teks"
            who = post.get("from") or {}
            d = parse_date(post["created_time"])
            if who.get("id") and who["id"] != pg["id"] and inside(d):
                out.append(row("facebook", "posting", post["id"], post.get("message"), post.get("permalink_url"), d,
                               source=pg["name"], author=who.get("name", ""), matched=hit(post.get("message"))))
            for c in post.get("comments", {}).get("data", []):
                d, who = parse_date(c["created_time"]), c.get("from") or {}
                if c.get("message") and inside(d) and who.get("id") != pg["id"]:
                    out.append(row("facebook", "komentar", c["id"], c["message"], c.get("permalink_url") or post.get("permalink_url"), d,
                                   source=pg["name"], author=who.get("name", ""), likes=c.get("like_count"), parent=title,
                                   parent_url=post.get("permalink_url", ""), matched=hit(c["message"])))
        return out, ""

    def fb_tagged(pg):
        out = []
        for p in pages(pg["id"] + "/tagged", pg["access_token"], fields="id,message,created_time,permalink_url,from",
                       stop=lambda x: parse_date(x["created_time"]) < a):
            d = parse_date(p["created_time"])
            if inside(d):
                out.append(row("facebook", "tag", p["id"], p.get("message"), p.get("permalink_url"), d, source=pg["name"],
                               author=(p.get("from") or {}).get("name", "")))
        return out, ""

    def ig_comments(pg, ig):
        out = []
        for m in pages(ig["id"] + "/media", pg["access_token"], limit=6, stop=lambda x: (a - parse_date(x["timestamp"])).days > 90,
                       fields="id,caption,permalink,timestamp,comments.limit(50){id,text,timestamp,username,like_count,"
                              "replies{id,text,timestamp,username,like_count}}"):
            title = clean(m.get("caption"))[:140] or "Posting tanpa teks"
            for c in m.get("comments", {}).get("data", []):
                for x, kind in [(c, "komentar")] + [(r, "balasan") for r in c.get("replies", {}).get("data", [])]:
                    d = parse_date(x["timestamp"])
                    if inside(d) and x.get("username") != ig.get("username"):
                        out.append(row("instagram", kind, x["id"], x.get("text"), m["permalink"], d, source="@" + ig.get("username", ""),
                                       author=x.get("username", ""), likes=x.get("like_count"), parent=title,
                                       parent_url=m["permalink"], matched=hit(x.get("text"))))
        return out, ""

    def ig_post(m, kind, source):
        return row("instagram", kind, m["id"], m.get("caption"), m.get("permalink"), parse_date(m.get("timestamp")), source=source,
                   author=m.get("username", ""), likes=m.get("like_count"), comments=m.get("comments_count"))

    def ig_tags(pg, ig):
        got = pages(ig["id"] + "/tags", pg["access_token"], fields="id,caption,permalink,timestamp,username,like_count,comments_count",
                    stop=lambda x: parse_date(x["timestamp"]) < a)
        return [r for r in (ig_post(m, "tag", "@" + ig.get("username", "")) for m in got) if inside(r["published"])], ""

    def ig_hashtag(pg, ig, tag):
        hid = get("ig_hashtag_search", pg["access_token"], user_id=ig["id"], q=tag)["data"][0]["id"]
        out = {}
        for edge in ("top_media", "recent_media"):
            for m in pages("%s/%s" % (hid, edge), pg["access_token"], limit=4, user_id=ig["id"],
                           fields="id,caption,permalink,timestamp,like_count,comments_count"):
                r = ig_post(m, "hashtag", "#" + tag)
                if inside(r["published"]):
                    out[r["ext_id"]] = r
        return list(out.values()), ""

    def ig_audience(pg, ig):
        n = audience(run, "instagram", "@" + ig.get("username", ""), lambda metric, by: get(
            ig["id"] + "/insights", pg["access_token"], metric=metric, period="lifetime", timeframe="this_month",
            metric_type="total_value", breakdown=by), ("follower_demographics", "engaged_audience_demographics"))
        return [], "OK, %d rincian" % n if n else "Belum tersedia; Meta mensyaratkan minimal 100 pengikut"

    def dm(pg, platform, own, name):
        out = []
        old = lambda x: parse_date(x["updated_time"]) < a
        for c in pages(pg["id"] + "/conversations", pg["access_token"], platform=platform, stop=old,
                       fields="id,updated_time,messages.limit(20){id,message,created_time,from}"):
            for m in c.get("messages", {}).get("data", []):
                who, d = m.get("from") or {}, parse_date(m["created_time"])
                # Hanya pesan masuk yang memuat kata kunci; isi percakapan lain tidak disimpan.
                if inside(d) and who.get("id") not in own and hit(m.get("message")):
                    out.append(row("instagram" if platform == "instagram" else "facebook", "DM", m["id"], m["message"],
                                   "https://business.facebook.com/latest/inbox", d, source=name,
                                   author=who.get("username") or who.get("name", ""), parent="Pesan masuk " + name))
        return out, ""
    for pg in chosen:
        run.step("Facebook: komentar %s" % pg["name"], fb_comments, pg)
        run.step("Facebook: tag %s" % pg["name"], fb_tagged, pg)
        if project.get("dm"):
            run.step("Facebook: DM %s" % pg["name"], dm, pg, "messenger", {pg["id"]}, pg["name"])
        ig = pg.get("instagram_business_account")
        if not ig:
            run.status.append(["Instagram: " + pg["name"], 0, "Belum ada akun Instagram bisnis yang terhubung ke halaman ini"])
            continue
        at = "@" + ig.get("username", "")
        run.step("Instagram: komentar " + at, ig_comments, pg, ig)
        run.step("Instagram: tag " + at, ig_tags, pg, ig)
        run.step("Instagram: demografi " + at, ig_audience, pg, ig)
        if project.get("dm"):
            run.step("Instagram: DM " + at, dm, pg, "instagram", {ig["id"], pg["id"]}, at)
    linked = [p for p in chosen if p.get("instagram_business_account")]
    for t in project.get("hashtags", []) if linked else []:
        run.step("Instagram: #" + t, ig_hashtag, linked[0], linked[0]["instagram_business_account"], t)


# ---------- Sentimen ----------
POS = set("bagus baik keren indah cantik mantap hebat suka senang bangga terbaik sukses selamat rekomendasi recommended love nice good great amazing beautiful best ramah nyaman bersih seru asyik asik menarik luar biasa apik juara kagum salut puas mewah megah lestari meriah istimewa berkah alhamdulillah sae adem enak lezat".split()) - {"luar", "biasa"}
NEG = set("buruk jelek kecewa mengecewakan parah mahal kotor rusak bohong penipuan tipu marah benci lambat macet pungli kasar ribet susah gagal rugi hancur kacau sampah payah hoax hoaks ngawur bau jorok malas malu memalukan tersangka korupsi bad worst terrible scam boring sedih resah meresahkan pukul dipukul rusuh ricuh protes kritik keluhan mengeluh semrawut bosan zonk kapok nyesel menyesal".split())
NOT = set("tidak tak gak ga nggak ngga enggak engga bukan kurang jangan belum tdk gk not no".split())


def sentiment(text):
    """Perkiraan kasar dari daftar kata. Bisa salah pada sindiran dan bahasa daerah; pengguna dapat mengoreksi."""
    w, score = re.findall(r"\w+", text.lower()), 0
    for i, x in enumerate(w):
        s = (x in POS) - (x in NEG)
        score += -s if s and NOT & set(w[max(0, i - 2):i]) else s
    score += len(re.findall("[😍🥰❤👍👏🔥😊]", text)) - len(re.findall("[😡🤬👎😠😞😤]", text))
    return "positif" if score > 0 else "negatif" if score < 0 else "netral"


LANG = {
    "id": set("yang dan di dengan untuk dari ini itu pada adalah tidak akan atau ke juga bisa dalam oleh saat karena ada saya kita kami nya gak ga aja sudah belum lagi banget kalau kalo jadi mau".split()),
    "jv": set("aku wong ora iki iku lan sing karo ning ing kowe opo opo wis durung arep piye kabeh mung nggih mboten kulo panjenengan saking dados wonten sampun matur nuwun dalem sugeng apik tenan".split()),
    "en": set("the and of to in is it you that for on are with this was be have at not but they from what so good very i my".split()),
}


def language(text):
    """Perkiraan bahasa dari kata tugas. Teks yang terlalu pendek dibiarkan kosong."""
    if re.search("[\u0600-\u06ff\u0e00-\u0e7f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\u0400-\u04ff]", text):
        return "lain"
    w = re.findall(r"[a-z]+", text.lower())
    n = {k: sum(x in v for x in w) for k, v in LANG.items()}
    best = max(n, key=n.get)
    return best if n[best] >= 1 and len(w) >= 3 else ""
