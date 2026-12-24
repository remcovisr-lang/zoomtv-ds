"""Test op de pc: een provider die even hapert. Blijft het beeld daarna haperen (oud gedrag) of niet (bijvullen)?
Telt hoe vaak het beeld per seconde verandert. Resultaat: hapertest.log."""
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import dsengine as d                                             # noqa: E402
from PySide6.QtCore import QPoint, Qt, QTimer                    # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget              # noqa: E402

F = open(os.path.join(HERE, "hapertest.log"), "w", encoding="utf-8", buffering=1)
DATA = open(os.path.join(HERE, "tests", "teller.ts"), "rb").read()


def log(t):
    F.write(time.strftime("%H:%M:%S ") + t + "\n")


class S(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        """Levert in stoten van 1 s met 3 s voorsprong; na 6 s een hik van 4 s die nooit ingehaald wordt."""
        self.send_response(200)
        self.end_headers()
        n, t0 = 0, time.time()
        try:
            while n < len(DATA):
                t = time.time() - t0
                t = int(t) if t < 6 else max(5, int(t - 4))
                m = min(len(DATA), int((t + 3) * len(DATA) / 45) // 188 * 188)
                self.wfile.write(DATA[n:m])
                n = m
                time.sleep(0.02)
            time.sleep(30)
        except OSError:
            pass


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    app = QApplication(sys.argv)
    w = QWidget(None, Qt.WindowStaysOnTopHint)
    w.setWindowTitle("ZoomTV DS hapertest - sluit vanzelf")
    w.setStyleSheet("background:black")
    w.setAttribute(Qt.WA_NativeWindow)
    w.resize(960, 540)
    w.show()
    p = d.DSPlayer(w, log)
    p["volume"] = 0
    bad = [0]

    def smooth(name, want, secs=6.0):
        """Het beeld toont zijn eigen nummer als 8 vakken: hoeveel beelden per seconde kwamen er echt langs, en hoe lang stond het stil?"""
        pt = w.mapToGlobal(QPoint(0, 0)) - w.screen().geometry().topLeft()
        t0, last, still, gaps, seen = time.time(), None, time.time(), [], 0
        while time.time() - t0 < secs:
            app.processEvents()
            im = w.screen().grabWindow(0, pt.x(), pt.y() + 208, 960, 4).toImage()
            k = im.width() / 8
            num = sum((im.pixelColor(int((i + 0.5) * k), im.height() // 2).lightness() > 128) << i for i in range(8))
            now = time.time()
            if num != last:
                seen += 1
                gaps.append(now - still)
                last, still = num, now
            time.sleep(0.004)
        gaps.append(time.time() - still)
        gaps = gaps[1:]
        slow, total = sum(g > 0.12 for g in gaps), sum(g for g in gaps if g > 0.12)
        ok = want is None or (seen / secs > want and slow == 0)
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {name}: {seen / secs:.1f} beelden/s van de 25, {slow}x haperen (samen {total:.1f} s, langste "
            f"{max(gaps):.2f} s), positie {p.position()}, voorraad {p.cached('demuxer-cache-duration')[1]}")

    def play(refill):
        p.set_renderer("madvr")
        p._send(["set", "ds-refill", refill])
        p.play(f"http://127.0.0.1:{srv.server_address[1]}/live/hik.ts")
    steps = []
    for refill in ("no", "yes"):
        nm = "met bijvullen" if refill == "yes" else "oud gedrag"
        steps += [(2500, lambda r=refill: play(r)), (100, lambda n=nm: smooth(n + ", vóór de hik", 23, 2.0)),
                  (9500, lambda: None), (100, lambda n=nm, r=refill: smooth(n + ", ná de hik", 23 if r == "yes" else None, 10.0))]
    steps += [(100, lambda: log(f"KLAAR, {bad[0]} fout"))]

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
