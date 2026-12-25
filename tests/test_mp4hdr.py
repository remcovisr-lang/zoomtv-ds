"""HDR herkennen in de kop van een mp4, ook in kleine stukjes en als de kop achteraan staat."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import dssubs  # noqa: E402
import hevcinfo  # noqa: E402


class Mp4(unittest.TestCase):
    def kop(self, naam):
        with open(os.path.join(HERE, "tests", naam), "rb") as f:
            return f.read(400_000)

    def test_soort(self):
        for naam, want in (("hdr10.mp4", "pq"), ("hdrlang.mp4", "pq"), ("lijnen.mp4", "sdr")):
            d, got = self.kop(naam), []
            m = dssubs.MkvSubs(None, None, print)
            m.on_hdr = got.append
            r = m.reader(0)
            for i in range(0, len(d), 777):
                r.feed(d[i:i + 777])
            self.assertEqual(got, [want], naam)

    def test_kop_achteraan(self):
        d, got = self.kop("hdr10.mp4"), []
        m = dssubs.MkvSubs(None, None, print)
        m.on_hdr = got.append
        m.reader(0).feed(d[:28] + b"\x7f\xff\xff\xffmdat" + bytes(500))
        self.assertEqual(got, [])
        m.reader(9999).feed(d[d.find(b"moov") - 4:])
        self.assertEqual(got, ["pq"])

    def test_oordeel(self):
        j = hevcinfo.judge
        self.assertEqual([j(16, 9, 9, 4), j(18, 9, 9, 4), j(1, 1, 1, 4), j(2, 2, 2, 0)], ["pq", "hlg", "sdr", "sdr"])
        self.assertEqual([j(2, 9, 9, 4), j(2, 2, 9, 4), j(2, 2, 2, 4), j(2, 9, 9, 0)], ["pq", "pq", None, "sdr"])
        self.assertEqual(hevcinfo.from_sei(b"abc\x4e\x01\x89\x18xyz"), "pq")
        self.assertIsNone(hevcinfo.from_sei(bytes(500)))

    def test_rommel(self):
        for b in (b"", b"abc", bytes(100), os.urandom(5000), b"\0\0\0\x20ftyp" + bytes(24) + b"\0\0\1\0moov" + os.urandom(248)):
            self.assertIn(hevcinfo.from_mp4(b, True), (None, "sdr"))


if __name__ == "__main__":
    unittest.main()
