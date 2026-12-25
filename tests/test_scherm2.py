"""Tweede ZoomTV: eigen instellingen maken en terugvoegen (scherm2.py)."""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scherm2  # noqa: E402


def acc(n, **state):
    return {"name": n, "source": "xtream", "xt_server": f"http://{n}", "xt_user": n, "xt_pass": "geheim-" + n, "state": state}


def first(cur=0):
    a = [acc("a", favorites=["a1"]), acc("b", favorites=["b1"], vod_pos={"f": 1}), acc("c")]
    s = {"accounts": a, "account": cur, "theme": "bos", "volume": 70, "recordings": [{"id": 1}], "reminders": [1], "remote_on": True}
    top = a[cur]
    s.update({k: top[k] for k in ("source", "xt_server", "xt_user", "xt_pass")}, **top.pop("state"))
    return s


class Scherm2(unittest.TestCase):
    def test_ander_account(self):
        f = first()
        keep = copy.deepcopy(f)
        s = scherm2.make_settings(f, {})
        self.assertEqual(f, keep)                                        # de eerste blijft onaangeraakt
        self.assertEqual((s["account"], s["xt_user"], s["xt_pass"], s["favorites"], s["vod_pos"]), (1, "b", "geheim-b", ["b1"], {"f": 1}))
        self.assertEqual(s["accounts"][0]["state"]["favorites"], ["a1"])
        self.assertEqual((s["theme"], s["recordings"], s["reminders"], s["remote_on"], s["start_mode"]), ("bos", [], [], False, "fullscreen"))

    def test_onthoudt_eigen_keuzes(self):
        old = {**scherm2.make_settings(first(), {}), "volume": 20, "theme": "nacht", "source": "xtream", "xt_server": "http://c", "xt_user": "c",
               "recordings": [{"id": 9}]}
        s = scherm2.make_settings(first(), old)
        self.assertEqual((s["xt_user"], s["volume"], s["theme"], s["recordings"]), ("c", 20, "bos", [{"id": 9}]))

    def test_eigen_hdr_keuze(self):
        f = {**first(), "hdr_mode": "auto"}
        self.assertEqual(scherm2.make_settings(f, {})["hdr_mode"], "auto")
        old = {**scherm2.make_settings(f, {}), "hdr_mode": "uit"}
        self.assertEqual(scherm2.make_settings(f, old)["hdr_mode"], "uit")

    def test_een_account(self):
        f = first()
        f["accounts"] = f["accounts"][:1]
        s = scherm2.make_settings(f, {})
        self.assertEqual((s["account"], s["xt_user"], s["favorites"]), (0, "a", ["a1"]))

    def test_terugvoegen(self):
        f = first()
        b = scherm2.ident(f["accounts"][1])
        self.assertTrue(scherm2.merge_state(f, b, {"favorites": ["b1", "b2"], "iets": 1}))
        self.assertEqual(f["accounts"][1]["state"]["favorites"], ["b1", "b2"])
        self.assertNotIn("iets", f["accounts"][1]["state"])
        self.assertTrue(scherm2.merge_state(f, scherm2.ident(f), {"favorites": ["a2", "a1"]}))
        self.assertEqual(f["favorites"], ["a1", "a2"])
        self.assertFalse(scherm2.merge_state(f, "onbekend", {"favorites": []}))


if __name__ == "__main__":
    unittest.main()
