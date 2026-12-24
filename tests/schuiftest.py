"""Meet op de pc of het beeld rustig blijft tijdens het schuiven van Superzoom. Volgt één witte lijn terwijl de sterkte
van 0 naar 100% en terug loopt; springt de lijn terug naar 'zonder Superzoom', dan is dat een schok.
Zonder provider. Resultaat: schuiftest.log (ca. 1 minuut)."""
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import dsengine as d                                             # noqa: E402
from PySide6.QtCore import QPoint, Qt, QTimer                    # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget              # noqa: E402

F = open(os.path.join(HERE, "schuiftest.log"), "w", encoding="utf-8", buffering=1)
PROBE = """float4 p0 : register(c0);
float4 main(float2 t : TEXCOORD0) : COLOR {
  float v = t.x < 0.25 ? p0.x : t.x < 0.5 ? p0.y : t.x < 0.75 ? 100 * t.x * 40 : 100 * t.y * 40;
  return float4(fmod(v, 64) / 64, floor(v / 64) / 64, 0, 1); }"""


def log(t):
    F.write(time.strftime("%H:%M:%S ") + t + "\n")


def inv(v, a):
    lo, hi, t = -1.0, 1.0, v * 2 - 1
    for _ in range(40):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if a * m + (1 - a) * m ** 3 < t else (lo, m)
    return (lo + 1) / 2


def main():
    app = QApplication(sys.argv)
    win = QWidget(None, Qt.WindowStaysOnTopHint)
    win.setWindowTitle("ZoomTV DS schuiftest - sluit vanzelf")
    win.setStyleSheet("background:black")
    win.setAttribute(Qt.WA_NativeWindow)
    win.resize(1260, 528)
    win.show()
    p = d.DSPlayer(win, log)
    p["volume"] = 0
    clip = os.path.join(HERE, "tests", "lijnen.mp4")

    def row():
        pt = win.mapToGlobal(QPoint(0, 0)) - win.screen().geometry().topLeft()
        im = win.screen().grabWindow(0, pt.x() + 200, pt.y() + 320, 300, 1).toImage()
        k = im.width() / 300
        xs = [x for x in range(im.width()) if im.pixelColor(x, 0).lightness() > 110]
        return 200 + sum(xs) / len(xs) / k if xs else None

    def drag(name):
        """2 x 2,5 s schuiven, elke 40 ms een stap; ondertussen zo vaak mogelijk kijken waar de lijn (25%) staat"""
        t0, seen, sent = time.time(), [], [-1]
        va, wa = 16 / 9, 1260 / 528

        def tick():
            t = time.time() - t0
            if t > 5.6:
                tm.stop()
                return report()
            s = int(min(100, t * 40) if t < 2.5 else max(0, 100 - (t - 2.5) * 40)) // 2 * 2
            if s != sent[0]:
                sent[0] = s
                p.set_zoom(mode=1, strength=s, crop=0)
            seen.append((time.time() - t0, row(), s))
        tm = QTimer(win)
        tm.timeout.connect(tick)
        tm.start(5)

        def report():
            xs = [x for _t, x, _s in seen]
            lost = sum(x is None for x in xs)
            v = [x for x in xs if x is not None]
            jumps = [round(b - a, 1) for a, b in zip(v, v[1:]) if abs(b - a) > 5]
            back = sum(1 for a, b, c in zip(v, v[1:], v[2:]) if abs(b - a) > 5 and (b - a) * (c - b) < 0)
            still = mx = 0.0
            for (ta, xa, _), (tb, xb, _) in zip(seen, seen[1:]):
                still = still + tb - ta if xa == xb else 0
                mx = max(mx, still) if 0.3 < tb < 4.7 else mx
            log(f"{name}: {len(seen)} keer gekeken, lijn van {min(v):.0f} tot {max(v):.0f} (hoort {0.25 * 1260:.0f} tot "
                f"{inv(0.25, d.sz_params(wa, va, {'strength': 100, 'crop': 0})[0]) * 1260:.0f}), sprongen {len(jumps)}: {jumps[:14]}, "
                f"heen-en-weer {back}, lijn weg {lost}, langste stilstand {mx * 1000:.0f} ms")

    def probe(rect):
        p._send(["proef", True, PROBE, list(rect)])

    def read(rect):
        pt = win.mapToGlobal(QPoint(0, 0)) - win.screen().geometry().topLeft()
        im = win.screen().grabWindow(0, pt.x(), pt.y(), 1260, 528).toImage()
        k, out = im.width() / 1260, []
        for x in (150, 450, 780, 1100):
            c = im.pixelColor(int(x * k), int(264 * k))
            out.append(round(c.red() / 255 * 64) + round(c.green() / 255 * 64) * 64)
        log(f"proef rect {rect}: p0 = {out[0]} x {out[1]}, tex op (780, 264) x {out[2] / 4000:.3f}, (1100, 264) y {out[3] / 4000:.3f}")

    steps = []
    for r in ("madvr", "mpcvr"):
        steps.append((3500, lambda r=r: (p.set_renderer(r), p.set_zoom(**{**d.ZOOM0, "mode": 1, "strength": 0, "crop": 0}), p.play(clip))))
        for lt in (False, True, True):
            steps += [(200, lambda lt=lt: p._send(["proef", lt])),
                      (7000, lambda r=r, lt=lt: drag(f"{r} {'licht' if lt else 'oud'}"))]
    steps.append((3500, lambda: (p.set_renderer("madvr"), p.set_zoom(**{**d.ZOOM0, "mode": 4}), p.play(clip))))
    for rect in ((0, 0, 1260, 528), (0, 0, 1260, 548), (0, 0, 1300, 528), (0, -10, 1260, 548), (-20, 0, 1300, 528)):
        steps += [(900, lambda rect=rect: probe(rect)), (100, lambda rect=rect: read(rect))]
    steps.append((100, lambda: log("KLAAR")))

    def nxt(i=0):
        if i >= len(steps):
            p.terminate()
            app.quit()
            return
        try:
            steps[i][1]()
        except Exception as e:
            log(f"stap {i}: {e!r}")
        QTimer.singleShot(steps[i][0], lambda: nxt(i + 1))
    QTimer.singleShot(1500, nxt)
    app.exec()


try:
    main()
except Exception:
    import traceback
    log("FOUT " + traceback.format_exc())
