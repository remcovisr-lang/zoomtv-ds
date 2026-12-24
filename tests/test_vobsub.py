"""VobSub (dvd-ondertitels in mkv): eigen inpakker hier, los van dvdspu.py."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dvdspu  # noqa: E402

IDX = "# VobSub index file, v7\nsize: 720x480\npalette: 000000, ff0000, 00ff00, 0000ff, ffff00, 123456, 0, 0\n"


def pack(px, w, h, x=60, y=400, stop=200):
    halves = []
    for first in (0, 1):
        nib = []
        for r in range(first, h, 2):
            row, i = px[r * w:(r + 1) * w], 0
            while i < w:
                n = 1
                while i + n < w and row[i + n] == row[i] and n < 255:
                    n += 1
                if all(c == row[i] for c in row[i:]):
                    v, size = row[i], 4                  # tot het einde van de regel
                    n = w - i
                else:
                    v = n << 2 | row[i]
                    size = 1 if n < 4 else 2 if n < 16 else 3 if n < 64 else 4
                nib += [v >> 4 * k & 15 for k in reversed(range(size))]
                i += n
            nib += [0] * (len(nib) & 1)
        halves.append(bytes(nib[i] << 4 | nib[i + 1] for i in range(0, len(nib), 2)))
    a = 4 + len(halves[0])
    ctl = a + len(halves[1])
    x2, y2 = x + w - 1, y + h - 1
    box = bytes([x >> 4, (x & 15) << 4 | x2 >> 8, x2 & 255, y >> 4, (y & 15) << 4 | y2 >> 8, y2 & 255])
    c1 = b"\x03\x43\x21" + b"\x04\xff\x80" + b"\x05" + box + b"\x06" + (4).to_bytes(2, "big") + a.to_bytes(2, "big") + b"\x01\xff"
    nxt = ctl + 4 + len(c1)
    d = halves[0] + halves[1] + b"\0\0" + nxt.to_bytes(2, "big") + c1 + stop.to_bytes(2, "big") + nxt.to_bytes(2, "big") + b"\x02\xff"
    return (len(d) + 4).to_bytes(2, "big") + ctl.to_bytes(2, "big") + d


class VobSub(unittest.TestCase):
    def test_beeld_kleur_en_tijd(self):
        rnd, w, h, px = random.Random(3), 201, 37, []
        while len(px) < w * h:
            px += [rnd.randrange(4)] * rnd.choice((1, 2, 3, 4, 9, 15, 16, 40, 63, 64, 200, 300))
        px = px[:w * h]
        t = dvdspu.Track(IDX)
        t.add(10.0, pack(px, w, h))
        key, W, H, objs, kind = t.at(11)
        self.assertEqual((W, H, kind, objs[0][:4]), (720, 480, "dvd", (60, 400, w, h)))
        self.assertEqual(list(objs[0][4]), px)
        self.assertEqual([f"{c:08x}" for c in objs[0][5][:4]], ["00ff0000", "8800ff00", "ff0000ff", "ffffff00"])
        self.assertIsNone(t.at(9.9))
        self.assertIsNone(t.at(10 + 200 * 1024 / 90000 + 0.01))

    def test_vorm(self):
        self.assertAlmostEqual(576 * dvdspu.shape(720, 576, 2.35), 405)
        self.assertAlmostEqual(480 * dvdspu.shape(720, 480, 1.33), 540)
        self.assertEqual(dvdspu.shape(1920, 1080, 2.35), 1.0)

    def test_rommel(self):
        rnd, good = random.Random(4), pack([3, 0] * 400, 40, 20)
        for _ in range(500):
            b = bytearray(good[:rnd.randrange(4, len(good) + 1)])
            for _ in range(4):
                b[rnd.randrange(len(b))] = rnd.randrange(256)
            t = dvdspu.Track("")
            t.add(0, bytes(b))
            t.at(1)


if __name__ == "__main__":
    unittest.main()
