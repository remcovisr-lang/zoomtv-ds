"""ZoomTV DS op een tweede scherm: een complete tweede ZoomTV (eigen proces), met dezelfde mogelijkheden als de eerste.

De eerste ("groot") start de tweede en houdt contact via een lokale verbinding: geluid staat bij één van beide aan (of bij allebei: sound_both), één
account met 1 verbinding speelt maar op één plek, en favorieten/kijkgeschiedenis van de tweede komen terug bij de eerste.
De tweede heeft eigen instellingen in de map 'Scherm 2'; die worden bij elke start vers van de eerste gemaakt (OWN blijft)."""
import copy
import hashlib
import json
import os
import subprocess
import sys
import time

import config
import vangnet
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

ENV, ENV_SCREEN = "ZOOMTVDS_SCHERM2", "ZOOMTVDS_SCHERMNAAM"          # naam van de verbinding, scherm om op te openen
SECOND = bool(os.environ.get(ENV))
# wat de tweede zelf onthoudt; de rest volgt steeds de eerste (thema, accounts, lijsten, ondertitelstijl, ...)
OWN = ("volume", "win_geometry", "zoom_default", "superzoom_strength", "superzoom_crop", "ds_renderer", "osd_layout", "recordings", "ttx_mix",
       "audio_device", "audio_recent", "hdr_mode", "win_hdr_auto", "hdr_zelf")     # elk scherm zijn eigen HDR-keuze: ze kunnen niet hetzelfde


def ident(a):
    """Herkenning van een account zonder de inloggegevens zelf door te geven"""
    key = [a.get("source")] + [str(a.get(k) or "") for k in (("xt_server", "xt_user") if a.get("source") == "xtream" else ("playlist",))]
    return hashlib.sha1("|".join(map(str, key)).encode("utf-8")).hexdigest()[:16]


def make_settings(first, old):
    """Instellingen voor de tweede ZoomTV. first = die van de eerste, old = wat de tweede de vorige keer had (of {})."""
    s = copy.deepcopy(first)
    accs, cur = s.get("accounts") or [config.account_from(s)], int(s.get("account") or 0)
    s["accounts"], cur = accs, min(cur, len(accs) - 1)
    accs[cur].update({k: s.get(k, config.DEFAULTS[k]) for k in config.ACCOUNT_KEYS})
    accs[cur]["state"] = {k: copy.deepcopy(s.get(k, config.DEFAULTS[k])) for k in config.ACCOUNT_STATE}
    was = ident(old) if old.get("source") else None                      # liefst het account van de vorige keer, maar niet
    order = sorted((i for i in range(len(accs)) if i != cur), key=lambda i: ident(accs[i]) != was)     # dat van de eerste
    i = order[0] if order else cur
    s.update({k: accs[i].get(k, config.DEFAULTS[k]) for k in config.ACCOUNT_KEYS})
    st = accs[i].pop("state", {})
    s.update({k: copy.deepcopy(st.get(k, config.DEFAULTS[k])) for k in config.ACCOUNT_STATE})
    s.update({k: old[k] for k in OWN if k in old})
    s.update(account=i, recordings=old.get("recordings", []), reminders=[], remote_on=False, resume_last=False, start_tv_first=False,
             start_mode="fullscreen", ds_fs_default=True, tweede={})
    return s


def merge_state(first, who, st):
    """Favorieten en geschiedenis van de tweede terugzetten bij de eerste (first wordt aangepast)."""
    accs, cur = first.get("accounts") or [], int(first.get("account") or 0)
    st = {k: v for k, v in st.items() if k in config.ACCOUNT_STATE}
    if ident(first) == who:                          # zelfde account op beide schermen: samenvoegen
        for k in ("vod_pos", "vod_watched", "zoom_per_channel"):
            if isinstance(st.get(k), dict) and isinstance(first.get(k), dict):
                first[k].update(st[k])
        fav = first.setdefault("favorites", [])
        fav += [u for u in st.get("favorites") or [] if u not in fav]
        return True
    for i, a in enumerate(accs):
        if i != cur and ident(a) == who:
            a["state"] = {**(a.get("state") or {}), **st}
            return True
    return False


class Link(QObject):
    """Verbinding tussen de twee: regels JSON."""
    got = Signal(dict)
    gone = Signal()

    def __init__(self, sock, parent=None):
        super().__init__(parent)
        self.sock, self.buf = sock, b""
        sock.readyRead.connect(self._read)
        sock.disconnected.connect(self.gone.emit)

    def _read(self):
        self.buf += bytes(self.sock.readAll())
        *lines, self.buf = self.buf.split(b"\n")
        for ln in lines:
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if isinstance(d, dict):
                self.got.emit(d)

    def send(self, **d):
        if self.sock.state() == QLocalSocket.ConnectedState:
            self.sock.write(json.dumps(d).encode("utf-8") + b"\n")
            self.sock.flush()


class Partner(QObject):
    """Zit in beide ZoomTV's: houdt contact met de andere."""

    def __init__(self, main, log):
        super().__init__(main)
        self.main, self.log = main, log
        self.link = self.server = self.proc = None
        self.other, self.sent, self.quieted, self.muted, self.saved, self.t_state = {}, None, False, True, "", 0.0
        self.hdr_free, self.hdr_hold = False, 0
        self.t = QTimer(self, interval=400)
        self.t.timeout.connect(self.tick)
        if SECOND:
            sock = QLocalSocket(self)
            sock.connectToServer(os.environ[ENV])
            if sock.waitForConnected(3000):
                self._use(sock)
            else:
                log("scherm 2: geen contact met de eerste ZoomTV")

    # ---------------------------------------------------------------- de eerste: starten en sluiten
    def running(self):
        return self.proc is not None and self.proc.poll() is None or not SECOND and self.link is not None

    def may_close(self):
        """Loopt er een opname op het tweede scherm, dan eerst vragen."""
        if SECOND or not self.running() or not self.other.get("opname"):
            return True
        from PySide6.QtWidgets import QMessageBox
        return QMessageBox.question(self.main, "Opname op het tweede scherm", "Op het tweede scherm loopt nog een opname. Die stopt dan.\n\n"
                                    "Toch sluiten?") == QMessageBox.Yes

    def open(self, screen):
        if self.running():
            return self.link and self.link.send(voor=1)
        if self.server is None:
            self.server = QLocalServer(self)
            self.server.setSocketOptions(QLocalServer.UserAccessOption)
            self.name = f"zoomtvds-{os.getpid()}"
            QLocalServer.removeServer(self.name)
            if not self.server.listen(self.name):
                return self.main.osd("Het tweede scherm kon niet worden geopend", 4000)
            self.server.newConnection.connect(lambda: self._use(self.server.nextPendingConnection()))
        folder = os.path.join(config.SETTINGS_DIR, "Scherm 2")
        path, old = os.path.join(folder, "settings.json"), {}
        try:
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            vangnet.quiet()
        os.makedirs(folder, exist_ok=True)
        s = make_settings(self.main.s, config._map_secrets(old, config.unprotect_secret))
        vangnet.save_json(path, config._map_secrets(s, config.protect_secret))
        env = {k: v for k, v in os.environ.items() if k not in ("QT_SCALE_FACTOR", "ZOOMTV_OWN_SCALE")} \
            if os.environ.get("ZOOMTV_OWN_SCALE") else dict(os.environ)
        env.update({ENV: self.name, ENV_SCREEN: screen.name(), "PYINSTALLER_RESET_ENVIRONMENT": "1"})
        args = [sys.executable] if getattr(sys, "frozen", False) else \
            [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "zoomtv_ds.py")]
        try:
            self.proc = subprocess.Popen(args, close_fds=True, env=env)
        except OSError as e:
            self.main._log_err("tweede scherm openen", e)
            return self.main.osd("Het tweede scherm kon niet worden geopend", 5000)
        self.log(f"scherm 2: gestart op {screen.name()} (pid {self.proc.pid})")
        self.main.osd(f"ZoomTV opent op {screen.name()}…", 3000)
        self.t.start()

    def close(self, wait=0.0):
        if not self.running():
            return
        if self.link:
            self.link.send(dicht=1)
        end = time.time() + wait
        while self.running() and time.time() < end:
            QApplication.processEvents()
            time.sleep(0.02)
        QApplication.processEvents()                 # laatste bericht (favorieten, geschiedenis) nog lezen

    # ---------------------------------------------------------------- contact
    def _use(self, sock):
        if sock is None:
            return
        self.link = link = Link(sock, self)
        self.sent, self.other = None, {}
        link.got.connect(self._got)
        link.gone.connect(lambda: self._gone(link))
        self.t.start()

    def _gone(self, link):
        if link is not self.link:
            return
        self.link, self.other = None, {}
        if self.main.player:
            self.main.player.duo = False
        self.log("scherm 2: verbinding weg" if SECOND else "scherm 2: gesloten")
        if not SECOND and self.proc is not None:
            QTimer.singleShot(3000, lambda p=self.proc: self._ended(p))
        if not SECOND and self.quieted:              # geluid terug naar de eerste
            self.quieted = False
            self._mute(False)

    def _ended(self, p):
        """Is de tweede netjes gestopt of gecrasht? Zelf kan hij dat niet meer opschrijven (25-12-2026 16:07: twee keer spoorloos weg)."""
        code = p.poll()
        if code is None:
            self.log("scherm 2: contact weg, maar het programma loopt nog")
        elif code:
            self.log(f"scherm 2: ONVERWACHT gestopt (code {code & 0xFFFFFFFF:#x})")

    def _mute(self, on):
        try:
            self.main.player["mute"] = self.muted = on
            self.main.status_osd.refresh()
        except Exception:
            vangnet.quiet()

    def _both(self, on):
        """Geluid op beide schermen aan of uit; hier geldt alleen nog de eigen volumeregeling en M."""
        self.main.s["sound_both"] = on
        self.main.save_now()
        if on and self.main._opt("mute") in (True, "yes"):
            self.quieted = False
            self._mute(False)

    def set_both(self, on):
        """Gekozen in het menu van dit scherm. Uit: het geluid blijft op dit scherm."""
        self._both(on)
        if self.link:
            self.link.send(beide=int(on))
            if not on:
                self.muted = self.main._opt("mute") in (True, "yes")
                if not self.muted:
                    self.link.send(stil=1)
        self.main.osd("Geluid op beide schermen. Regel het volume per scherm" if on else "Geluid op één scherm tegelijk", 4000)

    def _got(self, d):
        m = self.main
        if "stand" in d:
            self.other = d["stand"]
        if "beide" in d:
            self._both(bool(d["beide"]))
        if d.get("stil") and not self.muted:
            self.quieted = True
            self._mute(True)
            m.osd("Geluid op het andere scherm. Druk op M voor geluid hier", 3000)
        if d.get("hdr"):
            self._hdr_msg(d["hdr"])
        if d.get("weg") and SECOND and self.playing():
            m.stop_playback()
            m.osd("Gestopt: je account ondersteunt één zender tegelijk", 6000)
        if d.get("dicht") and SECOND:
            m._quit_for_real = True
            QTimer.singleShot(0, m.close)
        if d.get("voor"):
            m.raise_()
            m.activateWindow()
        if d.get("speel") and SECOND:
            self.play_name(str(d["speel"]))
        if "staat" in d and not SECOND and merge_state(m.s, d.get("wie"), d["staat"]):
            m.save_soon() if hasattr(m, "save_soon") else m.save_now()

    def play_name(self, name):
        """(tweede) dezelfde zender opzoeken bij het account dat hier open staat"""
        m, want = self.main, name.lower().split()
        n = next((i for i, c in enumerate(m.channels) if c.name.lower().split() == want), None)
        if n is None:
            n = next((i for i, c in enumerate(m.channels) if all(w in c.name.lower().split() for w in want)), None)
        if n is None:
            return m.osd(f"{name} is niet beschikbaar in dit account", 4000)
        m.play(n)
        m.enter_player()

    def playing(self):
        """Gebruikt deze ZoomTV nu een verbinding met de provider?"""
        m = self.main
        return not m.video.idle and (m.vod is None and m.current is not None or m.vod is not None and "://" in str(m.vod.get("url")))

    def tick(self):
        m = self.main
        if not self.link or not m.player:
            return
        m.player.duo = bool(self.other.get("beeld"))
        muted = m._opt("mute") in (True, "yes")
        if self.muted and not muted and not m.s.get("sound_both"):                 # hier ging het geluid aan: daar uit
            self.quieted = False
            self.link.send(stil=1)
        self.muted = muted
        now = {"wie": ident(m.s), "speelt": bool(self.playing()), "beeld": not m.video.idle,
               "opname": any(r["status"] == "bezig" for r in m.recs)}
        if now != self.sent:
            self.sent = now
            self.link.send(stand=now)
        if SECOND and time.time() - self.t_state > 20:
            self.give_state()

    # ---------------------------------------------------------------- HDR van Windows omzetten: samen even loslaten
    def hdr_ask(self):
        """Hier gaat HDR om. Windows stelt dan alle schermen opnieuw in; daar moet madVR het scherm dus ook loslaten."""
        self.hdr_free = False
        self.link.send(hdr="los")

    def hdr_ready(self):
        self.link.send(hdr="klaar")

    def _hdr_msg(self, what):
        p = self.main.player
        if what == "vrij":
            self.hdr_free = True
        elif what == "los":
            self.hdr_hold, t = time.time(), time.time()
            if p is None or self.main.video.idle:
                return self.link.send(hdr="vrij")
            p._send(["suspend"])
            self.log("HDR: het andere scherm schakelt om, beeld hier even losgelaten")

            def look():
                if self.link is None:
                    return self._hdr_back()
                if p.cached("ds-suspended")[1] or not p.alive() or time.time() - t > 5:
                    return self.link.send(hdr="vrij")
                QTimer.singleShot(30, look)
            look()
            QTimer.singleShot(20000, lambda h=self.hdr_hold: self.hdr_hold == h and self._hdr_back())     # nooit blijven wachten
        elif what == "klaar" and self.hdr_hold:
            QTimer.singleShot(900, self._hdr_back)

    def _hdr_back(self):
        if getattr(self.main, "_hdr_busy", False):
            return QTimer.singleShot(300, self._hdr_back)
        if self.hdr_hold and self.main.player is not None:
            self.main.player._send(["resume"])
        self.hdr_hold = 0

    def give_state(self):
        """(tweede) favorieten en kijkgeschiedenis naar de eerste, als er iets veranderd is"""
        self.t_state = time.time()
        st = self.main._take_state()
        text = json.dumps(st, sort_keys=True, default=str)
        if self.link and text != self.saved:
            self.saved = text
            self.link.send(wie=ident(self.main.s), staat=st)

    def goodbye(self):
        """(tweede) vlak voor het sluiten"""
        if self.link:
            self.give_state()
            self.link.sock.waitForBytesWritten(1000)

    def may_play(self):
        """Voor het afspelen: één account met 1 verbinding mag maar op één scherm."""
        same = self.link and self.other.get("speelt") and self.other.get("wie") == ident(self.main.s) and self.main.max_connections() <= 1
        if not same:
            return True
        if SECOND:
            self.main.osd("Je account wordt al gebruikt op het andere scherm.\nKies een ander account.", 6000)
            return False
        self.link.send(weg=1)                        # het grote scherm gaat voor
        time.sleep(0.3)
        return True
