"""Gelijk volume en nachtmodus (dsaudio.Loud) met nagemaakt geluid."""
import audioop
import math
import os
import struct
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dsaudio  # noqa: E402

RATE = 48000


def tone(level, secs, width=2, chans=2):
    """sinus met gemiddelde sterkte 'level' dB"""
    amp = min(0.99, 10 ** (level / 20) * math.sqrt(2)) * 32767
    one = b"".join(struct.pack("<h", int(amp * math.sin(2 * math.pi * 500 * i / RATE))) * chans for i in range(RATE // 10))
    return audioop.lin2lin(one * round(secs * 10), 2, width)


def run(loud, data, width=2, chans=2, block=1024):
    n = block * width * chans
    return b"".join(loud.process(data[i:i + n], width, chans, RATE) for i in range(0, len(data), n))


def lev(data, a, b, width=2, chans=2):
    k = RATE * width * chans
    return dsaudio.db(audioop.rms(data[int(a * 10) * k // 10:int(b * 10) * k // 10], width) / (1 << 8 * width - 1))


class Geluid(unittest.TestCase):
    def test_gelijk_volume(self):
        src = tone(-28, 30) + tone(-12, 10) + tone(-28, 40)             # programma, reclame, programma
        out = run(dsaudio.Loud(norm=True), src)
        self.assertEqual(len(out), len(src))
        a, b, c = lev(out, 25, 30), lev(out, 35, 40), lev(out, 75, 80)
        self.assertLess(max(a, b, c) - min(a, b, c), 1.5, (a, b, c))    # was 16 dB verschil
        self.assertLess(lev(out, 32, 33), -14)                          # reclame is binnen 2 s al flink zachter

    def test_stilte_blijft_stil(self):
        out = run(dsaudio.Loud(norm=True, night=True), tone(-20, 5) + tone(-70, 20))
        self.assertLess(lev(out, 20, 25), -52)

    def test_nacht(self):
        src = tone(-40, 5) + tone(-8, 5) + tone(-40, 5)
        out = run(dsaudio.Loud(night=True), src)
        self.assertGreater(lev(out, 3, 5), -38)                         # zacht wordt iets harder
        self.assertLess(lev(out, 7, 10), -17)                           # knal veel zachter
        self.assertLess(lev(out, 5.1, 5.3), -14)                        # en snel

    def test_nooit_vervormen(self):
        for width in (2, 3, 4):
            out = run(dsaudio.Loud(norm=True, night=True), tone(-45, 8, width) + tone(-3.2, 1, width), width)
            self.assertLessEqual(audioop.max(out, width) / (1 << 8 * width - 1), 0.945, width)

    def test_uit_is_onaangeroerd(self):
        src = tone(-20, 1)
        self.assertEqual(run(dsaudio.Loud(), src), src)

    def test_snel_genoeg(self):
        src = tone(-20, 10, 2, 6)
        t = time.time()
        run(dsaudio.Loud(norm=True, night=True), src, 2, 6)
        self.assertLess(time.time() - t, 2.0)                           # 10 s geluid (5.1) in ruim onder 2 s


if __name__ == "__main__":
    unittest.main()
