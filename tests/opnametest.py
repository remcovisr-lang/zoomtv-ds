"""Test op de pc: opnemen en zwarte balken weghalen. Met een nagemaakte provider op deze
pc zelf (geen verbinding met de echte). Het beeld toont de tijd als 7 witte/zwarte vakken. Resultaat: opnametest.log."""
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import dsengine as d                                             # noqa: E402
from PySide6.QtCore import QPoint, Qt, QTimer                    # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget              # noqa: E402

F = open(os.path.join(HERE, "opnametest.log"), "w", encoding="utf-8", buffering=1)
DATA = open(os.path.join(HERE, "tests", "klok.ts"), "rb").read()


def log(t):
    F.write(time.strftime("%H:%M:%S ") + t + "\n")


class S(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        n, t0 = 0, time.time()                                  # per kijker, anders begint de eerste opnieuw als de tweede komt
        try:
            while n < len(DATA):                                 # 10 s vooruit, daarna op normale snelheid
                m = min(len(DATA), int((time.time() - t0 + 10) * len(DATA) / 90) // 188 * 188)
                self.wfile.write(DATA[n:m])
                n = m
                time.sleep(0.05)
            time.sleep(30)
        except OSError:
            pass


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    app = QApplication(sys.argv)
    w = QWidget(None, Qt.WindowStaysOnTopHint)
    w.setWindowTitle("ZoomTV DS opname-test - sluit vanzelf")
    w.setStyleSheet("background:black")
    w.setAttribute(Qt.WA_NativeWindow)
    w.resize(960, 540)
    w.show()
    p = d.DSPlayer(w, log)
    p["volume"] = 0
    bad, mem = [0], {}

    def shown():
        pt = w.mapToGlobal(QPoint(0, 0)) - w.screen().geometry().topLeft()
        im = w.screen().grabWindow(0, pt.x(), pt.y(), 960, 540).toImage()
        k = im.width() / 1280
        return sum((im.pixelColor(int((105 + i * 170) * k), int(325 * k)).lightness() > 128) << i for i in range(7))

    def check(name, want, tol=1.6):
        s = shown()
        ok = want is not None and abs(s - want) <= tol
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {name}: beeld toont {s} s, verwacht ongeveer {want and round(want, 1)}, positie {p.position()}")

    def edge():
        """Hoeveel van de randen is zwart? (bovenste en onderste rij van het venster)"""
        pt = w.mapToGlobal(QPoint(0, 0)) - w.screen().geometry().topLeft()
        im = w.screen().grabWindow(0, pt.x(), pt.y(), w.width(), w.height()).toImage()

        def dark(y):
            n = [im.pixelColor(int(x * im.width() / 60), y).lightness() < 25 for x in range(8, 52)]
            return sum(n) / len(n)
        return dark(6), dark(im.height() - 7)

    def bars(name, black, cropped):
        b, e = p.cached("ds-bars")[1], edge()
        is_crop = isinstance(b, list) and abs(b[1] - 0.128) < 0.01 and abs(b[3] - 0.128) < 0.01
        ok = is_crop == cropped and (min(e) > 0.9 if black else max(e) < 0.6)
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {name}: balken gevonden {b}, rand zwart {e[0]:.2f}/{e[1]:.2f}")

    url = f"http://127.0.0.1:{srv.server_address[1]}/live/klok.ts"
    r1, r2 = (os.path.join(tempfile.gettempdir(), f"zds_opname{i}.ts") for i in (1, 2))
    for f in (r1, r2):
        if os.path.exists(f):
            os.remove(f)

    def size(name, f, low):
        n = os.path.getsize(f) if os.path.exists(f) else 0
        ok = n > low
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {name}: {n / 1e6:.1f} MB {p.cached('ds-rec-error')[1] or ''}")

    def start(r):
        p.set_renderer(r)
        p.play(url)

    def balk(r):
        p.set_zoom(mode=5)
        p.set_renderer(r)
        p.play(os.path.join(HERE, "tests", "balken.mp4"))

    steps = [(8000, lambda: start("madvr")),
             (100, lambda: mem.update(pos=p.position())),
             (5000, lambda: p.record(r1, None)),                      # vanaf wat je ziet
             (100, lambda: log(f"opname begint {p.cached('ds-rec-from')[1]} s voor live")),
             (1500, lambda: p.record("")),
             (100, lambda: size("opname 1", r1, 1_000_000)),
             (300, lambda: p.record(r2, 0)),                           # vanaf nu (live)
             (100, lambda: mem.update(live=(p.cached("demuxer-cache-state")[1] or {}).get("seekable-ranges", [{}])[0].get("end"))),
             (3000, lambda: None),
             (4000, lambda: p.play(url)),                             # opnieuw verbonden: verder in hetzelfde bestand
             (100, lambda: mem.update(n=os.path.getsize(r2))),
             (3000, lambda: None),
             (100, lambda: size("opname 2 groeit door na opnieuw verbinden", r2, mem["n"])),
             (500, lambda: p.record("")),
             (2500, lambda: p.play(r1)),
             (100, lambda: check("opname 1 afspelen (begint bij wat je zag)", mem["pos"] - 1 + (p.position() or 0), 2.6)),
             (2500, lambda: p.play(r2)),
             (100, lambda: check("opname 2 afspelen (begint bij live)", mem["live"] - 1 + (p.position() or 0), 2.6)),
             (100, lambda: w.resize(1290, 540))]
    if len(sys.argv) > 1:
        steps = steps[-1:]
    for r in () if "hdr" in sys.argv else ("madvr", "mpcvr", "evr"):
        steps += [(1200, lambda r=r: balk(r)), (6000, lambda: None),
                  (2500, lambda r=r: bars(f"{r} balken weg", False, True)),
                  (8000, lambda r=r: bars(f"{r} nog steeds (niet heen en weer)", False, True)),
                  (100, lambda r=r: r == "evr" or bars(f"{r} beeld werd groter: niets afgesneden", False, False))]
    def on_hdr(kind):                                            # doet alsof Windows 1,5 s nodig heeft voor HDR
        mem.update(hint=(kind, round(time.time() - mem["t"], 2)))
        threading.Timer(1.5, lambda: p._send(["hdr-done", True, True])).start()

    def hdr_open():
        p.on_hdr = on_hdr
        p.set_renderer("madvr")
        p.set_zoom(mode=5)
        mem.update(t=time.time(), hint=None)
        p.play(os.path.join(HERE, "tests", "hdr10.mkv"))

    def hdr_check():
        g, ok = (p.cached("video-params")[1] or {}).get("gamma"), mem["hint"] and mem["hint"][0] == "pq"
        ok = ok and g == "pq" and (p.position() or 0) > 0.5 and p.cached("ds-bars")[1] != "fout"
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} HDR vooraf bekend: {mem['hint']}, beeldtype {g}, positie {p.position()}, "
            f"balken {p.cached('ds-bars')[1]}")

    steps += [(7500, hdr_open), (100, hdr_check), (100, lambda: log(f"KLAAR, {bad[0]} fout"))]

    def nxt(i=0):
        if i >= len(steps):
            p.terminate()
            return app.quit()
        try:
            steps[i][1]()
        except Exception as e:
            bad[0] += 1
            log(f"FOUT stap {i}: {e!r}")
        QTimer.singleShot(steps[i][0], lambda: nxt(i + 1))
    QTimer.singleShot(1200, nxt)
    app.exec()


try:
    main()
except Exception:
    import traceback
    log("FOUT " + traceback.format_exc())
if "schuif" in sys.argv:
    import subprocess
    subprocess.call([sys.executable, os.path.join(HERE, "tests", "schuiftest.py")])
if "zoom" in sys.argv:
    subprocess.call([sys.executable, os.path.join(HERE, "tests", "zoomtest.py")])
