import tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import listener as L

NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)
B = {"name": "Kopi", "keywords": ["kopi kita"], "require_any": [], "exclude": ["lowongan"]}


def it(title="Kopi Kita buka", url="https://a.id/1", age=1, platform="berita", text=""):
    return L.item(platform, "A", title, text, url, NOW - timedelta(days=age))


class T(unittest.TestCase):
    def setUp(self):
        self.db = L.open_db(":memory:")

    def test_match(self):
        self.assertTrue(L.matches(B, "Promo KOPI KITA!"))
        self.assertFalse(L.matches(B, "kopi kitab"))
        self.assertFalse(L.matches(B, "Lowongan di Kopi Kita"))
        self.assertFalse(L.matches(dict(B, require_any=["kafe"]), "kopi kita"))

    def test_dedup_and_old(self):
        items = [it(), it(url="http://a.id/1/?utm_source=x"), it(url="https://a.id/2"), it(title="Kopi Kita lama", url="https://a.id/3", age=40)]
        self.assertEqual(L.store(self.db, [B], items, NOW, 30), 1)
        self.assertEqual(L.store(self.db, [B], items, NOW, 30), 0)

    def test_blog_language(self):
        items = [it(platform="blog", text="promo yang ada di Jakarta"), it(platform="blog", title="Kopi Kita review", url="https://a.id/5", text="the best coffee in town")]
        self.assertEqual(L.store(self.db, [B], items, NOW, 30), 1)

    def test_youtube_retention(self):
        L.store(self.db, [B], [it(platform="youtube"), it(title="Kopi Kita 2", url="https://a.id/9")], NOW, 30)
        L.store(self.db, [B], [], NOW + timedelta(days=31), 30)
        self.assertEqual([r[0] for r in self.db.execute("SELECT platform FROM mentions")], ["berita"])

    def test_dates(self):
        want = datetime(2026, 12, 30, 1, tzinfo=timezone.utc)
        for s in ("Wed, 30 Dec 2026 08:00:00 +0700", "2026-12-30T01:00:00Z", "2026-12-30T01:00:00.123Z", "2026-12-30T08:00:00+0700", "2026-12-30 08:00:00"):
            self.assertEqual(L.parse_date(s), want, s)
        self.assertIsNone(L.parse_date("kemarin"))

    def test_feed(self):
        rss = b"<rss><channel><item><title>A &amp; B</title><link>https://a.id/x</link><description>&lt;b&gt;isi&lt;/b&gt;</description></item></channel></rss>"
        got = L.parse_feed(rss, "berita", "A")[0]
        self.assertEqual((got["title"], got["text"], got["url"]), ("A & B", "isi", "https://a.id/x"))
        atom = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>T</title><link href="https://a.id/y"/></entry></feed>'
        self.assertEqual(L.parse_feed(atom, "blog", "A")[0]["url"], "https://a.id/y")
        with self.assertRaises(ValueError):
            L.parse_feed(b'<!DOCTYPE a [<!ENTITY x "y">]><a/>', "b", "A")

    def test_report_escapes(self):
        L.store(self.db, [B], [it(title="=<script>Kopi Kita</script> &lt;img&gt; Kopi Kita", url="https://a.id/s"), it(url="javascript:alert(1)")], NOW, 30)
        with tempfile.TemporaryDirectory() as d:
            rows = L.report(self.db, {"days": 30, "brands": [B]}, [("<x>", 0, "OK")], Path(d), NOW)
            page = (Path(d) / "laporan.html").read_text()
            self.assertEqual(len(rows), 1)
            self.assertNotIn("<script", page); self.assertIn("&lt;x&gt;", page)
            self.assertIn("'=", (Path(d) / "mentions.csv").read_text())


if __name__ == "__main__":
    unittest.main()
