"""ZoomTV - 'Controleer mijn systeem': per onderdeel groen / oranje / rood, met uitleg wat je kunt doen."""
import os
import sys
import threading
import time

from PySide6.QtCore import Qt, QTimer, QObject, Signal
from PySide6.QtGui import QGuiApplication, QColor
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QApplication, QHeaderView)

import display_modes as dmodes
import ui_theme as T

OK, WARN, BAD, INFO = "ok", "warn", "bad", "info"
ICON = {OK: "✓", WARN: "!", BAD: "✗", INFO: "i"}
COLOR = {OK: "#4cd07d", WARN: "#f5a43a", BAD: "#ff4d5a", INFO: "#9aa3c9"}


class _Sig(QObject):
    done = Signal(str, str, str)


class SelfTestDialog(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Controleer mijn systeem — ZoomTV")
        T.fit_to_screen(self, 980, 760)
        v = QVBoxLayout(self)
        intro = QLabel("Start bij voorkeur eerst een zender (liefst een SD- of HD-zender), dan kan alles getest worden.")
        intro.setObjectName("Muted")
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["", "Onderdeel", "Resultaat en advies"])
        self.tree.setRootIsDecorated(False)
        self.tree.setWordWrap(False)          # we breken zelf af (zie _add)
        self.tree.setTextElideMode(Qt.ElideNone)
        self.tree.setUniformRowHeights(False)
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        v.addWidget(self.tree, 1)
        row = QHBoxLayout()
        self.summary = QLabel("")
        row.addWidget(self.summary, 1)
        again = QPushButton("Opnieuw testen")
        again.clicked.connect(self.run)
        copy = QPushButton("Resultaat kopiëren")
        copy.clicked.connect(self.copy)
        close = QPushButton("Sluiten")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        for b in (again, copy, close):
            row.addWidget(b)
        v.addLayout(row)
        self.sig = _Sig()
        self.sig.done.connect(self._add)
        QTimer.singleShot(50, self.run)

    # ------------------------------------------------------------------ hulpjes
    def _add(self, status, name, text):
        for i in range(self.tree.topLevelItemCount()):          # 'bezig…'-regel vervangen door de uitkomst
            old = self.tree.topLevelItem(i)
            if old.text(1) == name and old.text(2).endswith("testen…"):
                self.tree.takeTopLevelItem(i)
                break
        it = QTreeWidgetItem(["", name, text])
        it.setText(0, ICON[status])
        it.setForeground(0, QColor(COLOR[status]))
        f = it.font(0)
        f.setBold(True)
        it.setFont(0, f)
        it.setData(0, Qt.UserRole, status)
        it.setToolTip(2, text)
        # lange adviezen over meerdere regels laten lopen
        width = max(300, self.tree.viewport().width() - 260)
        fm = self.tree.fontMetrics()
        words, lines, cur = text.split(" "), [], ""
        for wd in words:
            if fm.horizontalAdvance(cur + " " + wd) > width and cur:
                lines.append(cur)
                cur = wd
            else:
                cur = (cur + " " + wd).strip()
        lines.append(cur)
        it.setText(2, "\n".join(lines))
        self.tree.addTopLevelItem(it)
        self._update_summary()

    def _update_summary(self):
        cnt = {k: 0 for k in COLOR}
        for i in range(self.tree.topLevelItemCount()):
            cnt[self.tree.topLevelItem(i).data(0, Qt.UserRole)] += 1
        self.summary.setText(f"<span style='color:{COLOR[OK]}'>✓ {cnt[OK]} goed</span>   "
                             f"<span style='color:{COLOR[WARN]}'>! {cnt[WARN]} aandacht</span>   "
                             f"<span style='color:{COLOR[BAD]}'>✗ {cnt[BAD]} probleem</span>")

    def copy(self):
        lines = [f"ZoomTV zelftest {time.strftime('%Y-%m-%d %H:%M')}"]
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            lines.append(f"[{it.text(0)}] {it.text(1)}: {it.toolTip(2) or it.text(2)}")
        QApplication.clipboard().setText("\n".join(lines))
        self.summary.setText(self.summary.text() + "   — gekopieerd")

    # ------------------------------------------------------------------ de tests
    def run(self):
        self.tree.clear()
        m = self.main
        add = self._add
        prop = m.prop
        playing = m.player is not None and not prop("idle-active") and (m.current is not None or m.vod is not None)

        # 1. versies
        add(INFO, "Versies", f"ZoomTV {getattr(m, 'APP_VERSION', '?')} · "
                             f"{prop('mpv-version') or 'mpv ?'} · FFmpeg {prop('ffmpeg-version') or '?'} · "
                             f"Python {sys.version.split()[0]}")
        if m.player is None:
            add(BAD, "Speler", "mpv is niet gestart. Zie ☰ → Hulp → Foutenlogboek openen.")
            return

        # 2. weergave
        vo = prop("current-vo")
        api = m._opt("gpu-api")
        if isinstance(api, dict):
            api = api.get("name")
        elif isinstance(api, list):
            api = ", ".join(str(a.get("name", a)) if isinstance(a, dict) else str(a) for a in api)
        if vo == "gpu-next":
            add(OK, "Beeldweergave", f"gpu-next ({api or 'auto'}) — de hoogwaardige weergave van mpv (madVR-klasse)")
        elif vo:
            add(WARN, "Beeldweergave", f"{vo} — niet gpu-next. Werk libmpv-2.dll bij (zie LEESMIJ).")
        else:
            add(INFO, "Beeldweergave", "Nog niet actief (er speelt niets).")

        def guarded(fn):
            try:
                fn()
            except Exception as e:
                add(WARN, "Zelftest", f"Een onderdeel kon niet getest worden: {e}")

        if not playing:
            add(WARN, "Afspelen", "Er speelt nu niets: start een zender en klik op 'Opnieuw testen' voor de beeld- "
                                  "en geluidstests.")
        else:
            guarded(lambda: self._play_tests(m, add, prop))
        guarded(lambda: self._system_tests(m, add))

    def _play_tests(self, m, add, prop):
        if True:
            vp = prop("video-params") or {}
            codec = prop("video-codec") or prop("video-format") or "?"
            # 3. decoder
            hw = prop("hwdec-current")
            if hw and hw != "no":
                add(OK, "Decoder", f"Videokaart ({hw}) decodeert {codec} {vp.get('w', '?')}×{vp.get('h', '?')}")
            elif (m.s.get("hwdec_mode") or "auto-safe") == "no":
                add(WARN, "Decoder", "Processor (software) — zo ingesteld. Instellingen → Decoder → 'Automatisch' "
                                     "ontlast je processor.")
            else:
                add(BAD, "Decoder", f"Processor (software) voor {codec}, terwijl de videokaart zou moeten werken. "
                                    "Probeer bij Instellingen → Decoder 'D3D11VA' of werk je NVIDIA-driver bij.")
            # 4. haperingen
            drops = (prop("frame-drop-count") or 0) + (prop("decoder-frame-drop-count") or 0)
            if drops <= 2:
                add(OK, "Vloeiend beeld", f"{drops} overgeslagen beelden")
            else:
                add(WARN, "Vloeiend beeld", f"{drops} overgeslagen beelden. Probeer kwaliteitsprofiel 'Gebalanceerd' "
                                            "of zet AI-opschaling uit.")
            # 5. verversingssnelheid
            fps = prop("container-fps") or prop("estimated-vf-fps")
            disp = prop("display-fps")
            import math
            if fps and disp and math.isfinite(fps) and math.isfinite(disp):
                if dmodes.fits(disp, fps):
                    add(OK, "Monitor en zender", f"{disp:.0f} Hz is een veelvoud van {fps:g} fps: geen haperingen")
                else:
                    dev = m.screen_device()
                    best = dmodes.best_for(fps, dmodes.rates(dev)) if dev else None
                    interp = bool(m.s.get("interpolation"))
                    if best:
                        add(WARN, "Monitor en zender", f"{disp:.0f} Hz past niet precies op {fps:g} fps. Kies {best} Hz "
                                                       "bij Instellingen → Beeld → Verversingssnelheid (of 'Automatisch').")
                    elif interp:
                        add(OK, "Monitor en zender", f"{disp:.0f} Hz past niet precies op {fps:g} fps, maar "
                                                     "bewegingsinterpolatie staat aan en vangt dat op.")
                    else:
                        add(WARN, "Monitor en zender", f"{disp:.0f} Hz past niet precies op {fps:g} fps en je monitor "
                                                       "heeft geen passende stand. Zet bewegingsinterpolatie aan "
                                                       "(Instellingen → Beeld).")
            # 6. RTX VSR
            if m.s.get("rtx_vsr"):
                if m.vsr_state():
                    add(OK, "RTX Video Super Resolution", f"Aan (×{m.vsr_state():g}). Staat 'Super Resolution' ook aan "
                                                          "in de NVIDIA App? Anders schaalt de driver gewoon op.")
                elif getattr(m, "_vsr_failed", False):
                    add(BAD, "RTX Video Super Resolution", "Werkt niet: deze mpv-versie of videokaart ondersteunt het "
                                                           "niet. Werk libmpv-2.dll en je NVIDIA-driver bij.")
                else:
                    add(INFO, "RTX Video Super Resolution", "Staat aan, maar nu niet nodig (HDR, of beeld is al "
                                                            "schermvullend).")
            else:
                add(INFO, "RTX Video Super Resolution", "Uit. Aanzetten bij Instellingen → Beeld (voor SD/720p).")
            # 7. HDR
            g_in = (vp.get("gamma") or "")
            g_out = ((prop("video-target-params") or {}).get("gamma") or "")
            if g_in in ("pq", "hlg"):
                if g_out in ("pq", "hlg"):
                    add(OK, "HDR", f"HDR-beeld ({g_in}) gaat als HDR naar je scherm")
                elif (m.s.get("hdr_mode") or "auto") == "uit":
                    add(INFO, "HDR", "HDR-beeld wordt omgezet naar SDR (zo ingesteld)")
                else:
                    add(WARN, "HDR", "HDR-beeld, maar je scherm krijgt SDR. Zet in Windows bij Beeldscherm "
                                     "'HDR gebruiken' aan.")
            else:
                add(INFO, "HDR", f"Deze zender is geen HDR ({g_in or 'SDR'}); er hoeft niets.")
            # 8. shaders
            sh = m._opt("glsl-shaders") or []
            sh = [sh] if isinstance(sh, str) and sh else (sh if isinstance(sh, list) else [])
            names = [os.path.basename(x) for x in sh if x]
            add(INFO, "Shaders", ", ".join(names) if names else "Geen (AI-opschaling en Superzoom staan uit)")
            # 9. geluid
            ao = prop("current-ao")
            ap = prop("audio-out-params") or {}
            if ap:
                rate = ap.get("samplerate")
                txt = f"{ao or '?'} · {rate or '?'} Hz · {ap.get('channel-count') or ap.get('channels') or '?'} kan. " \
                      f"· {ap.get('format', '?')}" + (" · exclusief (bit-perfect)" if m.s.get("audio_exclusive") else "")
                spdif = "spdif" in str(ap.get("format", ""))
                chans = int(ap.get("channel-count") or 0)
                tips = []
                if rate and int(rate) != 48000 and not spdif:
                    tips.append(f"Windows rekent alles om naar {int(rate) // 1000} kHz; tv-geluid is 48 kHz. Zet je "
                                "geluidsapparaat in Windows op 24 bit, 48000 Hz (Geluid → Eigenschappen → Geavanceerd)")
                if chans >= 6 and not spdif:
                    tips.append(f"Windows staat op {chans} luidsprekers. Heb je stereo of een koptelefoon, zet het "
                                "dan op Stereo (Geluid → Configureren), anders valt dialoog soms weg")
                if m.s.get("passthrough") and not spdif:
                    tips.append("Passthrough staat aan, maar deze zender heeft geen Dolby-geluid: dan wordt gewoon "
                                "gedecodeerd (dat is goed)")
                warn = any(not t.startswith("Passthrough") for t in tips)
                add(WARN if warn else OK, "Geluid",
                    txt + ("".join(". " + t for t in tips)))
            else:
                add(BAD, "Geluid", "Geen geluid actief. Kijk bij Instellingen → Geluid (passthrough uit, "
                                   "luidsprekers 'Zoals Windows').")

    def _system_tests(self, m, add):
        # 10. schermen
        for sc in QGuiApplication.screens():
            dev = dmodes.device_for(sc) if dmodes.AVAILABLE else None
            rates = dmodes.rates(dev) if dev else []
            good50 = [h for h in rates if dmodes.fits(h, 50)]
            txt = (f"{sc.size().width()}×{sc.size().height()} @ {sc.refreshRate():.0f} Hz, schaal {sc.devicePixelRatio():g}"
                   + (f" · standen: {', '.join(str(r) for r in rates)} Hz" if rates else ""))
            if rates and not good50:
                st = INFO if m.s.get("interpolation") else WARN
                add(st, f"Scherm {sc.name()}", txt + " · geen stand die past op 50 fps"
                    + (" (bewegingsinterpolatie staat aan: prima)" if st == INFO else "; zet bewegingsinterpolatie aan"))
            else:
                add(INFO, f"Scherm {sc.name()}", txt + (f" · beste voor NL-tv: {good50[0]} Hz" if good50 else ""))

        # 11. OSD
        add(INFO, "Menu's in beeld", f"{QGuiApplication.platformName()} · doorzichtig: "
                                     f"{'nee (dekkend ingesteld)' if m.s.get('osd_opaque') else 'ja'} · "
                                     f"doorzichtigheid {int(float(m.s.get('osd_opacity', 1.0)) * 100)}%")

        # 12. wachtwoorden
        try:
            from config import SETTINGS_FILE
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                raw = f.read()
            if sys.platform != "win32":
                add(INFO, "Wachtwoorden", "Versleutelen kan alleen op Windows")
            elif '"xt_pass": "' in raw and '"xt_pass": "dpapi:' not in raw and '"xt_pass": ""' not in raw:
                add(WARN, "Wachtwoorden", "Nog niet versleuteld: open Instellingen en klik op Opslaan.")
            else:
                add(OK, "Wachtwoorden", "Versleuteld opgeslagen (alleen leesbaar met jouw Windows-account)")
        except OSError:
            pass

        # 13. snelle start
        cache = getattr(m, "cache_info", None)
        if callable(cache):
            add(INFO, "Snelle start", cache())

        # 14. verbinding met de provider (op de achtergrond)
        if m.xtream:
            add(INFO, "Provider", "verbinding testen…")
            xt = m.xtream

            def work():
                t0 = time.time()
                try:
                    info = xt.login() or {}
                    ms = int((time.time() - t0) * 1000)
                    ui = info.get("user_info", {}) if isinstance(info, dict) else {}
                    act, mx = ui.get("active_cons", "?"), ui.get("max_connections", "?")
                    status = OK if ms < 1500 else WARN
                    self.sig.done.emit(status, "Provider",
                                       f"Antwoord in {ms} ms · status {ui.get('status', '?')} · verbindingen {act}/{mx}"
                                       + ("" if ms < 1500 else " · traag: zenders kunnen langzaam starten"))
                except Exception as e:
                    self.sig.done.emit(BAD, "Provider", f"Geen verbinding: {e}")
            threading.Thread(target=work, daemon=True).start()
