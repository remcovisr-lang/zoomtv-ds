"""Lege live-buffer: één keer bijvullen in plaats van blijven haperen (dsengine.Refill, tsstore.Index.ready)."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import dsengine  # noqa: E402
import tsrelay  # noqa: E402
import tsstore  # noqa: E402


def simulate(supply, secs, lead=4.0):
    """supply(t) = tv-seconden die op tijd t binnen zijn. -> (tijdstippen 'stop', seconden dat er te weinig was, stilstand)"""
    r, pos, stops, short, held = dsengine.Refill(), 0.0, [], 0.0, 0.0
    for i in range(int(secs * 5)):
        t = i / 5
        end = lead + supply(t)
        do = r.feed(1000 + t, end - pos, end, False, False)
        if do == "stop":
            stops.append(t)
        if r.since:
            held += 0.2
        elif pos <= end:
            pos += 0.2
        else:
            pos += 0.2                               # DirectShow: de klok loopt door, ook zonder beeld
            short += 0.2
    return stops, short, held


class Bijvullen(unittest.TestCase):
    def test_gewoon(self):
        self.assertEqual(simulate(lambda t: t, 600), ([], 0.0, 0.0))

    def test_hik_van_de_provider(self):
        """6 s niets geleverd en nooit ingehaald: één onderbreking, daarna rustig."""
        stops, short, held = simulate(lambda t: t if t < 60 else max(60, t - 6), 600)
        self.assertEqual(len(stops), 1)
        self.assertLess(short, 0.7)
        self.assertLess(held, 7.5)

    def test_klokverschil(self):
        """Geluidskaart 0,05% sneller: na uren een lege buffer. Hooguit af en toe een korte onderbreking."""
        stops, short, held = simulate(lambda t: t * 0.9995, 5 * 3600)
        self.assertLessEqual(len(stops), 2)
        self.assertLess(short, 1.5)

    def test_te_trage_provider(self):
        """Structureel 10% te traag: dat is niet te repareren, maar niet vaker dan nodig stilzetten."""
        stops, _short, _held = simulate(lambda t: t * 0.9, 600)
        self.assertLess(len(stops), 14)

    def test_pauze(self):
        r = dsengine.Refill()
        self.assertEqual({r.feed(1000 + i, -1, 5, False, True) for i in range(5)}, {None})

    def test_geluid_telt_mee(self):
        with open(os.path.join(HERE, "tests", "klok.ts"), "rb") as f:
            d = f.read(3_000_000)
        s = tsrelay.TsStart()
        out = s.feed(d)
        ix = tsstore.Index(s.kind, s.vpid, tsrelay._has_key)
        ix.apid = s.apid
        ix.feed(out)
        self.assertIsNotNone(ix.a_now)
        self.assertLess(abs(ix.now - ix.a_now), 2)
        self.assertEqual(ix.ready(), min(ix.now, ix.a_now))

    def test_loslaten_wacht_nergens_op(self):
        """Windows: resp.close() blokkeert zolang de leesthread op een stilgevallen provider wacht."""
        import time
        import types
        cut = []

        class Resp:
            fp = types.SimpleNamespace(raw=types.SimpleNamespace(_sock=types.SimpleNamespace(shutdown=lambda how: cut.append(how))))

            def close(self):
                time.sleep(3)
        t0 = time.time()
        tsrelay._kill(Resp())
        self.assertLess(time.time() - t0, 0.3)
        self.assertEqual(len(cut), 1)                                    # de provider weet meteen dat we weg zijn


if __name__ == "__main__":
    unittest.main()
