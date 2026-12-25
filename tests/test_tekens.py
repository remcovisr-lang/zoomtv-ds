"""Speciale tekens in ondertitels: codering, dubbel omgezette tekst, HTML-codes, losse accenten."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dssubs as S  # noqa: E402

NL = "Eén café, géén idee: ‘België’ – coördinatie, reünie… “ça va?” € 5 à ñ ß ø"


class Tekens(unittest.TestCase):
    def test_goed_blijft_goed(self):
        for t in (NL, "♪ La la ♪", "NÃO, MANHÃ É ASSIM", "MANHÃ ", "CAFÉ» «É»", "Привет, мир", "Dvořák žluťoučký", "日本語", "Âge â l'âme", "Übergröße"):
            self.assertEqual(S.decode(t.encode()), t)

    def test_windows_tekst(self):
        self.assertEqual(S.decode(NL.encode("cp1252")), NL)
        self.assertEqual(S.decode("é".encode("cp1252")), "é")
        for lang, cp, t in (("pol", "cp1250", "Zażółć gęślą jaźń"), ("rus", "cp1251", "Привет, как дела?"), ("tr", "cp1254", "Işık ğüzel şey"),
                            ("gre", "cp1253", "Καλημέρα κόσμε")):
            self.assertEqual(S.decode(t.encode(cp), lang), t)

    def test_een_fout_teken_verpest_niet_alles(self):
        raw = (NL + "\n").encode() * 3 + b"caf\xe9\n"
        self.assertEqual(S.decode(raw), (NL + "\n") * 3 + "café\n")

    def test_dubbel_omgezet(self):
        for t in ("één", "“ja” ‘nee’ – …", "♪ hé ♪", "€ 5", "reünie à la carte"):
            twice = "".join(bytes([b]).decode("cp1252", "ignore") or chr(b) for b in t.encode())
            self.assertEqual(S.decode(twice.encode()), t)
        self.assertEqual(S.repair("voilÃ , daar"), "voilà, daar")

    def test_utf16(self):
        for raw in (NL.encode("utf-16"), NL.encode("utf-16-le"), NL.encode("utf-16-be")):
            self.assertEqual(S.decode(raw), NL)

    def test_opschonen(self):
        self.assertEqual(S.clean("caf&eacute; &#39;s &#x2019; AT&T R&B; &amp;")[0], "café 's ’ AT&T R&B; &")
        self.assertEqual(S.clean("cafe\u0301\u200b \u202aja\u202c\ufeff")[0], "café ja")
        self.assertEqual(S.clean("<i>é</i>\r\nà")[0], "\x01é\n\x01à")

    def test_cursief(self):
        for text, ass, want in (("<i>a</i>\nb", False, "\x01a\nb"), ("<i>a\nb</i>\nc", False, "\x01a\n\x01b\nc"), ("a\n<i>b</i>", False, "a\n\x01b"),
                                ("{\\i1}a{\\i0}\\Nb", True, "\x01a\nb"), ("<i>a</i> <i>b\nc</i>", False, "\x01a b\n\x01c")):
            self.assertEqual(S.clean(text, ass)[0], want)

    def test_bestand(self):
        srt = "1\n00:00:01,000 --> 00:00:02,000\nEén reünie\n\n2\n00:00:03,000 --> 00:00:04,000\nça va…\n"
        for raw in (srt.encode(), srt.encode("utf-8-sig"), srt.encode("cp1252"), srt.encode("utf-16"), srt.replace("\n", "\r\n").encode("cp1252")):
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "film.nl.srt")
                with open(p, "wb") as f:
                    f.write(raw)
                self.assertEqual([c[2] for c in S.parse_file(p)], ["Eén reünie", "ça va…"])

    def test_in_de_film(self):
        for kind, raw in ((0, "Eén reünie".encode("cp1252")), (0, "Eén reünie".encode()), (1, "0,0,Default,,0,0,0,,Eén reünie".encode("cp1252"))):
            m = S.MkvSubs(None, None, print)
            m.tracks[2], cues = (kind, None), []
            m.block(b"\x82\x00\x00\x00" + raw, 0, 1000, cues)
            self.assertEqual(cues[0][3], "Eén reünie")


if __name__ == "__main__":
    unittest.main()
