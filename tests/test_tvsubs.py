"""Ondertitels en teletekst uit de tv-stream: coders (tvmaker.py) staan los van de decoders."""
import os
import random
import sys
import unittest

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]
import dvbsub  # noqa: E402
import ttx  # noqa: E402
import tvmaker as mk  # noqa: E402


class Dvb(unittest.TestCase):
    def test_beeldpunten(self):
        rnd = random.Random(1)
        for bits in (2, 4):
            for ver in range(6):
                w, h, px = 200, 40, []
                while len(px) < w * h:                       # reeksen van alle lengtes
                    px += [rnd.randrange(1 << bits)] * rnd.choice((1, 1, 2, 3, 5, 8, 10, 13, 27, 40, 150, 300))
                px = px[:w * h]
                px[0] = px[-1] = 3                           # geen lege rand (die wordt weggeknipt)
                got = []
                dvbsub.Decoder(1, 1, lambda *a: got.append(a)).feed(mk.dvb((px, w, h), ver, bits), 5.0)
                t, end, W, H, objs = got[0]
                self.assertEqual((t, end, W, H, objs[0][:4]), (5.0, 15.0, 720, 576, (60, 500, w, h)))
                self.assertEqual(list(objs[0][4]), px, f"{bits} bits")

    def test_wissen(self):
        got = []
        d = dvbsub.Decoder(1, 1, lambda *a: got.append(a))
        d.feed(mk.dvb(([3] * 400, 20, 20), 1), 1)
        d.feed(mk.dvb(None, 2, clear=True), 3)
        self.assertEqual([len(g[4]) for g in got], [1, 0])

    def test_rommel(self):
        rnd, d = random.Random(2), dvbsub.Decoder(1, 1, lambda *a: None)
        good = mk.dvb(([3, 0] * 200, 20, 20), 1)
        for _ in range(300):
            b = bytearray(good)
            for _ in range(5):
                b[rnd.randrange(2, len(b))] = rnd.randrange(256)
            try:
                d.feed(bytes(b), 0)
            except (IndexError, KeyError, ValueError):
                pass


class Teletekst(unittest.TestCase):
    def pages(self, units):
        out = []
        ttx.Decoder(out.append).feed(mk.ttxpes(units), 1.0)
        return out

    def test_ondertitel(self):
        u = [mk.header(0x888, c6=1), mk.x26(0x888, [(20, 7, 0x12, 0x65)]),
             mk.rowp(0x888, 20, b"\x0d\x03\x0b\x0bCaf? open\x0a\x0a"), mk.header(0x8FF)]
        p = self.pages(u)[0]
        self.assertTrue(p.flags["sub"])
        self.assertEqual(ttx.subtitle(p), ("\x023Café open", False))

    def test_foute_bits(self):
        u = bytearray(mk.header(0x100) + mk.rowp(0x100, 5, b"Hallo"))
        u[6] ^= 4                                            # één fout bitje in het adres wordt hersteld
        self.assertEqual(self.pages([bytes(u)])[0].num, 0x100)

    def test_links_en_tekens(self):
        p = self.pages([mk.header(0x340, nat=1), mk.x27(0x340, [0x101, 0x888, 0x3FF]), mk.rowp(0x340, 2, b"[\\\\]"), mk.header(0x3FF)])[0]
        self.assertEqual(p.links[:3], [0x101, 0x888, 0])
        self.assertEqual("".join(c[0] for c in ttx.grid(p.raw(), p.nat, p.extra)[2][:4]), "ÄÖÖÜ")

    def test_nos(self):
        """Antwoord van NOS Teletekst in het echte formaat (zelfgemaakte inhoud)."""
        import teletekst
        d = {"prevPage": "100", "nextPage": "102", "prevSubPage": "", "nextSubPage": "101-2",
             "fastTextLinks": [{"title": "a", "page": "102"}, {"title": "b", "page": "601"}, {"title": "c", "page": "x/../y"}],
             "content": '<span class="green "> TT <a class="yellow" href="#101">101</a></span>\n'
                        '<span class="blue bg-blue ">&#xF020;&#xF07F;</span><span>&#xF021;</span>\n'
                        'Co&iuml;n &lt;b&gt; 12.345 133\n' + "\n" * 21
                        + '<span class="red "><a id="fastText1Red" class="red" href="#102"> nieuws</a></span><span class="green "> sport</span>\n'}
        rows, fast, nav = teletekst.parse_nos(d)
        self.assertEqual((len(rows), {len(r) for r in rows}), (25, {40}))
        self.assertEqual((rows[0][4], rows[1][1], rows[1][2]), (("1", 3, 0, 0), (0x7F, 4, 4, 1), (0x21, 7, 0, 1)))
        self.assertEqual("".join(c[0] for c in rows[2]).strip(), "Coïn <b> 12.345 133")
        self.assertEqual((fast, nav["nextSubPage"], nav["prevSubPage"]), (["102", "601", ""], "101-2", ""))
        self.assertEqual(teletekst.find_links(rows, fast), [(2, 16, 3, "133"), (24, 1, 6, "102"), (24, 8, 5, "601")])


if __name__ == "__main__":
    unittest.main()
