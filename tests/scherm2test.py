"""Test op de pc: een complete tweede ZoomTV op het andere scherm, met een nagemaakte provider en tijdelijke instellingen
(je eigen instellingen en accounts worden niet gebruikt). Resultaat: scherm2test.log."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
F = open(os.path.join(HERE, "scherm2test.log"), "w", encoding="utf-8", buffering=1)
with open(os.path.join(HERE, "tests", "klok.ts"), "rb") as _f:
    DATA = _f.read()


def log(t):
    F.write(time.strftime("%H:%M:%S ") + t + "\n")


class S(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        if "/live/" in u.path or u.path.endswith(".ts"):
            self.send_response(200)
            self.end_headers()
            n, t0 = 0, time.time()
            try:
                while n < len(DATA):
                    m = min(len(DATA), int((time.time() - t0 + 8) * len(DATA) / 90) // 188 * 188)
                    self.wfile.write(DATA[n:m])
                    n = m
                    time.sleep(0.05)
                time.sleep(20)
            except OSError:
                pass
            return
        act = (parse_qs(u.query).get("action") or [""])[0]
        out = {"": {"user_info": {"auth": 1, "status": "Active", "max_connections": "1"}, "server_info": {}},
               "get_live_categories": [{"category_id": "1", "category_name": "NL Test"}],
               "get_live_streams": [{"num": n, "name": f"Zender {n}", "stream_id": n, "category_id": "1"} for n in (1, 2, 3)]}.get(act, [])
        b = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    tmp = tempfile.mkdtemp(prefix="zoomtvds_test_")
    os.environ["APPDATA"] = tmp
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    accs = [dict(name=n, source="xtream", xt_server=url, xt_user=n, xt_pass="x", xt_format="auto") for n in ("testA", "testB")]
    os.makedirs(os.path.join(tmp, "ZoomTV DS"))
    with open(os.path.join(tmp, "ZoomTV DS", "settings.json"), "w", encoding="utf-8") as f:
        json.dump({**accs[0], "accounts": accs, "account": 0, "settings_version": 7, "start_mode": "window", "ds_fs_default": True,
                   "volume": 0, "theme": "bos", "update_check": False}, f)
    import zoomtv_ds as D
    from PySide6.QtCore import QTimer
    bad, real, st = [0], D.Z.HangWatch, {}

    def check(name, ok, extra=""):
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {name} {extra}")

    def go(app):
        w = app.main_window
        osd = w.osd
        w.osd = lambda *a, **k: (log(f"melding: {a[0]}"), osd(*a, **k))[1]
        other = lambda: next((s for s in app.screens() if s is not w.screen()), None)          # noqa: E731
        P = lambda: w._partner                                                              # noqa: E731

        def fill():
            """hoe gevuld is het andere scherm: aandeel van de meest voorkomende kleur"""
            im = other().grabWindow(0).toImage().scaled(64, 36)
            c = [im.pixel(x, y) & 0xF0F0F0 for y in range(36) for x in range(64)]
            return max(map(c.count, set(c))) / len(c)

        def grab():
            """tijd in het klokbeeld op het andere scherm (7 vakken), zie livetest.py"""
            im = other().grabWindow(0).toImage()
            k = im.width() / 1280
            y0 = (im.height() - im.width() * 9 / 16) / 2
            return sum((im.pixelColor(int((105 + i * 170) * k), int(y0 + 325 * k)).lightness() > 128) << i for i in range(7))

        def a():
            check("zenders geladen", len(w.channels) == 3, str(len(w.channels)))
            check("twee schermen", other() is not None)
            if other() is None:
                return end()
            w.play(0)
            st["f"] = fill()
            P().open(other())

        def b():
            check("tweede ZoomTV draait en heeft contact", P().running() and P().link is not None and bool(P().other), str(P().other))
            log(f"andere scherm: grootste kleurvlak was {st['f']:.0%}, nu {fill():.0%}")
            P().link.send(speel="Zender 2")

        def c():
            t = grab()
            check("beeld op het andere scherm", 1 <= t <= 60, f"klok {t} s, {P().other}")
            st["t"] = t
            check("allebei speelt", P().playing() and P().other.get("speelt") is True)
            check("hoofdscherm houdt het geluid", w._opt("mute") in (False, None, "no"))

        def d():
            t = grab()
            check("beeld loopt door", 2 <= t - st["t"] <= 6, f"klok {st['t']} -> {t} s")
            st["c"] = time.time()
            P().close(wait=10)
            check("tweede ZoomTV sluit", not P().running(), f"in {time.time() - st['c']:.1f} s")
            check("hoofdscherm speelt door", P().playing())
            P().open(other())                                              # nog een keer, nu samen dicht

        def e():
            check("tweede keer openen", P().link is not None)
            t = time.time()
            w._quit_for_real = True
            w.close()
            check("samen dicht", not P().running(), f"in {time.time() - t:.1f} s")
            end()

        def end():
            log(f"KLAAR, {bad[0]} fout")
            QTimer.singleShot(300, lambda: os._exit(0))

        def step(fn):
            try:
                fn()
            except Exception:
                import traceback
                bad[0] += 1
                log("FOUT " + traceback.format_exc())
        for t, fn in ((7, a), (17, b), (22, c), (26, d), (46, e)):
            QTimer.singleShot(t * 1000, lambda fn=fn: step(fn))
        return real(app)
    D.Z.HangWatch = go
    try:
        D.main()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


try:
    main()
except Exception:
    import traceback
    log("FOUT " + traceback.format_exc())
