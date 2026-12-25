"""ZoomTV DS: ZoomTV met DirectShow als speler (LAV Splitter + LAV Video/Audio + madVR, zoals MPC-HC).

Alle bediening, lijsten, gids, films en series komen uit de gewone ZoomTV-code (zoomtv.py e.a., hier
meegekopieerd). Dit bestand vervangt alleen de speler: mpv eruit, dsengine.DSPlayer erin. Wat aan mpv vastzit
(RTX VSR, flip-modus, AI-shaders, HDR-automatiek van ZoomTV, beeld-in-beeld) staat in ZoomTV DS uit: madVR
regelt beeld en HDR zelf, met de instellingen die je ook in MPC-HC gebruikt.

Instellingen: %APPDATA%\\ZoomTV DS (bij de eerste start overgenomen van ZoomTV)."""
import os
import re
import shutil
import sys
import threading
import time

# Bouwcontrole: bouw_installer.ps1 start de nieuwe ZoomTV DS.exe zo één keer. Laadt alles?
if os.environ.get("ZOOMTVDS_BUILDCHECK"):
    try:
        from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets  # noqa: F401
        import dsengine, dsosd, dssubs, hevcinfo, scherm2, teletekst, zoomtv  # noqa: E401,F401
        os._exit(0)
    except BaseException:
        import traceback
        with open(os.environ["ZOOMTVDS_BUILDCHECK"], "w", encoding="utf-8") as _f:
            _f.write(traceback.format_exc())
        os._exit(3)

import config          # in deze kopie: APP_NAME = "ZoomTV DS"


def _first_start():
    """Eerste keer: account, favorieten, lijsten en de opgeslagen zenders/gids van ZoomTV overnemen."""
    old = os.path.join(os.path.dirname(config.MAIN_DIR), "ZoomTV")
    if os.path.exists(config.SETTINGS_FILE) or not os.path.exists(os.path.join(old, "settings.json")):
        return
    os.makedirs(config.SETTINGS_DIR, exist_ok=True)
    shutil.copy2(os.path.join(old, "settings.json"), config.SETTINGS_FILE)
    for d in ("cache", "logos"):
        if os.path.isdir(os.path.join(old, d)):
            try:
                shutil.copytree(os.path.join(old, d), os.path.join(config.SETTINGS_DIR, d), dirs_exist_ok=True)
            except Exception:
                pass


_first_start()

import zoomtv as Z                                  # noqa: E402
import dsengine                                     # noqa: E402
import scherm2                                      # noqa: E402
import tsrelay                                      # noqa: E402,F401  (snelle adressen, ook voor lijsten en gids)
import vangnet                                      # noqa: E402
from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication          # noqa: E402

FROZEN = bool(getattr(sys, "frozen", False))
# Met start.bat in de programmamap (zo kan Claude het via de gedeelde map lezen), geïnstalleerd in %APPDATA%\\ZoomTV DS.
DS_LOG = os.path.join(config.SETTINGS_DIR if FROZEN else os.path.dirname(os.path.abspath(__file__)),
                      "directshow2.log" if scherm2.SECOND and not FROZEN else "directshow.log")
Z.APP_NAME, Z.APP_VERSION, Z.MainWindow.APP_VERSION = config.APP_NAME, config.DS_VERSION, config.DS_VERSION


def ds_log(text):
    try:
        os.makedirs(config.SETTINGS_DIR, exist_ok=True)
        with open(DS_LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


class _HdrSignal(QObject):
    kind = Signal(str)
    text = Signal(str, int)
    lost = Signal()


class _NoMpv:
    """ZoomTV DS gebruikt geen mpv; alleen nodig omdat MainWindow een 'mpv-module' meekrijgt."""
    lazy_decoder = None

    class MPV:
        def __init__(self, *a, **k):
            raise RuntimeError("ZoomTV DS gebruikt geen mpv")


def init_player(self):
    os.makedirs(config.SETTINGS_DIR, exist_ok=True)
    ds_log(f"===== ZoomTV DS {Z.APP_VERSION} gestart{' (geïnstalleerd)' if FROZEN else ''}{' op scherm 2' if scherm2.SECOND else ''} =====")
    vangnet.note = self._log_note
    for n in vangnet.notes:
        self._log_note(n)
    if vangnet.restored:
        QTimer.singleShot(3000, lambda: self.osd(f"Je instellingen waren beschadigd.\nDe reservekopie van {vangnet.restored} is teruggezet.", 10000))
    elif vangnet.notes:
        QTimer.singleShot(3000, lambda: self.osd("Je instellingen waren beschadigd en konden niet worden hersteld.\n"
                                                 "Heb je een back-up, zet die dan terug via ZoomTV > Account en zenders.", 12000))
    self.player = dsengine.DSPlayer(self.video, ds_log, self.s.get("ds_renderer") or "madvr")
    self.player.subs.auto_nl = lambda: bool(self.s.get("sub_auto_nl", True))
    import dssubs
    self._sub_layer = dssubs.make_layer(self)
    self._hdr_signal = _HdrSignal()                 # van de leesthread naar het venster
    self._hdr_signal.kind.connect(lambda k: _on_hdr(self, k))
    self.player.on_hdr = self._hdr_signal.kind.emit
    import dsosd
    self._msg_osd = dsosd.MessageOsd(self)
    import teletekst
    self._ttx = teletekst.Reader(self, ds_log)
    sc = Z.QShortcut(Z.QKeySequence("X"), self)
    sc.activated.connect(self._ttx.toggle)
    self._hdr_signal.text.connect(self._msg_osd.message)
    self.player.on_text = self._hdr_signal.text.emit
    self._hdr_signal.lost.connect(lambda: _on_lost(self))
    self.player.on_lost = self._hdr_signal.lost.emit
    self.player.warm(self.s.get("xt_server"))
    self._sync_iv, self._flip_on, self._flip_busy = 1, False, None
    try:
        self.player["volume"] = int(self.s["volume"])
    except Exception:
        vangnet.quiet()
    try:
        self.windowHandle().screenChanged.connect(lambda *_: QTimer.singleShot(800, self._zoom_for_screen))
    except Exception:
        vangnet.quiet()
    self._partner = scherm2.Partner(self, ds_log)
    if scherm2.SECOND and not self.s.get("sound_both"):      # begint stil: het grote scherm heeft het geluid
        self.player["mute"] = True
        self._tell_quiet = True
    self.poll_timer.start()
    self.epg_timer.start()
    self.rec_timer = QTimer(self)
    self.rec_timer.setInterval(5000)
    self.rec_timer.timeout.connect(self.scheduler_tick)
    self.rec_timer.start()
    QTimer.singleShot(4000, self.scheduler_tick)
    self._awake, self._awake_timer = None, QTimer(self)
    self._awake_timer.setInterval(2000)
    self._awake_timer.timeout.connect(lambda: _keep_awake(self))
    self._awake_timer.start()
    self.update_account_button()
    self.load_playlist()
    try:
        self.tray = None
        if not scherm2.SECOND:
            self.init_tray()
    except Exception:
        self.tray = None
    self.remote = None
    self.apply_remote(quiet=True)
    try:                                   # eigen updater.py: kijkt naar latest-ds.json, nooit naar het gewone ZoomTV
        from updater import Updater
        self.updater = Updater(self, config.DS_VERSION, FROZEN)
        if not scherm2.SECOND:
            QTimer.singleShot(45000, lambda: self.updater and self.updater.check())
    except Exception:
        self.updater = None


def _awake_state(self):
    """'beeld' = geen schermbeveiliging en scherm aan (er speelt iets), 'pc' = alleen niet in slaap (opname), '' = vrij.
    mpv deed dit in ZoomTV zelf (stop-screensaver); madVR en LAV doen het niet."""
    playing = self.player and not self.video.idle and (self.current is not None or self.vod is not None)
    paused = self.prop("pause") in (True, "yes")
    if playing and not paused and self.isVisible() and not self.isMinimized() and not self._slept:
        return "beeld"
    w = _second(self)
    if w is not None and w.want:
        return "beeld"
    nxt = getattr(self, "_next_rec", None)
    if playing and not paused or any(r["status"] == "bezig" for r in self.recs) \
            or nxt and self.s.get("rec_wake", True) and 0 < nxt - time.time() < 300:    # net gewekt voor een opname: wakker blijven
        return "pc"
    return ""


def _keep_awake(self, want=None):
    want = _awake_state(self) if want is None else want
    if want == self._awake:
        return
    self._awake = want
    if sys.platform == "win32":
        import ctypes                              # ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
        f = ctypes.windll.kernel32.SetThreadExecutionState
        f.argtypes, f.restype = [ctypes.c_uint32], ctypes.c_uint32
        ok = f(0x80000000 | {"beeld": 3, "pc": 1}.get(want, 0))
        ds_log(f"scherm wakker houden: {want or 'uit'}{'' if ok else ' (mislukt)'}")


def _nothing(self, *a, **k):
    return None


def _second(self):
    w = getattr(self, "_tweede", None)
    return w if w is not None and not w.closing else None


def _open_second(self, big=None, chan=None):
    """Tweede beeld openen (tweedebeeld.py). big: heel scherm, liefst op het andere scherm. chan: zender van dit account."""
    from tweedebeeld import SecondWindow
    w = _second(self)
    new = w is None
    if new:
        w = self._tweede = SecondWindow(self, ds_log)
    if new or big is not None:
        w.show_on((w._other() or self.screen()) if big else self.screen(), bool(big))
    if chan is None:
        return w.panel.isVisible() or w.cur or w.toggle_panel()
    cur = self.s.get("account", 0)
    if self.max_connections() <= 1 and len(w.accounts()) > 1:      # dit account is al bezig: zelfde zender bij het andere zoeken
        w.want_name = chan.name
        w.acc = next(i for i in range(len(w.accounts())) if i != cur) if w.default_account() == cur else w.default_account()
        w.toggle_panel() if not w.panel.isVisible() else w.open_accounts(w.acc)
        return
    w.open_accounts(cur)
    w.play(chan)


def _open_pip(self, i):
    if scherm2.SECOND:
        return self.osd("Beeld-in-beeld is alleen beschikbaar op je hoofdscherm", 4000)
    _open_second(self, None, self.channels[i])


def _close_pip(self):
    w = _second(self)
    if w is not None:
        w.close()


def _free_account(self):
    """Het grote beeld gaat spelen: gebruikt het tweede beeld hetzelfde account en mag er maar 1, dan stopt het tweede."""
    w = _second(self)
    if w is not None and w.want and w.cur_acc == self.s.get("account", 0) and self.max_connections() <= 1:
        w.close()
        self.osd("Beeld-in-beeld gestopt: je account ondersteunt één zender tegelijk", 4000)


M = Z.MainWindow
M.init_player = init_player
for _name in ("update_vsr", "_flip_tick", "_apply_shaders", "_after_win_hdr", "_apply_hdr_peak", "_perf_adapt", "_check_passthrough",
              "update_present", "_set_fps_override", "_auto_refresh", "_set_aspect_override", "clear_superzoom", "_speed_check",
              "_kick_video"):
    if hasattr(M, _name):
        setattr(M, _name, _nothing)
def _on_lost(self):
    """Speler onverwacht weg. Live tv herstelt zichzelf (gewone herverbinding); een film gaat hier verder waar hij was."""
    v = self.vod
    self._log_note(f"speler onverwacht gestopt tijdens {'film' if v else 'live' if self.want_play else 'niets'}: opnieuw gestart")
    if v is None:
        return
    v["lost"] = v.get("lost", 0) + 1
    if v["lost"] > 3:                                # deze film krijgt de speler steeds stuk: niet eindeloos blijven proberen
        self.vod = None
        self.osd("Deze titel kan nu niet worden afgespeeld.\nProbeer het later opnieuw.", 8000)
        return self.exit_player() if self.player_mode else None
    pos = int(v.get("last_pos") or v.get("resume") or 0)
    for k in ("running", "first_pos_at", "seek_target"):
        v.pop(k, None)
    v.update(seek_to=pos if pos > 5 else None, seen=None, started=time.time() + 3, moved=time.time() + 3)
    self.osd("Afspelen wordt hervat…", 3000)

    def again():
        pt = getattr(self, "_partner", None)
        if getattr(self, "_hdr_busy", False) or (pt is not None and pt.hdr_hold):        # Windows is nog bezig met HDR: nog niet openen
            v["started"] = v["moved"] = time.time() + 3
            return QTimer.singleShot(400, again)
        if self.vod is v:
            v["started"] = v["moved"] = time.time()
            self.player["pause"] = False
            self.player.play(v["url"])
    QTimer.singleShot(1200, again)


_orig_vod_watchdog = M._vod_watchdog


def _vod_watchdog(self, v, pos, idle):
    """Zolang DirectShow een film nog aan het openen is (LAV opent sommige films pas na 10-25 s), niet als
    'komt niet op gang' tellen - anders begon ZoomTV steeds opnieuw."""
    if self.prop("ds-opening"):
        v["moved"] = v["started"] = time.time()
        return False
    return _orig_vod_watchdog(self, v, pos, idle)


M._vod_watchdog = _vod_watchdog
_orig_nudge = M._vod_nudge


def _vod_nudge(self, v, pos, now):
    """Speler nog bezig met springen (geen teken van leven)? Dan geen extra sprong erbovenop: dat maakt het alleen trager."""
    beat = self.prop("ds-beat")
    if v.get("running") and beat and 2 < now - beat < 20:
        v["moved"] = now
        return False
    return _orig_nudge(self, v, pos, now)


M._vod_nudge = _vod_nudge


def _update_superzoom(self):
    """Zoomstand en Superzoom-instellingen naar de speler; die rekent de plaats van het beeld zelf uit."""
    if self.player:
        self.player.set_zoom(mode=int(self.zoom_mode), strength=int(self.s["superzoom_strength"]),
                             crop=int(self.s["superzoom_crop"]))


_orig_set_zoom = M.set_zoom


def _sz_osd(self):
    self.osd(f"Superzoom {self.s['superzoom_strength']}%  ·  bijsnijden {self.s['superzoom_crop']}%", 1800)


def _with_sz_osd(fn):
    """Na elke wijziging van Superzoom (schuif, toets, menu) kort linksboven de stand tonen."""
    def run(self, *a, **k):
        fn(self, *a, **k)
        _sz_osd(self)
    return run


for _name in ("set_superzoom_strength", "set_superzoom_crop", "superzoom_strength", "superzoom_crop"):
    if hasattr(M, _name):
        setattr(M, _name, _with_sz_osd(getattr(M, _name)))


def _set_zoom(self, mode, *a, **k):
    _orig_set_zoom(self, mode, *a, **k)
    self.update_superzoom()
    if self.zoom_mode == 1 and not k.get("quiet"):
        _sz_osd(self)
    if self.zoom_mode == 1 and not k.get("quiet") and (self.s.get("ds_renderer") or "madvr") == "evr":
        self.osd("Superzoom is niet beschikbaar met EVR.\nKies een andere videoweergave.", 4000)


def _reset_manual(self):
    """Zoom resetten (R): handmatige zoom en verschuiving weg, en bij Superzoom ook sterkte en bijsnijden standaard."""
    for k in ("video-zoom", "video-pan-x", "video-pan-y"):
        self.player[k] = 0.0
    if self.zoom_mode == 1:
        for k in ("superzoom_strength", "superzoom_crop"):
            self.s[k] = config.DEFAULTS[k]
        self.update_superzoom()
        self.osd("Standaardzoom hersteld")
    else:
        self.osd("Standaardzoom hersteld")


M.reset_manual = _reset_manual
M.update_superzoom = _update_superzoom
M.set_zoom = _set_zoom


def _start_autocrop(self, gen, tries=0):
    """Zwarte balken: de speler kijkt zelf geregeld (dsengine._check_bars); hier alleen melden wat hij vond."""
    if gen != self.crop_gen or not self.player:
        return
    b = self.prop("ds-bars")
    if b is None and tries < 8:
        return QTimer.singleShot(1000, lambda: _start_autocrop(self, gen, tries + 1))
    if b == "fout":
        self.osd("Bijsnijden is niet beschikbaar met deze videoweergave", 4000)
    else:
        self.osd("Zwarte balken verwijderd" if b and max(b) > 0.01 else "Zwarte balken worden gezocht…")


M.start_autocrop = _start_autocrop

# ---- opnemen: de speler schrijft rechtstreeks uit de live-buffer (dsengine.record), dus ook wat al voorbij is
M._next_record_part = _nothing                      # opnieuw verbonden: gewoon verder in hetzelfde bestand
_orig_record_now, _orig_record_programme = M.record_now, M.record_programme
_orig_tick, _orig_stop_playback = M.scheduler_tick, M.stop_playback


def _with_ago(self, ago, fn):
    self.player.rec_ago = ago
    try:
        return fn()
    finally:
        self.player.rec_ago = 0.0
        if self.live_rec and ago != 0.0:
            QTimer.singleShot(1500, lambda: _tell_from(self))


def _tell_from(self):
    back = self.prop("ds-rec-from") or 0
    if self.live_rec and back > 20:
        self.osd(f"Opname gestart, inclusief de laatste {back / 60:.0f} minuten" if back >= 90 else f"Opname gestart, inclusief de laatste {back:.0f} seconden", 4000)


def _record_now(self):
    """O: opnemen vanaf het beeld dat je nu ziet, ook als je achterloopt op live."""
    if self.player:
        _with_ago(self, None, lambda: _orig_record_now(self))


def _record_programme(self, i, prog):
    """Programma dat al bezig is: ook het begin erbij, voor zover dat nog in de live-buffer zit."""
    ago = 0.0
    if self.current == i and self.want_play and self.vod is None:
        ago = max(0.0, time.time() - prog[0].timestamp() + 60 * int(self.s["pad_before"]))
    return _with_ago(self, ago, lambda: _orig_record_programme(self, i, prog))


def _scheduler_tick(self):
    err = self.prop("ds-rec-error") if self.live_rec and self.player else ""
    rec = self._rec(self.live_rec) if err else None
    if rec is not None:
        rec["error"] = err
        self.stop_recording(rec, "mislukt")
        self.osd(f"Opname gestopt: {err}", 6000)
    _orig_tick(self)


def _stop_playback(self):
    """Stoppen met kijken verbreekt de verbinding: een opname via de speler netjes afronden."""
    if self.vod is None and self.live_rec:
        rec = self._rec(self.live_rec)
        if rec is not None:
            self.stop_recording(rec, "gestopt")
    _orig_stop_playback(self)


M.record_now, M.record_programme = _record_now, _record_programme
M.scheduler_tick, M.stop_playback = _scheduler_tick, _stop_playback
_orig_menu = M.build_context_menu


def _build_context_menu(self):
    """Het gewone ZoomTV-menu, met onderaan de keuze madVR / MPC Video Renderer / EVR."""
    from PySide6.QtGui import QActionGroup
    m = _orig_menu(self)
    pt = getattr(self, "_partner", None)
    other = [s for s in QApplication.screens() if s is not self.screen()]
    if pt is not None and (scherm2.SECOND or pt.running()):
        both = m.addAction(Z.T.micon("audio"), "Geluid op beide schermen")
        both.setCheckable(True)
        both.setChecked(bool(self.s.get("sound_both")))
        both.triggered.connect(pt.set_both)
    if scherm2.SECOND:
        m.addAction(Z.T.micon("close"), "Tweede scherm sluiten", self.close)
    elif pt is not None and pt.running():
        ts = m.addMenu(Z.T.micon("guide2"), "Tweede scherm")
        if self.current is not None and self.vod is None and pt.link:
            name = self.channels[self.current].name
            ts.addAction(f"{name} op het tweede scherm bekijken", lambda: pt.link and pt.link.send(speel=name))
        ts.addAction("Naar voorgrond", lambda: pt.open(None))
        ts.addAction("Sluiten", lambda: pt.may_close() and pt.close())
    elif pt is not None and other:
        m.addAction(Z.T.micon("guide2"), f"Tweede scherm openen op {other[0].name()}", lambda: pt.open(other[0]))
    tw = Z.QMenu(m) if scherm2.SECOND else m.addMenu(Z.T.micon("tv"), "Beeld-in-beeld")
    tw.addAction("Openen", lambda: _open_second(self, False))
    if _second(self):
        tw.addSeparator()
        _second(self).fill_menu(tw)
        tw.addSeparator()
        tw.addAction("Beeld-in-beeld sluiten", self.close_pip)
    if getattr(self, "_ttx", None) is not None:
        m.addAction(Z.T.micon("list"), "Teletekst\tX", self._ttx.toggle)
    sub = m.addMenu(Z.T.micon("zoom"), "Videoweergave")
    grp = QActionGroup(sub)
    cur = self.s.get("ds_renderer") or "madvr"
    for key, (_clsid, name) in dsengine.RENDERERS.items():
        a = sub.addAction(name, lambda k=key: _set_renderer(self, k))
        a.setCheckable(True)
        a.setChecked(key == cur)
        grp.addAction(a)
    return m


def _set_renderer(self, key):
    self.s["ds_renderer"] = key
    self.save_now()
    self.player.set_renderer(key)
    extra = " (zonder Superzoom)" if key == "evr" and self.zoom_mode == 1 else ""
    self.osd(f"Videoweergave: {dsengine.RENDERERS[key][1]}{extra}", 3000)


M.build_context_menu = _build_context_menu
_orig_apply_settings = M.apply_settings


def _apply_settings(self):
    if not str(self.s.get("audio_device") or "auto").startswith("ds/"):          # oude keuze van de mpv-versie
        self.s["audio_device"] = "auto"
    if self.s.get("refresh_mode") == "auto":
        self.s["refresh_mode"] = ""
    _orig_apply_settings(self)
    if self.player:
        self.player.set_renderer(self.s.get("ds_renderer") or "madvr")


M.apply_settings = _apply_settings
_orig_handle_key = M.handle_key


def _handle_key(self, k):
    """Teletekst open: cijfers, pijltjes, Backspace en Esc zijn dan voor teletekst."""
    r = getattr(self, "_ttx", None)
    if r is not None and r.active() and r.key(k):
        return None
    return _orig_handle_key(self, k)


M.handle_key = _handle_key


def _ttx_open(main):
    r = getattr(main, "_ttx", None)
    return r is not None and r.active()


def _quiet(cls, name):
    """Dit onderdeel komt niet vanzelf in beeld zolang teletekst open is."""
    orig = getattr(cls, name)

    def run(self, *a, **k):
        return None if _ttx_open(self.main) else orig(self, *a, **k)
    setattr(cls, name, run)


for _cls, _name in ((Z.ControlBar, "show_bar"), (Z.TopNav, "pop"), (Z.ChannelBanner, "pop"), (Z.MiniGuide, "pop"), (Z.ChannelOverlay, "slide_in")):
    _quiet(_cls, _name)
_orig_check_edge = M.check_edge


def _check_edge(self):
    """Muis bij teletekst: alleen de muisaanwijzer tonen en weer verbergen, geen balk of menu's laten openschuiven."""
    if not _ttx_open(self):
        return _orig_check_edge(self)
    self._ttx.clear_view()
    if self.player_mode:
        pos, now = Z.QCursor.pos(), time.time()
        if pos != self._last_pos:
            self._last_pos, self._last_move = pos, now
        self.set_cursor_hidden(now - self._last_move > 3)
    return None


def _ttx_on_top(name):
    """Na het opnieuw neerleggen van de muislaag hoort ook teletekst daar weer bovenop."""
    orig = getattr(M, name)

    def run(self, *a, **k):
        orig(self, *a, **k)
        if _ttx_open(self):
            self._ttx.raise_()
    setattr(M, name, run)


M.check_edge = _check_edge
_ttx_on_top("raise_osds")
_ttx_on_top("_place_catcher")
import extras                                       # noqa: E402
_k = next((k for k in extras.KEYS if any("ndertitel" in what for _t, what in k[2])), extras.KEYS[-1])
_k[2].append(("X", "Teletekst. Typ een paginanummer of blader met de pijltjes"))
M.vsr_state = lambda self: 0.0
M.hdr_info = lambda self: {"pq": "HDR10", "hlg": "HLG"}.get((self.prop("video-params") or {}).get("gamma"), "")

import winhdr                                       # noqa: E402
_set_hdr = winhdr.set_hdr


def _change_hdr(w, dev, on):
    """Windows-HDR echt omzetten. In een hulpthread: Windows wacht dan op alle vensters, dus dit venster moet blijven antwoorden
    (op 25-12-2026 liep het tweede scherm hierop vast). En de andere ZoomTV laat madVR eerst even los."""
    from PySide6.QtCore import QEventLoop
    pt, got, t = getattr(w, "_partner", None), [], time.time()
    w._hdr_busy = True

    def pump(until, sec):
        end = time.time() + sec
        while not until() and time.time() < end:
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
            time.sleep(0.01)
        return until()
    try:
        if pt is not None and pt.link is not None:
            pt.hdr_ask()
            if not pump(lambda: pt.hdr_free or pt.link is None, 6):
                ds_log("HDR: het andere scherm liet niet op tijd los")
        th = threading.Thread(target=lambda: got.append(_set_hdr(dev, on)), daemon=True, name="hdr")
        th.start()
        if not pump(lambda: not th.is_alive(), 12):
            ds_log(f"HDR: Windows antwoordt na {time.time() - t:.0f} s nog niet, zonder HDR verder")
            return False
        return bool(got and got[0])
    finally:
        w._hdr_busy = False
        if pt is not None and pt.link is not None:
            pt.hdr_ready()


def _switch_hdr(dev, on):
    """Windows-HDR omzetten: eerst madVR laten loslaten, want die schakelt het scherm zelf (via NVIDIA) naar HDR."""
    w = getattr(QApplication.instance(), "main_window", None)
    p = getattr(w, "player", None)
    if not p:
        return _set_hdr(dev, on)
    t = time.time()
    early = getattr(w, "_hdr_early", False)             # tijdens het openen: er is nog geen beeld om los te laten
    ok = _change_hdr(w, dev, on) if early else p.switch_hdr(lambda: _change_hdr(w, dev, on))
    if ok:
        p.hdr_on, w._hdr_changed = bool(on), True
    if not early:
        p._send(["hdr-done", p.hdr_on, False])
    ds_log(f"HDR van Windows {'aan' if on else 'uit'}: {'gelukt' if ok else 'mislukt'} in {time.time() - t:.1f} s"
           f"{' (vooraf)' if early else ''}")
    return ok


_orig_hdr_auto = M._win_hdr_auto


HDR_NAME = re.compile(r"(?<![A-Za-z])(HDR(10)?\+?|HLG|Dolby[ ._-]?Vision|DoVi)(?![A-Za-z])", re.I)


def _named_hdr(self):
    """Noemt de titel of zendernaam HDR? Sommige providers laten de HDR-gegevens uit het bestand weg (25-12-2026 16:21)."""
    v = self.vod
    c = self.channels[self.current] if v is None and self.current is not None and self.current < len(self.channels) else None
    return bool(HDR_NAME.search(str(v.get("title") if v else c.name if c else "")))


def _hdr_note(self):
    """Onthouden op welk scherm ZoomTV zelf HDR heeft aangezet, ook als het daarna hard wordt afgesloten."""
    dev = next((d for d, was in self._hdr_initial.items() if not was and self.player and self.player.hdr_on), "")
    if dev != (self.s.get("hdr_zelf") or ""):
        self.s["hdr_zelf"] = dev
        self.save_now()


def _hdr_users(self):
    """Stond Windows-HDR op dit scherm al aan voordat ZoomTV eraan kwam? Dan is dat de keuze van de gebruiker en blijft het aan, ook bij
    gewoon beeld (melding 25-12-2026 15:52: HDR viel op de 27 inch steeds uit). ZoomTV zet alleen uit wat het zelf heeft aangezet."""
    dev = self._hdr_screen(time.time())
    last = getattr(self, "_hdr_last", None)
    if last and last[0] == self.player._seq and last[1]:      # voor deze film heeft ZoomTV het aangezet
        return False
    if dev == self.s.get("hdr_zelf"):                # vorige keer door ZoomTV aangezet en niet netjes afgesloten: gewoon weer uit
        self._hdr_initial.setdefault(dev, False)
    if dev in self._hdr_initial:
        return bool(self._hdr_initial[dev])
    key = (self.player._seq, dev)
    if getattr(self, "_hdr_own", (None, False))[0] != key:
        st = winhdr.state(dev)
        self._hdr_own = (key, bool(st and st[1]))
        if self._hdr_own[1]:
            ds_log(f"HDR van Windows op {dev} stond al aan: blijft aan, ook bij gewoon beeld")
    return self._hdr_own[1]


def _win_hdr_auto(self, is_hdr):
    """Als ZoomTV, maar vlotter terug naar gewoon beeld: 3 s i.p.v. 15 s, en na stoppen 5 s i.p.v. 60 s."""
    if self.prop("ds-opening") or getattr(self, "_hdr_busy", False):
        return
    if not is_hdr and self.player and winhdr.AVAILABLE and self.s.get("win_hdr_auto") and not self.video.idle and _hdr_users(self):
        self._sdr_since = None
        return
    pt = getattr(self, "_partner", None)
    if not is_hdr and self.video.idle and pt is not None and pt.link is not None and pt.other.get("beeld"):
        self._sdr_since = None                       # hier gestopt, maar daar speelt nog iets: niet onnodig omschakelen
        return
    since = self._sdr_since
    if since is not None and not is_hdr:
        playing = not self.video.idle and (self.current is not None or self.vod is not None)
        # Een film meldt soms pas na 5 s dat hij HDR is (test 25-12): net gestart dus iets langer wachten met uitzetten.
        fresh = playing and self.vod is not None and time.time() - self.vod.get("started", 0) < 20
        if time.time() - since > (9 if fresh else 3 if playing else 5):
            self._sdr_since = min(since, time.time() - (16 if playing else 61))
    # Noodrem: tijdens dezelfde film/zender na HDR nooit meer terug naar gewoon, dus nooit heen en weer.
    seq, want, dev = self.player._seq, bool(is_hdr), self._hdr_dev
    last = getattr(self, "_hdr_last", None)
    if last and last[0] == seq and last[1] and not want and last[2] == dev and not self.video.idle:
        if not last[3]:
            last[3] = True
            ds_log(f"HDR: beeldtype versprong naar gewoon, HDR blijft aan")
        return
    self._hdr_changed, before = False, getattr(self, "_hdr_done", None)
    _orig_hdr_auto(self, is_hdr)
    if getattr(self, "_hdr_done", None) != before and not self._hdr_changed:
        ds_log(f"HDR: {'HDR' if is_hdr else 'gewoon'} beeld op {self._hdr_dev}, Windows stond al goed ({winhdr.LAST})")
    if self._hdr_changed:
        self._hdr_last = [seq, want, self._hdr_dev, False]
        _hdr_note(self)


def _on_hdr(self, kind):
    """De speler weet tijdens het openen al of het HDR wordt: Windows nu omzetten, dan hoeft de film niet opnieuw open."""
    if getattr(self, "_hdr_busy", False):            # er wordt al omgeschakeld
        return QTimer.singleShot(100, lambda: _on_hdr(self, kind))
    self._hdr_changed = False
    if kind == "sdr?":
        kind = "sdr"
        if _named_hdr(self):
            kind = "pq"
            ds_log("HDR: het bestand zegt niets, maar de titel noemt HDR: HDR gaat aan")
    try:
        keep = kind == "sdr" and winhdr.AVAILABLE and self.s.get("win_hdr_auto") and _hdr_users(self)
        if not keep and (self.s.get("hdr_mode") or "auto") != "uit" and (kind != "sdr" or self.player.hdr_on):
            self._hdr_early = True
            if kind == "sdr":
                self._sdr_since = time.time() - 16
            _orig_hdr_auto(self, kind != "sdr")
            if self._hdr_changed:
                _hdr_note(self)
                self._hdr_last = [self.player._seq, kind != "sdr", self._hdr_dev, False]
    finally:
        self._hdr_early = False
        self.player._send(["hdr-done", self.player.hdr_on, self._hdr_changed])


_orig_update_hdr = M.update_hdr


def _update_hdr(self):
    _orig_update_hdr(self)
    if self.player and self._hdr_initial and self.video.idle:       # gestopt: HDR van Windows terug zoals het was
        self._win_hdr_auto(False)


M._win_hdr_auto, M.update_hdr = _win_hdr_auto, _update_hdr


def _tell_hdr(self):
    """Vlak voor het openen: hoe staat Windows-HDR nu echt? Stond het al aan (door Windows of de gebruiker), dan gaat het bij gewoon
    beeld meteen goed, en niet pas 13 s na het begin van de film (25-12-2026 15:24)."""
    p = self.player
    if not p or not winhdr.AVAILABLE or not self.s.get("win_hdr_auto") or (self.s.get("hdr_mode") or "auto") == "uit":
        return
    dev = self._hdr_screen(time.time())
    if dev == self.s.get("hdr_zelf"):                # zie _hdr_users
        self._hdr_initial.setdefault(dev, False)
    st = winhdr.state(dev)
    if st is not None and bool(st[1]) != getattr(self, "_hdr_told", None):
        self._hdr_told = bool(st[1])
        ds_log(f"HDR van Windows op {self._hdr_dev} staat {'aan' if st[1] else 'uit'}")
    if st is not None:
        if st[1] and dev != self.s.get("hdr_zelf"):  # intussen in Windows zelf aangezet: dan voortaan aan laten
            self._hdr_initial[dev] = True
        p.hdr_on = bool(st[1])
        p._send(["hdr-state", p.hdr_on])


_orig_hdr_restore = M.win_hdr_restore


def _win_hdr_restore(self, only=None):
    """Bij het afsluiten: eerst de speler helemaal weg, dan pas HDR terugzetten. Anders opent de film nog een keer en duurt het 8 s."""
    p = self.player
    if getattr(self, "_closing_ds", False) and p and any((winhdr.state(d) or (0, v))[1] != v for d, v in self._hdr_initial.items()):
        self.vod, self.want_play, p._ending = None, False, True
        th, t = threading.Thread(target=p.terminate, daemon=True), time.time()
        th.start()
        while th.is_alive() and time.time() - t < 28:
            QApplication.processEvents()
            time.sleep(0.01)
    _orig_hdr_restore(self, only)
    if self.s.get("hdr_zelf") and self.s["hdr_zelf"] not in self._hdr_initial:
        self.s["hdr_zelf"] = ""
        self.save_now()


M.win_hdr_restore = _win_hdr_restore


winhdr.set_hdr = _switch_hdr
M._present_plan = lambda self: (1, None)
M.open_pip, M.close_pip = _open_pip, _close_pip
_orig_close_event = M.closeEvent


def _close_event(self, e):
    pt = getattr(self, "_partner", None)
    if scherm2.SECOND and pt is not None:
        pt.goodbye()
    elif pt is not None and not pt.may_close():
        return e.ignore()
    self._closing_ds = True
    _orig_close_event(self, e)
    self._closing_ds = e.isAccepted()
    if e.isAccepted() and pt is not None and pt.running():       # de tweede ZoomTV mee dicht, en zijn favorieten nog opslaan
        pt.close(wait=8)
        try:
            config.save_settings(self.s)
        except OSError:
            pass
    w = getattr(self, "_tweede", None)
    if e.isAccepted() and w is not None and w.isVisible():
        w.finish()


M.closeEvent = _close_event


def _cache_path(self, kind):
    """Zenderlijsten en gids zijn per account en voor beide schermen dezelfde bestanden."""
    return os.path.join(config.MAIN_DIR, "cache", os.path.basename(_orig_cache_path(self, kind)))


_orig_cache_path = M._cache_path
M._cache_path = _cache_path
_orig_play, _orig_play_vod = M.play, M.play_vod


def _may(self):
    pt = getattr(self, "_partner", None)
    if pt is not None and not pt.may_play():
        return False
    if getattr(self, "_tell_quiet", False):
        self._tell_quiet = False
        QTimer.singleShot(2500, lambda: self._opt("mute") in (True, "yes") and self.osd("Geluid uit. Druk op M om het in te schakelen", 8000))
    return True


def _play(self, *a, **k):
    if not _may(self):
        return None
    _free_account(self)
    _tell_hdr(self)
    return _orig_play(self, *a, **k)


def _play_vod(self, url, *a, **k):
    if "://" in str(url):
        if not _may(self):
            return None
        _free_account(self)
    _tell_hdr(self)
    return _orig_play_vod(self, url, *a, **k)


M.play, M.play_vod = _play, _play_vod
_orig_switch = M.switch_account


def _switch_account(self, i):
    pt = getattr(self, "_partner", None)
    if scherm2.SECOND and pt is not None:            # favorieten van het oude account eerst nog doorgeven
        pt.give_state()
    _orig_switch(self, i)


M.switch_account = _switch_account
# De zelftest van ZoomTV test mpv; hier zinloos, en het venster liep erop vast (hang.log 24-12 15:54).


_orig_diagnosis = M.copy_diagnosis


def _copy_diagnosis(self):
    """Diagnose met het spelerlogboek erbij: van de geïnstalleerde versie kan Claude dat anders niet zien."""
    try:
        with open(DS_LOG, encoding="utf-8", errors="replace") as f:
            tail = "".join([ln for ln in f if "place [" not in ln][-160:])
    except OSError:
        tail = "(geen)"
    scrub = Z._scrub
    Z._scrub = lambda t: scrub(t + "\n---- directshow.log (speler) ----\n" + tail)
    try:
        _orig_diagnosis(self)
    finally:
        Z._scrub = scrub


M.copy_diagnosis = _copy_diagnosis


def _real_fullscreen(self):
    """Beslaat het venster volgens Windows echt het hele scherm (dus ook de taakbalk)?"""
    if not self.isFullScreen():
        return False
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes as wt
        u, r = ctypes.WinDLL("user32"), wt.RECT()

        class MI(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("mon", wt.RECT), ("work", wt.RECT), ("fl", wt.DWORD)]
        mi = MI(ctypes.sizeof(MI))
        if u.GetWindowLongW(wt.HWND(int(self.winId())), -16) & 0xC00000 == 0xC00000:      # WS_CAPTION: titelbalk is er nog
            return False
        u.MonitorFromWindow.argtypes, u.MonitorFromWindow.restype = [wt.HWND, wt.DWORD], wt.HANDLE
        u.GetMonitorInfoW.argtypes, u.GetWindowRect.argtypes = [wt.HANDLE, ctypes.c_void_p], [wt.HWND, ctypes.c_void_p]
        h = wt.HWND(int(self.winId()))
        u.GetWindowRect(h, ctypes.byref(r))
        u.GetMonitorInfoW(u.MonitorFromWindow(h, 2), ctypes.byref(mi))
        m = mi.mon
        return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom - 2
    except Exception:
        return True


def _show_initial(self):
    """Volledig scherm meteen bij het openen, en in de eerste seconden nakijken of het zo gebleven is (24-12: het venster
    kwam gemaximaliseerd op, pas na F11 echt volledig scherm)."""
    if not self.s.get("ds_fs_default"):          # wens van de gebruiker (24-12): volledig scherm starten; eenmalig aangezet,
        self.s["ds_fs_default"] = True           # daarna geldt gewoon wat er in Instellingen > Bediening staat
        self.s["start_mode"] = "fullscreen"
        self.save_now()
    mode = self.start_mode()
    if mode != "fullscreen":
        ds_log(f"venster bij het starten: {mode} (instelling: {self.s.get('start_mode', 'window')})")
        return _orig_show_initial(self)
    self._geo_before_fs, self._was_max_w = self.saveGeometry(), self.isMaximized()
    self._fs_guard = True
    self.showFullScreen()
    self.go("home")

    def look(n):
        if not self._fs_guard or self.player_mode or not self.isVisible() or self.isMinimized():
            return
        ok = _real_fullscreen(self)
        if not ok or n == 0:
            ds_log(f"venster bij het starten: volledig scherm {'goed' if ok else f'nog niet (Qt: {self.isFullScreen()}), opnieuw'}")
        if not ok:
            self.setWindowState(Qt.WindowNoState)
            self.showFullScreen()
    for n, ms in enumerate((600, 1500, 3000, 6000)):
        QTimer.singleShot(ms, lambda n=n: look(n))


def _toggle_window_fs(self):
    self._fs_guard = False                       # de gebruiker kiest zelf: niet meer mee bemoeien
    _orig_toggle_fs(self)


_orig_show_initial, _orig_toggle_fs = M.show_initial, M.toggle_window_fs
M.show_initial, M.toggle_window_fs = _show_initial, _toggle_window_fs


def _also_log_errors():
    """Fouten ook in directshow.log (naast crash.log/fouten.log van ZoomTV in %APPDATA%)."""
    import threading
    import traceback
    old, old_t = sys.excepthook, threading.excepthook

    def hook(t, e, tb):
        ds_log("FOUT:\n" + "".join(traceback.format_exception(t, e, tb)))
        old(t, e, tb)

    def thook(a):
        ds_log(f"FOUT in thread {a.thread.name if a.thread else '?'}:\n"
               + "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))
        old_t(a)
    sys.excepthook, threading.excepthook = hook, thook


class KeyboardBack(QObject):
    """De laagjes over het beeld (muislaag, balk, teletekst) nemen zelf nooit de toetsen aan (WS_EX_NOACTIVATE). Klikte je erop
    terwijl een ander programma actief was, dan bleef dat de toetsen krijgen (24-12: 'x' kwam in de chat). Daarom maakt een klik
    op zo'n laagje het hoofdvenster actief."""

    def eventFilter(self, obj, e):
        if e.type() == QEvent.MouseButtonPress and obj.isWidgetType():
            w = obj.window()
            if w.windowFlags() & Qt.WindowDoesNotAcceptFocus and QApplication.activeWindow() is None:
                top = w.parentWidget()
                while top is not None and top.windowFlags() & Qt.WindowDoesNotAcceptFocus:
                    top = top.parentWidget()
                if top is not None:
                    top.window().activateWindow()
                    # terug uit een ander programma: de eerste klik op het beeld is alleen 'hier ben ik weer', geen pauze
                    return isinstance(w, Z.ClickCatcher) and e.button() == Qt.LeftButton
        return False


def _dark_palette(app):
    """Donkere basiskleuren voor alles wat zelf geen stijl heeft: met een licht Windows-thema werd zoiets wit."""
    from PySide6.QtGui import QColor, QPalette
    T, P = Z.T, QPalette
    p = P()
    for role, col in ((P.Window, T.BG), (P.Base, T.PANEL), (P.AlternateBase, T.PANEL2), (P.Button, T.PANEL2), (P.ToolTipBase, T.PANEL2),
                      (P.WindowText, T.TEXT), (P.Text, T.TEXT), (P.ButtonText, T.TEXT), (P.ToolTipText, T.TEXT),
                      (P.BrightText, "#ffffff"), (P.PlaceholderText, T.MUTED), (P.Highlight, T.ACCENT2), (P.HighlightedText, "#ffffff"),
                      (P.Light, T.HOVER), (P.Midlight, T.PANEL2), (P.Mid, T.LINE), (P.Dark, T.BG), (P.Shadow, "#000000"),
                      (P.Link, T.ACCENT)):
        p.setColor(role, QColor(col))
    for role in (P.WindowText, P.Text, P.ButtonText):
        p.setColor(P.Disabled, role, QColor(T.MUTED))
    app.setPalette(p)


def main():
    try:
        if os.path.exists(DS_LOG) and os.path.getsize(DS_LOG) > 2_000_000:
            os.replace(DS_LOG, DS_LOG + ".vorige")
    except Exception:
        pass
    Z.install_error_handlers()
    _also_log_errors()
    app = QApplication(sys.argv)
    app.setApplicationName(config.APP_NAME)
    try:
        from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
        QLocale.setDefault(QLocale(QLocale.Dutch, QLocale.Netherlands))
        app._qt_nl = QTranslator(app)
        for d in (os.path.join(Z.RES_DIR, "translations"), QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            if app._qt_nl.load("qtbase_nl", d):
                app.installTranslator(app._qt_nl)
                break
    except Exception:
        pass
    from PySide6.QtGui import QIcon
    for p in (os.path.join(Z.RES_DIR, "zoomtv.ico"), os.path.join(Z.APP_DIR, "zoomtv.ico")):
        if os.path.exists(p):
            app.setWindowIcon(QIcon(p))
            break
    app.setStyle("Fusion")
    _dark_palette(app)
    app.setStyleSheet(Z.T.STYLESHEET)
    app._titlebar = Z.TitleBarColor(app)

    app._keyboard_back = KeyboardBack()
    app.installEventFilter(app._keyboard_back)
    w = Z.MainWindow(_NoMpv())
    app.main_window = w
    w.restore_geometry()
    if scherm2.SECOND:
        sc = next((s for s in app.screens() if s.name() == os.environ.get(scherm2.ENV_SCREEN)), None)
        if sc is not None:
            a = sc.availableGeometry()
            w.setGeometry(a.adjusted(a.width() // 8, a.height() // 8, -a.width() // 8, -a.height() // 8))
    w.show_initial()
    QTimer.singleShot(0, w.init_player)
    app._hangwatch = Z.HangWatch(app)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
