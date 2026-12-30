import json, tempfile, unittest, zipfile
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
import weekly_pull as W, weekly_report as R

A = [dict(source="A & B", title="Pura <X>", url="https://a.id/1?a=1&b=2", published="2026-12-21T09:00:00+07:00", in_title=True),
     dict(source="C", title="Kota", url="https://c.id/2", published="2026-12-27T23:00:00+07:00", in_title=False)]
D = dict(keyword="Pura", mulai="2026-12-21", selesai="2026-12-27", ditarik="2026-12-30T10:00+07:00", sumber=[["A", 1, "OK"], ["Z", 0, "Kosong"]], artikel=A)


def analysis():
    return dict(artikel={a["url"]: dict(sentimen="netral", ringkas="x") for a in A}, klaster=[dict(nama="k", inti="i", artikel=[a["url"] for a in A])],
                gambaran="g", sorotan=[["t", "i"]], catatan_sentimen="c", kesimpulan="k", validasi=["v"])


class T(unittest.TestCase):
    def test_week(self):
        for today in (date(2026, 12, 28), date(2026, 12, 30), date(2027, 1, 3)):
            self.assertEqual(W.week(today=today), (date(2026, 12, 21), date(2026, 12, 27)))
        with self.assertRaises(SystemExit):
            W.week("2026-12-22")

    def test_published(self):
        self.assertEqual(W.published('{"datePublished":"2026-12-23T08:11:00+07:00"}').hour, 1)
        self.assertEqual(W.published('<meta name="publishdate" content="2026/12/23 08:11:00">').hour, 1)
        self.assertIsNone(W.published('{"datePublished":"2026-12-23"}'))

    def test_title(self):
        self.assertEqual(W.best_title("<h1>Situs Yoni Pucangan Sukoharjo Dijaga Warga</h1>", "Situs Yoni Pucangan Sukoharjo Dijaga War"), "Situs Yoni Pucangan Sukoharjo Dijaga Warga")

    def test_docx(self):
        with tempfile.TemporaryDirectory() as t:
            for an in (None, analysis()):
                f = Path(t) / "x.docx"
                self.assertEqual(R.build(D, an, f)["artikel"], 2)
                with zipfile.ZipFile(f) as z:
                    for n in z.namelist():
                        ET.fromstring(z.read(n))
                    self.assertEqual("DRAF" in z.read("word/document.xml").decode(), an is None)

    def test_earlier(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(W.earlier(date(2026, 12, 21), Path(t)), [])
            f = Path(t) / "weekly/2026-12-21"; f.mkdir(parents=True)
            (f / "artikel.json").write_text(json.dumps(D))
            self.assertEqual(len(W.earlier(date(2026, 12, 21), Path(t))), 2)

    def test_mismatch(self):
        an = analysis(); an["klaster"][0]["artikel"].pop()
        with self.assertRaises(SystemExit):
            R.check(A, an)


if __name__ == "__main__":
    unittest.main()
