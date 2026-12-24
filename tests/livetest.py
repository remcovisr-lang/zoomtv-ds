"""Test op de pc: live pauzeren, terugspoelen, terug naar live, en HDR-herkenning. Met een nagemaakte provider op deze
pc zelf (geen verbinding met de echte). Het beeld toont de tijd als 7 witte/zwarte vakken. Resultaat: livetest.log."""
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

F = open(os.path.join(HERE, "livetest.log"), "w", encoding="utf-8", buffering=1)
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
    w.setWindowTitle("ZoomTV DS live-test - sluit vanzelf")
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

    def rng():
        st = p.cached("demuxer-cache-state")[1] or {}
        r = (st.get("seekable-ranges") or [{}])[0]
        return r.get("start"), r.get("end")

    def check(name, ok_extra=True):
        s, pos = shown(), p.position()
        ok = pos is not None and abs(s + 0.5 - pos) < 1.2 and ok_extra
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {name}: beeld toont {s} s, positie {pos and round(pos, 2)}, bereik {rng()}")

    def hdr(name, want):
        g = (p.cached("video-params")[1] or {}).get("gamma")
        bad[0] += g != want
        log(f"{'GOED' if g == want else 'FOUT'} beeldtype {name}: {g} (verwacht {want})")

    def play(r):
        p.set_renderer(r)
        p.play(f"http://127.0.0.1:{srv.server_address[1]}/live/klok.ts")

    steps = []
    for r in ("madvr", "mpcvr"):
        steps += [(6000, lambda r=r: play(r)), (100, lambda r=r: check(f"{r} live")), (100, lambda: hdr("live", "bt.1886")),
                  (500, lambda: p.__setitem__("pause", True)), (6000, lambda: mem.update(p=p.position(), e=rng()[1])),
                  (100, lambda r=r: check(f"{r} 6 s gepauzeerd (positie vast, bereik groeit)",
                                          abs(p.position() - mem["p"]) < 0.1 and rng()[1] - mem["e"] > 4)),
                  (3000, lambda: p.__setitem__("pause", False)), (100, lambda r=r: check(f"{r} weer verder")),
                  (3000, lambda: p.command("seek", "-10", "relative")), (100, lambda r=r: check(f"{r} 10 s terug")),
                  (3000, lambda: p.command("seek", str(rng()[1] - 1.5), "absolute")),
                  (100, lambda r=r: check(f"{r} terug naar live", rng()[1] - p.position() < 9)),
                  (100, lambda: p._send(["suspend"])), (1500, lambda: None),
                  (3000, lambda: p._send(["resume"])), (100, lambda r=r: check(f"{r} na loslaten en hervatten"))]
    steps += [(3000, lambda: (p.set_renderer("mpcvr"), p.play(os.path.join(HERE, "tests", "hdr10.mp4")))),
              (100, lambda: hdr("HDR10-film", "pq")), (100, lambda: log(f"KLAAR, {bad[0]} fout"))]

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
