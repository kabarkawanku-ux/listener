"""Buat laporan Word mingguan dari weekly/<Senin>/artikel.json dan analisis.json.

Pakai: python3 weekly_report.py YYYY-MM-DD
Tanpa analisis.json, laporan tetap jadi tetapi ditandai DRAF dan sentimennya "Belum dinilai".
"""
import json, re, sys, zipfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape
from listener import HERE

HARI = "Senin Selasa Rabu Kamis Jumat Sabtu Minggu".split()
BULAN = "Januari Februari Maret April Mei Juni Juli Agustus September Oktober November Desember".split()
SENTIMEN = ("positif", "netral", "negatif")
WIDTH = 9936


def tgl(d, tahun=True):
    return "%d %s%s" % (d.day, BULAN[d.month - 1], " %d" % d.year if tahun else "")


def rentang(a, b):
    if a.year != b.year:
        return tgl(a) + " – " + tgl(b)
    return ("%d–%s" % (a.day, tgl(b))) if a.month == b.month else tgl(a, False) + " – " + tgl(b)


def xml_text(t):
    return re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", t)


class Doc:
    def __init__(self):
        self.body, self.links = [], []

    def run(self, text, size=22, bold=False, color="000000", italic=False):
        return ('<w:r><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>%s%s<w:color w:val="%s"/>'
                '<w:sz w:val="%d"/><w:szCs w:val="%d"/></w:rPr><w:t xml:space="preserve">%s</w:t></w:r>') % (
            "<w:b/>" if bold else "", "<w:i/>" if italic else "", color, size, size, escape(xml_text(text)))

    def link(self, text, url, size=22):
        self.links.append(url)
        return '<w:hyperlink r:id="rL%d">%s</w:hyperlink>' % (
            len(self.links), self.run(text, size, True, "0563C1").replace("<w:color", '<w:u w:val="single"/><w:color', 1))

    @staticmethod
    def par(runs, after=120, before=0, style="", keep=False, align="left"):
        return '<w:p><w:pPr>%s%s<w:spacing w:before="%d" w:after="%d" w:line="264" w:lineRule="auto"/><w:jc w:val="%s"/></w:pPr>%s</w:p>' % (
            '<w:pStyle w:val="%s"/>' % style if style else "", "<w:keepNext/>" if keep else "", before, after, align, runs)

    def p(self, text, **k):
        style = {x: k.pop(x) for x in ("size", "bold", "color", "italic") if x in k}
        self.body.append(self.par(self.run(text, **style), **k))

    def h1(self, text):
        self.body.append(self.par(self.run(text, 30, True, "172F42"), 100, 300, "Heading1", True))

    def h2(self, text):
        self.body.append(self.par(self.run(text, 24, True, "233342"), 80, 200, "Heading2", True))

    def cell(self, inner, w, fill=""):
        return '<w:tc><w:tcPr><w:tcW w:w="%d" w:type="dxa"/>%s<w:vAlign w:val="center"/></w:tcPr>%s</w:tc>' % (
            w, '<w:shd w:val="clear" w:color="auto" w:fill="%s"/>' % fill if fill else "", inner)

    def tbl(self, rows, widths):
        self.body.append('<w:tbl><w:tblPr><w:tblW w:w="%d" w:type="dxa"/><w:tblLayout w:type="fixed"/><w:tblCellMar>'
                         '<w:top w:w="70" w:type="dxa"/><w:left w:w="110" w:type="dxa"/><w:bottom w:w="70" w:type="dxa"/>'
                         '<w:right w:w="110" w:type="dxa"/></w:tblCellMar></w:tblPr><w:tblGrid>%s</w:tblGrid>%s</w:tbl>%s' % (
                             sum(widths), "".join('<w:gridCol w:w="%d"/>' % w for w in widths), "".join(rows), self.par("", 60)))

    def kpi(self, items):
        w = WIDTH // len(items)
        self.tbl(["<w:tr><w:trPr><w:cantSplit/></w:trPr>%s</w:tr>" % "".join(self.cell(
            self.par(self.run(str(a), 40, True, "233342"), 0) + self.par(self.run(b, 18), 0), w, "F3EEE6") for a, b in items)],
            [w] * len(items))

    def table(self, head, rows, widths, total=False):
        out = ["<w:tr><w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>%s</w:tr>" % "".join(
            self.cell(self.par(self.run(h, 20, True, "FFFFFF"), 0), w, "233342") for h, w in zip(head, widths))]
        for i, r in enumerate(rows):
            last = total and i == len(rows) - 1
            out.append("<w:tr><w:trPr><w:cantSplit/></w:trPr>%s</w:tr>" % "".join(self.cell(
                self.par(self.run(str(c), 20, last, "8A6D3B" if str(c).startswith("█") else "000000"), 0), w, "F3EEE6" if last else "F3F6F5" if i % 2 == 0 else "") for c, w in zip(r, widths)))
        self.tbl(out, widths)

    def save(self, path, footer):
        ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
              'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
        x = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
        ct = "application/vnd.openxmlformats-officedocument.wordprocessingml."
        styles = "".join('<w:style w:type="paragraph" w:styleId="Heading%d"><w:name w:val="heading %d"/><w:basedOn w:val="Normal"/>'
                         '<w:next w:val="Normal"/><w:qFormat/><w:pPr><w:outlineLvl w:val="%d"/></w:pPr></w:style>' % (n, n, n - 1) for n in (1, 2))
        page = '<w:r><w:rPr><w:sz w:val="18"/></w:rPr><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:rPr><w:sz w:val="18"/></w:rPr><w:instrText>PAGE</w:instrText></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'
        files = {
            "[Content_Types].xml": x + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/word/document.xml" ContentType="%sdocument.main+xml"/><Override PartName="/word/styles.xml" ContentType="%sstyles+xml"/><Override PartName="/word/footer1.xml" ContentType="%sfooter+xml"/></Types>' % (ct, ct, ct),
            "_rels/.rels": x + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="%sofficeDocument" Target="word/document.xml"/></Relationships>' % rel,
            "word/_rels/document.xml.rels": x + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rS" Type="%sstyles" Target="styles.xml"/><Relationship Id="rF" Type="%sfooter" Target="footer1.xml"/>%s</Relationships>' % (
                rel, rel, "".join('<Relationship Id="rL%d" Type="%shyperlink" Target="%s" TargetMode="External"/>' % (i + 1, rel, escape(u, {'"': "&quot;"})) for i, u in enumerate(self.links))),
            "word/styles.xml": x + '<w:styles %s><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="22"/><w:lang w:val="id-ID"/></w:rPr></w:rPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>%s</w:styles>' % (ns, styles),
            "word/footer1.xml": x + "<w:ftr %s>%s</w:ftr>" % (ns, self.par(self.run(footer + "  |  ", 18, color="555555") + page, 0)),
            "word/document.xml": x + '<w:document %s><w:body>%s<w:sectPr><w:footerReference w:type="default" r:id="rF"/><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1008" w:right="1152" w:bottom="1008" w:left="1152" w:header="720" w:footer="560" w:gutter="0"/></w:sectPr></w:body></w:document>' % (ns, "".join(self.body)),
        }
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for n, t in files.items():
                z.writestr(n, t)


def check(arts, an):
    """Tolak analisis yang tidak cocok dengan data, agar angka laporan selalu konsisten."""
    urls = {a["url"] for a in arts}
    bad = [u for u in urls if u not in an["artikel"]] + [u for u in an["artikel"] if u not in urls]
    bad += [u for u, v in an["artikel"].items() if v["sentimen"] not in SENTIMEN]
    c = Counter(u for k in an["klaster"] for u in k["artikel"])
    bad += [u for u in urls if c[u] != 1] + [u for u in c if u not in urls]
    if bad:
        raise SystemExit("analisis.json tidak cocok dengan artikel.json:\n" + "\n".join(sorted(set(bad))))


def build(data, an, out):
    arts, kw = data["artikel"], data["keyword"]
    a0, a1 = date.fromisoformat(data["mulai"]), date.fromisoformat(data["selesai"])
    if an:
        check(arts, an)
    info = an["artikel"] if an else {}
    sent = Counter(info[a["url"]]["sentimen"] if an else "belum dinilai" for a in arts)
    utama = [a for a in arts if a["in_title"] or info.get(a["url"], {}).get("utama")]
    days = [a0 + timedelta(days=i) for i in range(7)]
    per = {d: [a for a in arts if a["published"][:10] == d.isoformat()] for d in days}
    media = Counter(a["source"] for a in arts)
    r = rentang(a0, a1)

    def stext(items):
        if not an:
            return "Belum dinilai"
        c = Counter(info[a["url"]]["sentimen"] for a in items)
        return "; ".join("%d %s" % (c[s], s) for s in SENTIMEN)
    d = Doc()
    d.p("Laporan Media Monitoring Mingguan " + kw, size=36, bold=True, color="172F42", after=20)
    d.p(r.upper(), size=28, bold=True, after=20)
    d.p("MEDIA MONITORING | " + kw.upper() + ("" if an else " | DRAF, BELUM DIANALISIS"), size=18, bold=True, after=160)
    d.h1("INFOGRAFIS EKSEKUTIF")
    d.p("Pemantauan pemberitaan daring • Senin–Minggu, " + r)
    d.kpi([(len(arts), "Artikel ber-URL"), (len(utama), "Berita utama tentang " + kw), (len(media), "Media"),
           (sent["negatif"] if an else "–", "Artikel bersentimen negatif")])
    if an:
        d.h1("Gambaran utama")
        d.p(an["gambaran"])
    d.h1("Dinamika pemberitaan harian")
    top = max((len(v) for v in per.values()), default=0)
    d.table(["Tanggal", "Artikel", "Grafik", "Sentimen"], [
        ["%s, %s" % (HARI[x.weekday()], tgl(x, False)), len(per[x]), "█" * round(14 * len(per[x]) / top) if top else "",
         stext(per[x]) if per[x] else "Tidak ada artikel ditemukan"] for x in days] + [["JUMLAH", len(arts), "", stext(arts)]],
        [2500, 1000, 2936, 3500], total=True)
    if an:
        d.h1("Sorotan narasi pemberitaan")
        for t, isi in an["sorotan"]:
            d.body.append(d.par(d.run(t + " — ", 22, True) + d.run(isi)))
        d.h1("Pembacaan isu")
        d.table(["Klaster isu", "Artikel", "Inti pemberitaan"], [[k["nama"], len(k["artikel"]), k["inti"]] for k in an["klaster"]], [2700, 1000, 6236])
        d.h1("Hasil pemberitaan dan sentimen editorial")
        d.kpi([(len(arts), "URL artikel dalam inventaris")] + [(sent[s], s.capitalize()) for s in SENTIMEN])
        d.p(an["catatan_sentimen"])
        d.h1("Kesimpulan")
        d.p(an["kesimpulan"])
    d.h1("BERITA HARIAN")
    for x in days:
        if not per[x]:
            continue
        d.h2("%s / %s (%d artikel)" % (HARI[x.weekday()].upper(), tgl(x).upper(), len(per[x])))
        for a in per[x]:
            v = info.get(a["url"], {})
            jam = datetime.fromisoformat(a["published"]).strftime("%H.%M")
            label = "Berita utama" if a in utama else "Sebutan singkat"
            d.p("%s · %s WIB · %s" % (a["source"], jam, label), bold=True, size=20, after=20, before=100, keep=True)
            d.body.append(d.par(d.link(a["title"], a["url"]), 20, keep=True))
            if v:
                d.p(v["ringkas"], after=20, keep=True)
            d.p("Sentimen: " + (v["sentimen"].capitalize() if v else "Belum dinilai"), italic=True, size=20, after=140)
    d.h1("Percakapan digital")
    d.p("Instagram, TikTok, X, YouTube, Facebook, dan Threads belum dipantau dalam edisi ini. Karena itu, jumlah sebutan sosial, "
        "interaksi, dan estimasi jangkauan tidak dicantumkan. Ini bukan berarti angkanya nol.")
    d.h1("Catatan validasi")
    for n in (an or {}).get("validasi", []):
        d.p("• " + n, after=60)
    d.h1("Lampiran: media dan metode")
    d.table(["Media", "Artikel"], media.most_common(), [6936, 3000])
    gagal = [s[0] for s in data["sumber"] if s[2] != "OK"]
    d.p("Artikel masuk bila memuat kata \"%s\" di judul atau isi dan terbit pada periode Senin 00.00 sampai Minggu 23.59 WIB. Waktu terbit diambil "
        "dari halaman artikel atau, bila tidak tersedia, dari umpan RSS media. URL identik dan judul yang sama di satu media dihitung sekali. "
        "\"Berita utama\" berarti %s disebut di judul atau menjadi pokok maupun lokasi peristiwa; \"sebutan singkat\" berarti hanya disebut sebagai konteks." % (kw, kw))
    d.p("Sumber yang diperiksa: " + ", ".join(s[0] for s in data["sumber"]) + "." + (" Gagal atau kosong saat ditarik: %s." % ", ".join(gagal) if gagal else "")
        + " Data ditarik %s WIB." % datetime.fromisoformat(data["ditarik"]).strftime("%d-%m-%Y %H.%M"))
    d.save(out, "Media Monitoring %s • %s" % (kw, r))
    return dict(artikel=len(arts), utama=len(utama), media=len(media), sentimen=dict(sent))


if __name__ == "__main__":
    folder = HERE / "weekly" / date.fromisoformat(sys.argv[1]).isoformat()
    data = json.loads((folder / "artikel.json").read_text(encoding="utf-8"))
    f = folder / "analisis.json"
    out = folder / ("Laporan Mingguan %s %s.docx" % (data["keyword"], data["mulai"]))
    print(build(data, json.loads(f.read_text(encoding="utf-8")) if f.exists() else None, out), "\n" + str(out))
