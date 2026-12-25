"""Test op de pc: HDR-film op beide schermen tegelijk, in twee complete ZoomTV's (melding 25-12-2026: tweede scherm slaat vast).
Tijdelijke instellingen, geen provider. Ronde 1: madVR + madVR, ronde 2: madVR + MPC Video Renderer. Resultaat: hdr2test.log."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
CHILD = bool(os.environ.get("ZOOMTVDS_SCHERM2"))
LOG = os.path.join(HERE, "hdr2test.log")
FILM = os.path.join(HERE, "tests", "hdrlang.mp4")
F = open(LOG, "a" if CHILD else "w", encoding="utf-8", buffering=1)


def log(t):
    F.write(time.strftime("%H:%M:%S ") + ("  [27] " if CHILD else "[34] ") + t + "\n")


def run():
    import faulthandler
    import zoomtv_ds as D
    from PySide6.QtCore import QTimer
    import winhdr
    real, st, beat = D.Z.HangWatch, {}, [time.time()]

    def watch():
        """hangt het venster zelf?"""
        while True:
            time.sleep(1)
            if time.time() - beat[0] > 4:
                log(f"VENSTER HANGT al {time.time() - beat[0]:.0f} s")
                if not st.get("dump"):
                    st["dump"] = True
                    faulthandler.dump_traceback(file=F, all_threads=True)
                time.sleep(4)

    def go(app):
        w = app.main_window
        osd = w.osd
        w.osd = lambda *a, **k: (log(f"melding: {a[0]}"), osd(*a, **k))[1]
        tick = QTimer(w)
        tick.timeout.connect(lambda: beat.__setitem__(0, time.time()))
        tick.start(250)
        threading.Thread(target=watch, daemon=True).start()
        other = lambda: next((s for s in app.screens() if s is not w.screen()), None)          # noqa: E731

        def film():
            w.player["volume"] = 0
            w.play_vod(FILM, "HDR-test", {"kind": "movie", "local": True}, from_start=True)

        def info():
            p = w.player
            dev = winhdr.device_of_window(int(w.video.winId()))
            log(f"tijd {p.position() or 0:.1f} · getekend {w.prop('ds-drawn')} · {(w.prop('video-params') or {}).get('gamma')} · "
                f"{p._renderer} · HDR {winhdr.state(dev)} · scherm {dev} · venster {w.video.width()}x{w.video.height()} · bezig {w.prop('ds-opening')}")
            QTimer.singleShot(2000, info)

        def step(fn):
            try:
                fn()
            except Exception:
                import traceback
                log("FOUT " + traceback.format_exc())

        def rate(name):
            """aantal getekende beelden per seconde over 4 s"""
            n0, t0, p0 = w.prop("ds-drawn") or 0, time.time(), w.player.position() or 0

            def done():
                n, t, p = w.prop("ds-drawn") or 0, time.time() - t0, (w.player.position() or 0) - p0
                log(f"{'GOED' if (n - n0) / t > 15 and p > 2.5 else 'FOUT'} {name}: {(n - n0) / t:.0f} beelden/s, tijd {p:.1f} s in {t:.1f} s")
            QTimer.singleShot(4000, done)

        if CHILD:
            def second():
                w.player.set_renderer("mpcvr")
                film()
            todo = ((3, lambda: w.player._guard_t.stop()), (4, film), (5, info), (14, lambda: rate("ronde 1, 27 inch madVR")),
                    (24, lambda: rate("ronde 1, 27 inch madVR, 10 s later")), (30, w.stop_vod), (34, second),
                    (44, lambda: rate("ronde 2, 27 inch MPC VR")), (52, lambda: rate("ronde 2, 27 inch MPC VR, 8 s later")))
        else:
            def grab(name, wait=1.0):
                im = [other().grabWindow(0).toImage().scaled(96, 54)]

                def again():
                    b = other().grabWindow(0).toImage().scaled(96, 54)
                    d = sum(im[0].pixel(x, y) != b.pixel(x, y) for x in range(96) for y in range(54)) / 5184
                    log(f"schermopname 27 inch {name}: {d:.0%} van het beeld veranderde in 1 s")
                QTimer.singleShot(int(wait * 1000), again)

            def end():
                w._quit_for_real = True
                t = time.time()
                w.close()
                log(f"dicht in {time.time() - t:.1f} s")
                finish()
            todo = ((3, w.showFullScreen), (4, lambda: w.player._guard_t.stop()), (5, film), (6, info), (12, lambda: rate("34 inch alleen")),
                    (18, lambda: w._partner.open(other())), (33, lambda: rate("34 inch met 27 inch erbij")), (34, lambda: grab("ronde 1")),
                    (44, lambda: grab("ronde 1 later")), (66, lambda: grab("ronde 2")), (67, lambda: rate("34 inch tijdens ronde 2")), (78, end))
        for t, fn in todo:
            QTimer.singleShot(int(t * 1000), lambda fn=fn: step(fn))
        return real(app)
    D.Z.HangWatch = go
    D.main()


def finish(code=""):
    """HDR van Windows terug zoals het was, tweede scherm weg, klaar."""
    try:
        import scherm2
        import winhdr
        p = getattr(scherm2, "_test_proc", None)
        if p is not None and p.poll() is None:
            log("tweede ZoomTV moest afgebroken worden")
            p.kill()
        for dev, on in START.items():
            s = winhdr.state(dev)
            if s and s[1] != on:
                import zoomtv_ds
                zoomtv_ds._set_hdr(dev, on)
                log(f"HDR van {dev} teruggezet naar {on}")
        dirs = os.path.join(TMP, "ZoomTV DS")
        for sub in ("", "Scherm 2"):
            try:
                with open(os.path.join(dirs, sub, "directshow.log"), encoding="utf-8") as f:
                    F.write(f"\n---- directshow.log {sub or 'hoofdscherm'}\n" + f.read())
            except OSError as e:
                log(f"geen logboek {sub}: {e}")
    except Exception as e:
        log(f"opruimen: {e!r}")
    log(f"KLAAR {code}")
    shutil.rmtree(TMP, ignore_errors=True)
    os._exit(0)


try:
    if CHILD:
        run()
    else:
        TMP = tempfile.mkdtemp(prefix="zoomtvds_test_")
        os.environ["APPDATA"] = TMP
        os.makedirs(os.path.join(TMP, "ZoomTV DS"))
        with open(os.path.join(TMP, "ZoomTV DS", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"settings_version": 7, "start_mode": "window", "ds_fs_default": True, "volume": 0, "win_hdr_auto": True,
                       "hdr_mode": "auto", "update_check": False, "rec_wake": False}, f)
        import scherm2
        import winhdr
        START = {n: (winhdr.state(n) or (0, False))[1] for n, _a, _t in winhdr._targets()}
        log(f"HDR van Windows vooraf: {START}")
        _popen = scherm2.subprocess.Popen

        def popen(args, **k):
            p = _popen([a if not str(a).endswith("zoomtv_ds.py") else os.path.abspath(__file__) for a in args], **k)
            scherm2._test_proc = p
            return p
        scherm2.subprocess = type("S", (), {**{k: getattr(scherm2.subprocess, k) for k in dir(scherm2.subprocess) if not k.startswith("__")},
                                            "Popen": staticmethod(popen)})
        t = threading.Timer(105, lambda: finish("NIET VANZELF AFGELOPEN"))       # hoe dan ook stoppen en opruimen
        t.daemon = True
        t.start()
        run()
except Exception:
    import traceback
    log("FOUT " + traceback.format_exc())
