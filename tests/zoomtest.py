"""Meet op de pc of zoomstanden en Superzoom kloppen (witte lijnen op bekende plekken) en of Ctrl+J werkt.
Zonder provider. Resultaat: zoomtest.log. Duurt ongeveer een minuut."""
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import dsengine as d                                             # noqa: E402
from PySide6.QtCore import QPoint, Qt, QTimer                    # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget              # noqa: E402

F = open(os.path.join(HERE, "zoomtest.log"), "w", encoding="utf-8", buffering=1)
VX, VY = (0.1, 0.25, 0.5, 0.75, 0.9), (0.2, 0.8)


def log(t):
    F.write(time.strftime("%H:%M:%S ") + t + "\n")


def groups(vals):
    """middens van aaneengesloten lichte stukken"""
    out, st = [], None
    for i, v in enumerate(vals + [0]):
        if v > 110 and st is None:
            st = i
        elif v <= 110 and st is not None:
            out.append((st + i - 1) / 2)
            st = None
    return out


def expected(w, h, z, evr):
    z = {**z, "mode": 0} if evr and z["mode"] == 1 else dict(z)
    x, y, rw, rh = d.zoom_rect(w, h, 16 / 9, z)
    ex, ey = [x + v * rw for v in VX], [y + v * rh for v in VY]
    sz = d.sz_params(w / h, 16 / 9, z) if z["mode"] == 1 and not evr else None
    if sz:
        a, c = sz

        def inv(v):
            lo, hi, t = -1.0, 1.0, v * 2 - 1
            for _ in range(50):
                m = (lo + hi) / 2
                lo, hi = (m, hi) if a * m + (1 - a) * m ** 3 < t else (lo, m)
            return (lo + 1) / 2
        ex, ey = [inv(v) * w for v in VX], [(0.5 + (v - 0.5) / (1 - c)) * h for v in VY]
    return [v for v in ex if 3 < v < w - 3], [v for v in ey if 3 < v < h - 3]


def main():
    app = QApplication(sys.argv)
    win = QWidget(None, Qt.WindowStaysOnTopHint)
    win.setWindowTitle("ZoomTV DS meettest - sluit vanzelf")
    win.setStyleSheet("background:black")
    win.setAttribute(Qt.WA_NativeWindow)
    win.resize(1260, 528)
    win.show()
    p = d.DSPlayer(win, log)
    p["volume"] = 0
    clip = os.path.join(HERE, "tests", "lijnen.mp4")
    steps, bad = [], [0]

    def grab():
        pt = win.mapToGlobal(QPoint(0, 0)) - win.screen().geometry().topLeft()
        return win.screen().grabWindow(0, pt.x(), pt.y(), win.width(), win.height()).toImage()

    def check(r, z):
        im = grab()
        w, h = im.width(), im.height()
        ex, ey = expected(w, h, {**d.ZOOM0, **z}, r == "evr")
        row = [im.pixelColor(x, int(h * 0.62)).lightness() for x in range(w)]
        col = [im.pixelColor(int(w * 0.58), y).lightness() for y in range(h)]
        gx, gy = groups(row), groups(col)
        ok = len(gx) == len(ex) and len(gy) == len(ey) and all(abs(a - b) < 4 for a, b in zip(gx + gy, ex + ey))
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {r} {z}: x {[round(v) for v in gx]} verwacht {[round(v) for v in ex]}, "
            f"y {[round(v) for v in gy]} verwacht {[round(v) for v in ey]}")

    def lit():
        im = grab()
        w, h = im.width(), im.height()
        n = sum(im.pixelColor(x, y).lightness() > 90 for y in range(4, int(h * 0.7), 2) for x in range(4, int(w * 0.6), 2))
        return n

    for r in ("madvr", "mpcvr", "evr"):
        steps.append((3500, lambda r=r: (p.set_renderer(r), p.set_zoom(**d.ZOOM0), p.play(clip))))
        for z in ({"mode": 0}, {"mode": 1, "strength": 30, "crop": 5}, {"mode": 1, "strength": 100, "crop": 0},
                  {"mode": 2}, {"mode": 4}, {"mode": 0, "video-zoom": 0.3}):
            steps.append((1300, lambda z=z: p.set_zoom(**{**d.ZOOM0, **z})))
            steps.append((50, lambda r=r, z=z: check(r, z)))
    a = {}
    steps += [(3500, lambda: (p.set_renderer("madvr"), p.set_zoom(**d.ZOOM0), p.play(clip))),
              (100, lambda: a.update(v0=lit())), (1500, lambda: p.madvr_key(0x4A, True)),
              (100, lambda: a.update(v1=lit()))]

    def finish():
        on = a["v0"] > a["v1"]
        log(f"Ctrl+J: lichte punten voor {a['v0']}, na {a['v1']} -> "
            f"{'werkt' if abs(a['v0'] - a['v1']) > 150 else 'GEEN EFFECT'}; gegevens stonden {'aan, nu uit' if on else 'uit, nu aan'}")
        if not on and abs(a["v0"] - a["v1"]) > 150:
            p.madvr_key(0x4A, True)                     # weer uit
    steps += [(1500, finish), (3500, lambda: p.play(clip)),
              (100, lambda: log(f"na opnieuw openen: {lit()} lichte punten")),
              (100, lambda: log(f"KLAAR, {bad[0]} fout"))]

    def nxt(i=0):
        if i >= len(steps):
            p.terminate()
            app.quit()
            return
        ms, fn = steps[i]
        try:
            fn()
        except Exception as e:
            log(f"stap {i}: {e!r}")
        QTimer.singleShot(ms, lambda: nxt(i + 1))
    QTimer.singleShot(1500, nxt)
    app.exec()


try:
    main()
except Exception:
    import traceback
    log("FOUT " + traceback.format_exc())
