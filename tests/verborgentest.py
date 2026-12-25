"""Test op de pc: laat madVR los als het beeld verborgen is (menu open)? Meet hoe lang loslaten duurt: zichtbaar, verborgen, verborgen
+ pauze, en verborgen met de omweg ZOOMTVDS_VERBORGEN. Geen provider, geen geluid, HDR van Windows blijft af. Resultaat: verborgentest.log."""
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
F = open(os.path.join(HERE, "verborgentest.log"), "w", encoding="utf-8", buffering=1)


def log(t):
    F.write(time.strftime("%H:%M:%S ") + str(t) + "\n")


from PySide6.QtWidgets import QApplication, QWidget      # noqa: E402
import dsengine                                          # noqa: E402
app = QApplication(sys.argv)
sc = next((s for s in app.screens() if "27" in s.name()), app.screens()[-1])
top = QWidget()
top.setWindowTitle("ZoomTV DS - test verborgen beeld (sluit vanzelf)")
top.setGeometry(sc.availableGeometry().adjusted(300, 200, -300, -200))
vid = QWidget(top)
top.show()
vid.setGeometry(0, 0, top.width(), top.height())
vid.show()


def pump(sec, until=lambda: False):
    t = time.time()
    while time.time() - t < sec and not until():
        app.processEvents()
        time.sleep(0.01)
    return time.time() - t


FILMS = [("SDR", os.path.join(HERE, "tests", "lijnen.mp4")), ("HDR", os.path.join(HERE, "tests", "hdrlang.mp4"))]
for way in ("", "1"):
    os.environ["ZOOMTVDS_VERBORGEN"] = way
    for name, film in FILMS:
        for state in ("zichtbaar", "verborgen", "verborgen+pauze") if not way else ("verborgen", "verborgen+pauze"):
            vid.show()
            p = dsengine.DSPlayer(vid, log=lambda t: log("   " + t))
            p._guard_t.stop()
            p["volume"] = 0
            p.geometry_changed()
            p.play(film)
            pump(15, lambda: (p.cached("ds-drawn")[1] or 0) > 40)
            if "verborgen" in state:
                vid.hide()
                if "pauze" in state:
                    p["pause"] = True
                pump(7)
            pid = p._proc.pid
            p._send(["suspend"])
            took = pump(9, lambda: p.cached("ds-suspended")[1] or not p.alive())
            log(f"UITKOMST omweg={way or 'nee'} {name} {state}: {'LOS' if p.cached('ds-suspended')[1] else 'HING, speler afgebroken' if not p.alive() else 'HANGT'} "
                f"na {took:.1f} s (pid {pid})")
            p.terminate()
            pump(0.5)
log("KLAAR")
