"""Vangnet: instellingen herstellen, vastgelopen speler herkennen, schijfruimte, wektijd, stille fouten."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vangnet as V  # noqa: E402


class Settings(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.f = os.path.join(self.d, "settings.json")
        V.restored, V.notes[:] = "", []

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_nieuw(self):
        self.assertIsNone(V.load_json(self.f))
        self.assertEqual(V.notes, [])

    def test_kapot_wordt_hersteld(self):
        for bad in (b"", b"\0" * 500, b'{"favorites": ["a"', b"[]", b"\xff\xfe\x00"):
            V.save_json(self.f, {"favorites": ["a", "b"]})
            with open(self.f, "wb") as f:
                f.write(bad)
            V.restored = ""
            self.assertEqual(V.load_json(self.f), {"favorites": ["a", "b"]}, bad)
            self.assertTrue(V.restored)
            self.assertEqual(json.load(open(self.f)), {"favorites": ["a", "b"]})
            self.assertTrue(os.path.exists(self.f + ".beschadigd"))

    def test_hooguit_laatste_wijziging_kwijt(self):
        for n in range(4):
            V.save_json(self.f, {"n": n})
            os.utime(self.f)
        open(self.f, "w").write("")
        self.assertGreaterEqual(V.load_json(self.f)["n"], 2)

    def test_kapotte_kopie_overslaan(self):
        c = os.path.join(self.d, "reservekopie")
        os.makedirs(c)
        for n, text, t in (("settings-20260101.json", '{"x": 1}', 100), ("settings-20260102.json", "", 200)):
            p = os.path.join(c, n)
            open(p, "w").write(text)
            os.utime(p, (t, t))
        open(self.f, "w").write("")
        self.assertEqual(V.load_json(self.f), {"x": 1})

    def test_zonder_kopie(self):
        open(self.f, "w").write("{")
        self.assertIsNone(V.load_json(self.f))
        self.assertIn("geen reservekopie", V.notes[0])
        self.assertTrue(os.path.exists(self.f + ".beschadigd"))

    def test_fout_bij_omzetten_laat_bestand_heel(self):
        V.save_json(self.f, {"x": 1})
        with self.assertRaises(TypeError):
            V.save_json(self.f, {"x": object()})
        self.assertEqual(V.load_json(self.f), {"x": 1})

    def test_hooguit_zeven_kopieen(self):
        c = os.path.join(self.d, "reservekopie")
        os.makedirs(c)
        for n in range(12):
            p = os.path.join(c, f"settings-202601{n + 1:02d}.json")
            open(p, "w").write('{"x": 1}')
            os.utime(p, (n + 1, n + 1))
        V.save_json(self.f, {"x": 2})
        self.assertEqual(len(os.listdir(c)), V.KEEP)
        self.assertEqual(sorted(os.listdir(self.d)), ["reservekopie", "settings.json"])


class Guard(unittest.TestCase):
    def guard(self):
        from dsengine import HangGuard
        return HangGuard()

    def test_oude_speler(self):
        g = self.guard()
        self.assertEqual([g.step() for _ in range(100)], [""] * 100)

    def test_stil(self):
        g = self.guard()
        g.pulse(0, "")
        self.assertEqual([bool(g.step()) for _ in range(8)], [False] * 7 + [True])

    def test_traag_openen_mag(self):
        for job, opening, limit in (("load", False, 45), ("", True, 45), ("", False, 15), ("place", False, 15)):
            g = self.guard()
            for n in range(60):
                g.pulse(n, job)
                if g.step(opening):
                    break
            self.assertEqual(n, limit, job)


class Rest(unittest.TestCase):
    def test_ruimte(self):
        self.assertEqual(V.expected(3600), 3_600_000_000)
        self.assertGreater(V.expected(3600, "NPO 1 4K"), V.expected(3600, "NPO 1"))
        old, V.free = V.free, lambda p: 3 << 30
        try:
            self.assertEqual(V.space_warning("x", 600), "")
            self.assertIn("3,0 GB vrij", V.space_warning("x", 7200))
        finally:
            V.free = old
        self.assertGreater(V.free("/bestaat/niet/map"), 0)

    def test_wekker(self):
        w = V.WakeTimer()
        t = time.time() + 999
        self.assertEqual([w.set(t), w.set(t), w.set(None), w.set(None)], [True, False, True, False])

    def test_stil(self):
        got = []
        V.note = got.append
        try:
            for _ in range(3):
                try:
                    raise OSError("mis http://server:80/live/jan/geheim/1.ts")
                except Exception:
                    V.quiet()
        finally:
            V.note = None
        self.assertEqual(len(got), 1)
        self.assertNotIn("geheim", got[0])


class Redder(unittest.TestCase):
    def test_wanneer(self):
        from dsengine import must_rescue as m
        self.assertFalse(m("suspend", 2, 0, 0))
        self.assertTrue(m("suspend", 3, 0, 0))
        self.assertFalse(m("load", 30, 0, 0))            # langzaam openen, venster doet het gewoon: laten gaan
        self.assertFalse(m("load", 0, 0, 30))            # alleen het venster bezig: niet de schuld van de speler
        self.assertTrue(m("place", 8, 0, 9))
        self.assertTrue(m("", 0, 8, 9))
        self.assertFalse(m("suspend", 0, 0, 0, 1.0))
        self.assertTrue(m("load", 4, 0, 0, 0, "stoppen"))
        self.assertFalse(m("load", 3, 0, 0, 0, "stoppen"))
        self.assertTrue(m("suspend", 0, 0, 0, 1.6))      # beeld verborgen: eerder ingrijpen


if __name__ == "__main__":
    unittest.main()
