"""ZoomTV - OSD-elementen boven de video: zenderbalk, volume, status (REC/dempen/pauze) en mini-gids.

Het zijn losse doorzichtige vensters boven het videovenster. Daardoor kunnen ze logo's, balken en
afgeronde hoeken tonen, en werken ze zowel in de preview als in volledig beeld.
"""
import datetime as dt
import time

from PySide6.QtCore import Qt, QTimer, QRect, QRectF, QPoint, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QPainter, QColor, QFont, QFontMetrics, QPen, QPainterPath
from PySide6.QtWidgets import QWidget, QApplication

import ui_theme as T
import icons

BG = QColor(*T.OSD, 228)
BG2 = QColor(*(min(255, c + 14) for c in T.OSD), 235)
ACC = QColor(T.ACCENT)
TXT = QColor(T.TEXT)
MUT = QColor(T.MUTED)
LINE = QColor(T.LINE)
RED = QColor(T.RED)
DAGEN = ["ma", "di", "wo", "do", "vr", "za", "zo"]


def hm(d):
    return f"{d.astimezone():%H:%M}"


def osd_opacity(main):
    """Doorzichtigheid van alle menu's/OSD's (instelling 'osd_opacity', 0.35-1.0)."""
    try:
        return max(0.35, min(1.0, float(main.s.get("osd_opacity", 1.0))))
    except Exception:
        return 1.0


class OsdWindow(QWidget):
    USE_OSD_OPACITY = True     # ClickCatcher/LayoutEditor: altijd 1.0
    LAYOUT_KEY = None          # naam voor de eigen indeling (verplaatsen/vergroten met de muis)
    LAYOUT_LABEL = ""

    def __init__(self, main, interactive=False):
        # Eigendom van het hoofdvenster: blijft er altijd direct boven (ook in volledig scherm),
        # maar zweeft niet boven andere programma's.
        flags = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus
        if not interactive:
            flags |= Qt.WindowTransparentForInput
        super().__init__(main, flags)
        self.main = main
        # Doorzichtig (standaard) of dekkend (terugvaloptie als Windows doorzichtige vensters
        # boven volledig-scherm-video niet laat zien).
        self._opaque = bool(main.s.get("osd_opaque")) if hasattr(main, "s") else False
        if not self._opaque:
            self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.anim = QPropertyAnimation(self, b"windowOpacity", self)
        self.anim.setDuration(180)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.finished.connect(self._anim_done)
        self._hiding = False
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self.fade_out)

    # --------------------------------------------------------------- hulp
    def vrect(self):
        v = self.main.video
        return QRect(v.mapToGlobal(QPoint(0, 0)), v.size())

    def sc(self):
        base = max(0.55, min(1.7, self.vrect().height() / 1000.0))
        return base * max(0.4, min(3.0, float(self.user_lay().get("s", 1.0))))

    # --------------------------------------------------------------- eigen indeling
    def user_lay(self):
        if not self.LAYOUT_KEY or not hasattr(self.main, "s"):
            return {}
        return (self.main.s.get("osd_layout") or {}).get(self.LAYOUT_KEY) or {}

    def set_user_lay(self, **kw):
        lay = self.main.s.setdefault("osd_layout", {})
        d = dict(lay.get(self.LAYOUT_KEY) or {})
        d.update(kw)
        lay[self.LAYOUT_KEY] = d

    def user_width(self, default_w):
        f = self.user_lay().get("w")
        return int(f * self.vrect().width()) if f else default_w

    def setGeometry(self, *a):
        """Standaardplek uit place() + wat de gebruiker zelf verschoven/verbreed heeft."""
        r = QRect(*a) if len(a) == 4 else QRect(a[0])
        lay = self.user_lay()
        if lay:
            vr = self.vrect()
            if lay.get("w"):
                cx = r.center().x()
                r.setWidth(max(120, min(vr.width(), int(lay["w"] * vr.width()))))
                r.moveLeft(cx - r.width() // 2)
            r.translate(int(lay.get("dx", 0) * vr.width()), int(lay.get("dy", 0) * vr.height()))
            # altijd binnen het beeld houden
            r.moveLeft(max(vr.left(), min(r.left(), vr.right() - r.width() + 1)))
            r.moveTop(max(vr.top(), min(r.top(), vr.bottom() - r.height() + 1)))
        super().setGeometry(r)

    def font(self, pt, bold=False):
        f = QFont(self.main.font())
        f.setPointSizeF(pt * self.sc())
        f.setBold(bold)
        return f

    def can_show(self):
        m = self.main
        return m.video.isVisible() and m.isVisible() and not m.isMinimized()

    def place(self):
        pass

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            if self._opaque:
                p.fillRect(self.rect(), QColor(T.OSD_SOLID))
            self._paint(p)
        except Exception:
            import traceback
            traceback.print_exc()
        finally:
            p.end()

    def _paint(self, p):
        pass

    def place_shifted(self):
        """Plaats + OLED-bescherming: elke paar minuten een paar pixels verschuiven."""
        self.place()
        if getattr(self.main, "osd_edit", False):
            return
        off = self.main.oled_offset() if hasattr(self.main, "oled_offset") else None
        if off is not None and (off.x() or off.y()):
            self.move(self.x() + off.x(), self.y() + off.y())

    def full_opacity(self):
        return osd_opacity(self.main) if self.USE_OSD_OPACITY else 1.0

    def pop(self, ms=4000):
        if not self.can_show():
            return
        self.place_shifted()
        if not self.isVisible() or self._hiding:
            self._hiding = False
            self.anim.stop()
            self.setWindowOpacity(0.0)
            self.show()
            self.anim.setStartValue(0.0)
            self.anim.setEndValue(self.full_opacity())
            self.anim.start()
        self.raise_()
        self.update()
        if ms:
            self.hide_timer.start(ms)
        else:
            self.hide_timer.stop()

    def fade_out(self):
        if getattr(self.main, "osd_edit", False) and self.LAYOUT_KEY:
            return                      # tijdens indeling aanpassen blijft alles staan
        if not self.isVisible() or self._hiding:
            return
        self._hiding = True
        self.anim.stop()
        self.anim.setStartValue(self.windowOpacity())
        self.anim.setEndValue(0.0)
        self.anim.start()

    def _anim_done(self):
        if self._hiding:
            self.hide()
            self._hiding = False

    def panel(self, p, r, radius=14, bg=BG):
        path = QPainterPath()
        path.addRoundedRect(QRectF(r), radius, radius)
        p.fillPath(path, bg)
        p.setPen(QPen(LINE, 1))
        p.drawPath(path)

    def badge(self, p, x, y, text, color=ACC, fill=False):
        f = self.font(9, True)
        p.setFont(f)
        fm = QFontMetrics(f)
        w, h = fm.horizontalAdvance(text) + 14 * self.sc(), fm.height() + 4 * self.sc()
        r = QRectF(x, y, w, h)
        path = QPainterPath()
        path.addRoundedRect(r, 5, 5)
        if fill:
            p.fillPath(path, color)
            p.setPen(QColor("white"))
        else:
            p.setPen(QPen(color, 1.4))
            p.drawPath(path)
        p.drawText(r, Qt.AlignCenter, text)
        return w


class ChannelBanner(OsdWindow):
    """Zenderbalk onderin bij zappen (of toets I)."""
    LAYOUT_KEY, LAYOUT_LABEL = "banner", "Zenderbalk"

    def __init__(self, main):
        super().__init__(main)
        self.mode = "live"

    DESC_LINES = 3

    def place(self):
        vr, s = self.vrect(), self.sc()
        w = int(min(vr.width() * 0.9, 1250 * s))
        h = int(200 * s)
        h += int(self._desc_height(len(self._desc_lines(self._desc_width(w)))))
        self.setGeometry(vr.x() + (vr.width() - w) // 2, vr.bottom() - h - int(36 * s), w, h)

    def _desc(self):
        """Omschrijving voor de balk: van het huidige programma (live) of van de film/aflevering."""
        m = self.main
        if not m.s.get("banner_desc", True):
            return ""
        try:
            if self.mode == "vod":
                return ((m.vod or {}).get("meta") or {}).get("plot", "").strip() if m.vod else ""
            if m.current is None or m.current >= len(m.channels):
                return ""
            cur = m.now_next(m.channels[m.current])[0]
            return (cur[3] if cur and len(cur) > 3 and cur[3] else "").strip()
        except Exception:
            return ""

    def _desc_lines(self, w):
        """Omschrijving verdeeld over max. DESC_LINES regels, de laatste zo nodig afgekapt met '…'."""
        text = " ".join(self._desc().split())
        if not text or w <= 50:
            return []
        fm = QFontMetrics(self.font(10.5))
        lines, cur = [], ""
        words = text.split(" ")
        for k, word in enumerate(words):
            trial = f"{cur} {word}".strip()
            if fm.horizontalAdvance(trial) <= w:
                cur = trial
                continue
            if cur:
                lines.append(cur)
            cur = word
            if len(lines) == self.DESC_LINES - 1:
                cur = " ".join(words[k:])
                break
        lines.append(fm.elidedText(cur, Qt.ElideRight, int(w)))
        return lines[:self.DESC_LINES]

    def _desc_width(self, total_w):
        s = self.sc()
        return total_w - 2 - 40 * s - (0 if self.mode == "vod" else 92 * s)

    def _desc_height(self, n):
        return (n * 23 + 14) * self.sc() if n else 0

    def _paint_desc(self, p, x, y, w, s):
        lines = self._desc_lines(w)
        p.setFont(self.font(10.5))
        p.setPen(TXT)
        lh = 23 * s
        for n, line in enumerate(lines):
            p.drawText(QRectF(x, y + n * lh, w, lh), Qt.AlignLeft | Qt.AlignVCenter, line)

    def show_channel(self, ms=5000):
        if self.main.current is None:
            return
        self.mode = "live"
        self.pop(ms)

    def show_vod(self, ms=4000):
        if self.main.vod is None:
            return
        self.mode = "vod"
        self.pop(ms)

    def _tech_badges(self):
        m, out = self.main, []
        vp = m.prop("video-params") or {}
        h = vp.get("h") or 0
        if h:
            out.append("4K" if h >= 2000 else "FHD" if h >= 1000 else "HD" if h >= 700 else "SD")
        if (vp.get("gamma") or "") in ("pq", "hlg"):
            out.append("HDR")
        ap = m.prop("audio-params") or {}
        ch = ap.get("channel-count") or 0
        if ch:
            out.append("5.1" if ch == 6 else "7.1" if ch == 8 else "Stereo" if ch == 2 else f"{ch} kan.")
        return out

    def _paint(self, p):
        s = self.sc()
        r = self.rect().adjusted(1, 1, -1, -1)
        self.panel(p, r, 16 * s)
        m = self.main
        pad = 20 * s
        x0 = r.x() + pad
        # klok rechtsboven
        now = dt.datetime.now()
        p.setFont(self.font(17, True))
        p.setPen(TXT)
        clock_r = QRectF(r.right() - 220 * s, r.y() + 10 * s, 200 * s, 36 * s)
        p.drawText(clock_r, Qt.AlignRight | Qt.AlignVCenter, f"{now:%H:%M}")
        p.setFont(self.font(9))
        p.setPen(MUT)
        p.drawText(QRectF(clock_r.x(), clock_r.bottom() - 4 * s, clock_r.width(), 20 * s),
                   Qt.AlignRight | Qt.AlignVCenter, f"{DAGEN[now.weekday()]} {now:%d-%m}")
        if self.mode == "vod":
            self._paint_vod(p, r, s, x0)
            self._paint_desc(p, x0, r.y() + 166 * s, r.width() - 2 * pad, s)
            return
        if m.current is None or m.current >= len(m.channels):
            return
        c = m.channels[m.current]
        # logo
        logo_w = 0
        pm = m.logos.pixmap(c.logo) if c.logo and m.s.get("show_logos") else None
        if pm is not None:
            target = QRect(int(x0), int(r.y() + 16 * s), int(130 * s), int(66 * s))
            sp = pm.scaled(target.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawPixmap(target.x() + (target.width() - sp.width()) // 2,
                         target.y() + (target.height() - sp.height()) // 2, sp)
            logo_w = 146 * s
        tx = x0 + logo_w
        # nummer + naam
        p.setFont(self.font(18, True))
        p.setPen(ACC)
        num = f"{c.number}"
        fm = QFontMetrics(p.font())
        p.drawText(QRectF(tx, r.y() + 14 * s, 300 * s, 40 * s), Qt.AlignLeft | Qt.AlignVCenter, num)
        nx = tx + fm.horizontalAdvance(num) + 12 * s
        p.setPen(TXT)
        name_w = clock_r.x() - nx - 20 * s
        p.drawText(QRectF(nx, r.y() + 14 * s, name_w, 40 * s), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(c.name, Qt.ElideRight, int(name_w)))
        # badges
        bx, by = tx, r.y() + 58 * s
        live_rec = m.live_rec and any(rr["id"] == m.live_rec and rr["channel_url"] == c.url for rr in m.recs)
        if live_rec:
            bx += self.badge(p, bx, by, "● REC", RED, fill=True) + 6 * s
        if c.url in m.fav_set:
            bx += self.badge(p, bx, by, "★ FAVORIET", QColor("#f5c542")) + 6 * s
        for b in self._tech_badges():
            bx += self.badge(p, bx, by, b) + 6 * s
        # nu / straks
        cur, nxt = m.now_next(c)
        y = r.y() + 96 * s
        lab_w = 92 * s
        if cur:
            self._prog_line(p, x0, y, r.right() - pad, "NU", cur, s, lab_w, True)
        else:
            p.setFont(self.font(11))
            p.setPen(MUT)
            p.drawText(QRectF(x0, y, r.width(), 30 * s), Qt.AlignLeft | Qt.AlignVCenter, "Geen programma-informatie")
        desc_h = 0
        n = len(self._desc_lines(r.right() - pad - x0 - lab_w)) if cur else 0
        if n:
            desc_h = self._desc_height(n)
            self._paint_desc(p, x0 + lab_w, y + 46 * s, r.right() - pad - x0 - lab_w, s)
        if nxt:
            self._prog_line(p, x0, y + 58 * s + desc_h, r.right() - pad, "STRAKS", nxt, s, lab_w, False)

    def _prog_line(self, p, x, y, right, label, prog, s, lab_w, live):
        p.setFont(self.font(9, True))
        p.setPen(ACC if live else MUT)
        p.drawText(QRectF(x, y, lab_w, 26 * s), Qt.AlignLeft | Qt.AlignVCenter, label)
        p.setFont(self.font(11, True))
        p.setPen(TXT if live else MUT)
        t = f"{hm(prog[0])} – {hm(prog[1])}"
        fm = QFontMetrics(p.font())
        p.drawText(QRectF(x + lab_w, y, 200 * s, 26 * s), Qt.AlignLeft | Qt.AlignVCenter, t)
        tx = x + lab_w + fm.horizontalAdvance(t) + 16 * s
        p.setFont(self.font(12.5 if live else 11, live))
        fm2 = QFontMetrics(p.font())
        p.setPen(TXT if live else MUT)
        p.drawText(QRectF(tx, y, right - tx, 26 * s), Qt.AlignLeft | Qt.AlignVCenter,
                   fm2.elidedText(prog[2] or "", Qt.ElideRight, int(right - tx)))
        if live:
            s0, e0 = prog[0].timestamp(), prog[1].timestamp()
            frac = max(0.0, min(1.0, (time.time() - s0) / max(1.0, e0 - s0)))
            bar = QRectF(x + lab_w, y + 32 * s, right - x - lab_w - 60 * s, 6 * s)
            path = QPainterPath()
            path.addRoundedRect(bar, 3 * s, 3 * s)
            p.fillPath(path, LINE)
            done = QPainterPath()
            done.addRoundedRect(QRectF(bar.x(), bar.y(), bar.width() * frac, bar.height()), 3 * s, 3 * s)
            p.fillPath(done, ACC)
            p.setFont(self.font(9))
            p.setPen(MUT)
            p.drawText(QRectF(bar.right() + 8 * s, bar.y() - 8 * s, 52 * s, 22 * s), Qt.AlignLeft | Qt.AlignVCenter,
                       f"{int(frac * 100)}%")

    def _paint_vod(self, p, r, s, x0):
        m = self.main
        v = m.vod
        kind = {"movie": "FILM", "series": "SERIE", "catchup": "TERUGKIJKEN"}.get(v["meta"].get("kind"), "OPNAME")
        bx = x0
        bx += self.badge(p, bx, r.y() + 20 * s, kind, ACC, fill=True) + 8 * s
        for b in self._tech_badges():
            bx += self.badge(p, bx, r.y() + 20 * s, b) + 6 * s
        p.setFont(self.font(17, True))
        p.setPen(TXT)
        fm = QFontMetrics(p.font())
        tw = r.width() - 2 * 20 * s - 230 * s
        p.drawText(QRectF(x0, r.y() + 52 * s, tw, 44 * s), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(v["title"], Qt.ElideRight, int(tw)))
        pos, dur = m.prop("time-pos") or 0, m.prop("duration") or 0
        if dur:
            bar = QRectF(x0, r.y() + 118 * s, r.width() - 2 * 20 * s, 8 * s)
            path = QPainterPath()
            path.addRoundedRect(bar, 4 * s, 4 * s)
            p.fillPath(path, LINE)
            done = QPainterPath()
            done.addRoundedRect(QRectF(bar.x(), bar.y(), bar.width() * min(1.0, pos / dur), bar.height()), 4 * s, 4 * s)
            p.fillPath(done, ACC)
            from vod import fmt_time
            p.setFont(self.font(11, True))
            p.setPen(TXT)
            p.drawText(QRectF(x0, bar.bottom() + 8 * s, 300 * s, 28 * s), Qt.AlignLeft | Qt.AlignVCenter, fmt_time(pos))
            p.setPen(MUT)
            eind = dt.datetime.now() + dt.timedelta(seconds=max(0, dur - pos))
            p.drawText(QRectF(bar.right() - 420 * s, bar.bottom() + 8 * s, 420 * s, 28 * s), Qt.AlignRight | Qt.AlignVCenter,
                       f"-{fmt_time(dur - pos)}  ·  eindigt om {eind:%H:%M}  ·  {fmt_time(dur)}")
        if m.vod_queue:
            p.setFont(self.font(10))
            p.setPen(MUT)
            p.drawText(QRectF(x0, r.bottom() - 34 * s, r.width() - 40 * s, 26 * s), Qt.AlignLeft | Qt.AlignVCenter,
                       f"Volgende (N): {m.vod_queue[0][1]}")


class VolumeOsd(OsdWindow):
    """Volumebalk rechtsboven."""
    LAYOUT_KEY, LAYOUT_LABEL = "volume", "Volume"

    def place(self):
        vr, s = self.vrect(), self.sc()
        w, h = int(330 * s), int(64 * s)
        self.setGeometry(vr.right() - w - int(30 * s), vr.y() + int(30 * s), w, h)

    def show_volume(self):
        self.pop(1600)

    def _paint(self, p):
        s = self.sc()
        r = self.rect().adjusted(1, 1, -1, -1)
        self.panel(p, r, 14 * s)
        m = self.main
        muted = bool(m._opt("mute"))
        try:
            vol = int(m.player["volume"])
        except Exception:
            vol = 0
        p.setFont(self.font(15))
        p.setPen(RED if muted else TXT)
        p.drawText(QRectF(r.x() + 12 * s, r.y(), 40 * s, r.height()), Qt.AlignCenter, "🔇" if muted else "🔊")
        bar = QRectF(r.x() + 62 * s, r.center().y() - 4 * s, r.width() - 150 * s, 8 * s)
        path = QPainterPath()
        path.addRoundedRect(bar, 4 * s, 4 * s)
        p.fillPath(path, LINE)
        frac = 0 if muted else min(1.0, vol / 100.0)
        done = QPainterPath()
        done.addRoundedRect(QRectF(bar.x(), bar.y(), bar.width() * frac, bar.height()), 4 * s, 4 * s)
        p.fillPath(done, RED if vol > 100 else ACC)
        p.setFont(self.font(11, True))
        p.setPen(TXT)
        p.drawText(QRectF(bar.right() + 8 * s, r.y(), 70 * s, r.height()), Qt.AlignLeft | Qt.AlignVCenter,
                   "uit" if muted else f"{vol}%")


class StreamInfoOsd(OsdWindow):
    """Technische informatie over wat er speelt (toets T): beeld, decoder, geluid, verbinding.
    Handig om providers te vergelijken en te zien waarom een zender hapert."""
    LAYOUT_KEY, LAYOUT_LABEL = "streaminfo", "Stream-info"

    def __init__(self, main):
        super().__init__(main)
        self.rows = []
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self._drops0 = None

    def toggle(self):
        if self.isVisible() and not self._hiding:
            self.timer.stop()
            self.fade_out()
            return
        self._drops0 = None
        self._collect()
        self.pop(10 ** 9)                  # blijft staan tot je weer op T drukt
        self.timer.start()

    def _tick(self):
        if not self.isVisible() or self._hiding:
            self.timer.stop()
            return
        self._collect()
        self.place()
        self.update()

    @staticmethod
    def _rate(bits):
        try:
            bits = float(bits)
        except (TypeError, ValueError):
            return ""
        return f"{bits / 1e6:.1f} Mbit/s" if bits >= 1e6 else f"{bits / 1e3:.0f} kbit/s"

    def _collect(self):
        m = self.main
        g = m.prop
        rows = []
        vp = g("video-params") or {}
        codec = (g("video-format") or g("video-codec") or "").split(" ")[0].upper()
        if vp.get("w"):
            fps = g("container-fps") or g("estimated-vf-fps")
            res = f"{vp.get('w')}×{vp.get('h')}"
            rows.append(("Beeld", "  ·  ".join(x for x in (res, codec, f"{float(fps):.2f} fps" if fps else "",
                                                             self._rate(g("video-bitrate"))) if x)))
            color = "  ·  ".join(str(x) for x in (vp.get("pixelformat"), vp.get("primaries"), vp.get("gamma")) if x)
            if color:
                rows.append(("Kleur", color))
        hw = g("hwdec-current") or ""
        rows.append(("Decoder", f"videokaart ({hw})" if hw and hw != "no" else "processor (software)"))
        disp = g("display-fps")
        drops = (int(g("frame-drop-count") or 0) + int(g("decoder-frame-drop-count") or 0))
        if self._drops0 is None:
            self._drops0 = drops
        new = drops - self._drops0
        rows.append(("Scherm", "  ·  ".join(x for x in (f"{float(disp):.0f} Hz" if disp else "",
                                                       f"{new} beelden overgeslagen (sinds openen)") if x)))
        ap = g("audio-params") or {}
        acodec = (g("audio-codec-name") or "").upper()
        if acodec or ap:
            ch = ap.get("hr-channels") or ap.get("channels") or ""
            sr = ap.get("samplerate")
            rows.append(("Geluid", "  ·  ".join(x for x in (acodec, str(ch), f"{int(sr) / 1000:g} kHz" if sr else "",
                                                           self._rate(g("audio-bitrate"))) if x)))
        cache = g("demuxer-cache-duration")
        speed = g("cache-speed")
        net = []
        if cache is not None:
            net.append(f"{float(cache):.1f} s buffer")
        if speed:
            net.append(f"ontvangst {self._rate(float(speed) * 8)}")
        if net:
            rows.append(("Verbinding", "  ·  ".join(net)))
        self.rows = rows

    def place(self):
        vr, s = self.vrect(), self.sc()
        fm = QFontMetrics(self.font(11))
        w = int(max([fm.horizontalAdvance(v) for _k, v in self.rows] + [200]) + 150 * s)
        h = int((len(self.rows) + 1) * 30 * s + 26 * s)
        self.setGeometry(vr.x() + int(30 * s), vr.y() + int(90 * s), w, h)

    def _paint(self, p):
        s = self.sc()
        r = self.rect().adjusted(1, 1, -1, -1)
        self.panel(p, r, 14 * s)
        x, y = r.x() + 18 * s, r.y() + 12 * s
        p.setFont(self.font(10, True))
        p.setPen(ACC)
        p.drawText(QRectF(x, y, r.width(), 26 * s), Qt.AlignLeft | Qt.AlignVCenter, "STREAM-INFO   (T = sluiten)")
        y += 32 * s
        for k, v in self.rows:
            p.setFont(self.font(10, True))
            p.setPen(QColor(T.MUTED))
            p.drawText(QRectF(x, y, 110 * s, 26 * s), Qt.AlignLeft | Qt.AlignVCenter, k)
            p.setFont(self.font(11))
            p.setPen(TXT)
            p.drawText(QRectF(x + 112 * s, y, r.width() - 130 * s, 26 * s), Qt.AlignLeft | Qt.AlignVCenter, v)
            y += 30 * s


class StatusOsd(OsdWindow):
    """Blijvende pictogrammen linksboven: ● REC, gedempt, pauze."""
    LAYOUT_KEY, LAYOUT_LABEL = "status", "Status (REC / pauze)"

    def items(self):
        m = self.main
        out = []
        if any(r["status"] == "bezig" for r in m.recs):
            out.append(("● REC", RED, True))
        sp = getattr(m, "trick_speed", 0)
        if sp:
            out.append((f"{'⏩' if sp > 0 else '⏪'}  {abs(sp)}×", ACC, True))
        if m._opt("pause") and not sp:
            out.append(("⏸  PAUZE", ACC, False))
        if m._opt("mute") and not sp:
            out.append(("🔇  GEDEMPT", RED, False))
        if not out and getattr(m, "osd_edit", False):      # voorbeeld tijdens indeling aanpassen
            out = [("● REC", RED, True), ("⏸  PAUZE", ACC, False)]
        return out

    def place(self):
        vr, s = self.vrect(), self.sc()
        tn = getattr(self.main, "topnav", None)
        dy = tn.height() if tn is not None and tn.isVisible() and not tn._hiding else 0
        self.setGeometry(vr.x() + int(24 * s), vr.y() + int(24 * s) + dy, int(420 * s), int(44 * s))

    _since, _last_items = 0.0, None

    def refresh(self):
        its = self.items()
        if its and self.can_show():
            self.place_shifted()
            key = [t for t, _c, _f in its]
            if key != self._last_items:          # iets nieuws: even helder tonen
                self._last_items, self._since = key, time.time()
            if not self.isVisible() or self._hiding:
                self.pop(0)
            else:
                self.update()
            # OLED: blijvende labels na 30 s dimmen
            dim = self.main.s.get("oled_protect", True) and time.time() - self._since > 30
            target = min(0.4, self.full_opacity()) if dim else self.full_opacity()
            if not self.anim.state() and abs(self.windowOpacity() - target) > 0.05:
                self.setWindowOpacity(target)
        elif self.isVisible():
            self._last_items = None
            self.fade_out()

    def _paint(self, p):
        s = self.sc()
        x = 2
        for text, col, fill in self.items():
            f = self.font(11, True)
            p.setFont(f)
            fm = QFontMetrics(f)
            w = fm.horizontalAdvance(text) + 26 * s
            r = QRectF(x, 2, w, self.height() - 4)
            path = QPainterPath()
            path.addRoundedRect(r, 10 * s, 10 * s)
            p.fillPath(path, col if fill else BG)
            if not fill:
                p.setPen(QPen(col, 1.5))
                p.drawPath(path)
            p.setPen(QColor("white") if fill else col)
            p.drawText(r, Qt.AlignCenter, text)
            x += w + 10 * s


class MiniGuide(OsdWindow):
    """Zenderlijst met nu/straks in beeld. ↑↓ bladeren, ←→ groep, Enter kijken, Esc sluiten."""
    LAYOUT_KEY, LAYOUT_LABEL = "mini", "Mini-gids"
    ROWS = 9

    def __init__(self, main):
        super().__init__(main, interactive=True)
        self.group_idx, self.sel, self.idx = 0, 0, []
        self._hdr = {}            # klikbare delen van de kop: ◀, groepnaam, ▶
        self.setMouseTracking(True)

    def sc(self):
        return super().sc() * 0.8          # compacter: venster én letters ~20 % kleiner

    def place(self):
        vr, s = self.vrect(), self.sc()
        w = int(min(vr.width() * 0.6, 820 * s))
        h = int((84 + self.ROWS * 62 + 48) * s)
        h = min(h, vr.height() - int(40 * s))
        self.setGeometry(vr.x() + int(40 * s), vr.y() + (vr.height() - h) // 2, w, h)

    def _group_channels(self, g):
        return self.main.channels_in_group(g)

    def open(self):
        m = self.main
        if not m.channels:
            return
        self.group_idx = max(0, m.group.currentIndex())
        self.idx = self._group_channels(self.group_idx) or list(range(len(m.channels)))
        self.sel = self.idx.index(m.current) if m.current in self.idx else 0
        self.pop(12000)

    def toggle(self):
        if self.isVisible() and not self._hiding:
            self.fade_out()
        else:
            self.open()

    def key(self, k):
        n = len(self.idx)
        if k in ("UP", "DOWN", "PGUP", "PGDWN"):
            step = {"UP": -1, "DOWN": 1, "PGUP": -self.ROWS, "PGDWN": self.ROWS}[k]
            self.sel = (self.sel + step) % max(1, n)
        elif k in ("LEFT", "RIGHT"):
            cnt = self.main.group.count()
            for _ in range(cnt):
                self.group_idx = (self.group_idx + (1 if k == "RIGHT" else -1)) % max(1, cnt)
                lst = self._group_channels(self.group_idx)
                if lst:
                    self.idx, self.sel = lst, 0
                    break
        elif k == "ENTER":
            if self.idx:
                self.main.play(self.idx[self.sel])
        elif k == "ESC":
            return self.fade_out()
        self.hide_timer.start(12000)
        self.update()

    def _row_rect(self, n):
        s = self.sc()
        return QRectF(12 * s, (74 + n * 62) * s, self.width() - 24 * s, 58 * s)

    def set_group(self, g):
        lst = self._group_channels(g)
        if not lst:
            self.main.osd("Deze groep is leeg", 1200)
            return
        self.group_idx, self.idx = g, lst
        m = self.main
        self.sel = lst.index(m.current) if m.current in lst else 0
        self.hide_timer.start(12000)
        self.update()

    def _group_menu(self, at):
        """Klik op de groepnaam: alle groepen om uit te kiezen."""
        from PySide6.QtWidgets import QMenu
        m = self.main
        menu = QMenu(self)
        for i in range(m.group.count()):
            it = m.group.item(i)
            a = menu.addAction(it.text() if it else m.group.itemText(i), lambda i=i: self.set_group(i))
            a.setCheckable(True)
            a.setChecked(i == self.group_idx)
        self.hide_timer.stop()
        menu.exec(at)
        self.hide_timer.start(12000)

    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() == Qt.LeftButton:
            if self._hdr.get("left") and self._hdr["left"].contains(pos):
                return self.key("LEFT")
            if self._hdr.get("right") and self._hdr["right"].contains(pos):
                return self.key("RIGHT")
            if self._hdr.get("name") and self._hdr["name"].contains(pos):
                return self._group_menu(self.mapToGlobal(self._hdr["name"].bottomLeft().toPoint()))
            if self._hdr.get("close") and self._hdr["close"].contains(pos):
                return self.fade_out()
        if e.button() == Qt.RightButton:        # rechtsklik op de mini-gids = sluiten
            return self.fade_out()
        for n in range(self.ROWS):
            if self._row_rect(n).contains(e.position()):
                k = self._first() + n
                if k < len(self.idx):
                    self.sel = k
                    self.main.play(self.idx[k])
                    self.hide_timer.start(12000)
                    self.update()
                return

    def wheelEvent(self, e):
        # scrollen op de kop = andere groep, op de lijst = bladeren
        if e.position().y() < 74 * self.sc():
            return self.key("LEFT" if e.angleDelta().y() > 0 else "RIGHT")
        self.key("UP" if e.angleDelta().y() > 0 else "DOWN")

    def mouseMoveEvent(self, e):
        pos = e.position()
        hot = next((k for k, r in self._hdr.items() if r.contains(pos)), None)
        if hot != getattr(self, "_hot", None):
            self._hot = hot
            self.setCursor(Qt.PointingHandCursor if hot or pos.y() > 70 * self.sc() else Qt.ArrowCursor)
            self.update()

    def _first(self):
        return max(0, min(self.sel - self.ROWS // 2, len(self.idx) - self.ROWS))

    def _paint(self, p):
        s = self.sc()
        r = self.rect().adjusted(1, 1, -1, -1)
        self.panel(p, r, 16 * s)
        m = self.main
        # kop: groep
        p.setFont(self.font(9, True))
        p.setPen(MUT)
        p.drawText(QRectF(20 * s, 12 * s, 200 * s, 22 * s), Qt.AlignLeft | Qt.AlignVCenter, "GROEP")
        # klikbare kop: [◀]  groepnaam ▾  [▶]
        hot = getattr(self, "_hot", None)
        y0, hh = 32 * s, 34 * s
        left = QRectF(16 * s, y0, 36 * s, hh)
        right = QRectF(r.width() - 140 * s - 36 * s, y0, 36 * s, hh)
        name = QRectF(left.right() + 6 * s, y0, right.left() - left.right() - 12 * s, hh)
        cl = QRectF(r.width() - 36 * s, 6 * s, 26 * s, 26 * s)     # sluitknop ×
        self._hdr = {"left": left, "name": name, "right": right, "close": cl}
        cpath = QPainterPath()
        cpath.addRoundedRect(cl, 13 * s, 13 * s)
        p.fillPath(cpath, QColor("white") if hot == "close" else QColor(255, 255, 255, 30))
        ci = int(13 * s)
        p.drawPixmap(QRectF(cl.center().x() - ci / 2, cl.center().y() - ci / 2, ci, ci).toRect(),
                     icons.cached_pixmap("close", T.SEL_TEXT if hot == "close" else T.TEXT, ci))
        for key, rr in (("left", left), ("right", right)):
            path = QPainterPath()
            path.addRoundedRect(rr, hh / 2, hh / 2)
            p.fillPath(path, QColor("white") if hot == key else QColor(255, 255, 255, 30))
            p.setFont(self.font(12, True))
            p.setPen(QColor(T.SEL_TEXT) if hot == key else TXT)
            p.drawText(rr, Qt.AlignCenter, "‹" if key == "left" else "›")
        if hot == "name":
            path = QPainterPath()
            path.addRoundedRect(name, 8 * s, 8 * s)
            p.fillPath(path, QColor(255, 255, 255, 30))
        p.setFont(self.font(14, True))
        p.setPen(TXT)
        it = m.group.item(self.group_idx)
        gtxt = it.text() if it else m.group.itemText(self.group_idx)
        p.drawText(name.adjusted(10 * s, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(p.font()).elidedText(f"{gtxt}  ▾", Qt.ElideRight, int(name.width() - 14 * s)))
        p.setFont(self.font(10))
        p.setPen(MUT)
        p.drawText(QRectF(r.right() - 140 * s, 32 * s, 120 * s, 34 * s), Qt.AlignRight | Qt.AlignVCenter,
                   f"{self.sel + 1} / {len(self.idx)}")
        first = self._first()
        now = time.time()
        for n in range(self.ROWS):
            k = first + n
            if k >= len(self.idx):
                break
            i = self.idx[k]
            c = m.channels[i]
            rr = self._row_rect(n)
            if rr.bottom() > r.bottom() - 36 * s:
                break
            selected = k == self.sel
            path = QPainterPath()
            path.addRoundedRect(rr, 10 * s, 10 * s)
            if selected:
                p.fillPath(path, QColor(T.SEL_BG))
            elif i == m.current:
                p.fillPath(path, BG2)
            x = rr.x() + 10 * s
            p.setFont(self.font(11, True))
            p.setPen(QColor(T.SEL_SUB) if selected else ACC)
            p.drawText(QRectF(x, rr.y(), 54 * s, rr.height()), Qt.AlignLeft | Qt.AlignVCenter, str(c.number))
            x += 56 * s
            ic = m.logos.icon(c.logo) if c.logo and m.s.get("show_logos") else None
            if ic:
                pm = ic.pixmap(56, 32)
                p.drawPixmap(int(x), int(rr.y() + (rr.height() - 32 * s) / 2),
                             pm.scaled(int(56 * s), int(32 * s), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            x += 66 * s
            name_w = 230 * s
            p.setFont(self.font(11.5, True))
            p.setPen(QColor(T.NAME_SEL) if selected else TXT)
            fm = QFontMetrics(p.font())
            p.drawText(QRectF(x, rr.y(), name_w, rr.height()), Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(c.name, Qt.ElideRight, int(name_w)))
            x += name_w + 12 * s
            cur, nxt = m.now_next(c, fetch=False)
            w_left = rr.right() - x - 10 * s
            if cur:
                p.setFont(self.font(10.5))
                p.setPen(QColor(T.SEL_TEXT) if selected else TXT)
                fm2 = QFontMetrics(p.font())
                p.drawText(QRectF(x, rr.y() + 4 * s, w_left, rr.height() / 2), Qt.AlignLeft | Qt.AlignVCenter,
                           fm2.elidedText(cur[2] or "", Qt.ElideRight, int(w_left)))
                s0, e0 = cur[0].timestamp(), cur[1].timestamp()
                frac = max(0.0, min(1.0, (now - s0) / max(1.0, e0 - s0)))
                bar = QRectF(x, rr.y() + rr.height() * 0.68, min(140 * s, w_left * 0.35), 4 * s)
                p.fillRect(bar, LINE if not selected else QColor(27, 35, 80, 60))
                p.fillRect(QRectF(bar.x(), bar.y(), bar.width() * frac, bar.height()), QColor(T.SEL_TEXT) if selected else ACC)
                if nxt:
                    p.setFont(self.font(9))
                    p.setPen(QColor(T.SEL_SUB) if selected else MUT)
                    nx = bar.right() + 10 * s
                    fm3 = QFontMetrics(p.font())
                    p.drawText(QRectF(nx, rr.y() + rr.height() / 2, rr.right() - nx - 10 * s, rr.height() / 2),
                               Qt.AlignLeft | Qt.AlignVCenter,
                               fm3.elidedText(f"{hm(nxt[0])}  {nxt[2]}", Qt.ElideRight, int(rr.right() - nx - 10 * s)))
            else:
                p.setFont(self.font(10))
                p.setPen(MUT)
                from iptv_core import event_label
                p.drawText(QRectF(x, rr.y(), w_left, rr.height()), Qt.AlignLeft | Qt.AlignVCenter,
                           event_label(getattr(c, "event_ts", 0)) or "geen programma-info")
        p.setFont(self.font(9))
        p.setPen(MUT)
        p.drawText(QRectF(20 * s, r.bottom() - 34 * s, r.width() - 40 * s, 26 * s), Qt.AlignLeft | Qt.AlignVCenter,
                   "Klik = kijken   ‹ › of scrollen op de kop = groep   klik op de groepnaam = alle groepen   Esc, rechtsklik of × = sluiten")


class BlankScreen(OsdWindow):
    """OLED-rustscherm: bij een gepauzeerd beeld na een paar minuten het beeld zwart maken.
    Alleen een klein, donkergrijs 'Gepauzeerd' dat af en toe verspringt. Muis, toets of klik = terug."""
    USE_OSD_OPACITY = False

    def __init__(self, main):
        super().__init__(main, interactive=True)
        self.setCursor(Qt.BlankCursor)
        self.anim.setDuration(1500)          # rustig naar zwart

    def place(self):
        self.setGeometry(self.vrect())

    def place_shifted(self):
        self.place()

    def show_blank(self):
        if self.isVisible() and not self._hiding:
            return
        self._hiding = False
        self.place()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.anim.stop()
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.start()

    def wake(self):
        if self.isVisible():
            self.anim.stop()
            self._hiding = False
            self.hide()

    def mousePressEvent(self, e):
        self.main._user_act = time.time()
        self.wake()

    def _paint(self, p):
        p.fillRect(self.rect(), QColor(0, 0, 0))
        s = self.sc()
        p.setFont(self.font(11))
        p.setPen(QColor(48, 48, 52))
        txt = "⏸  Gepauzeerd  ·  beweeg de muis om verder te gaan"
        fm = QFontMetrics(p.font())
        w, h = fm.horizontalAdvance(txt) + 20, fm.height() + 10
        # elke 20 s op een andere plek, zodat ook deze letters nergens inbranden
        k = int(time.time() // 20)
        fx = ((k * 37) % 100) / 100.0
        fy = ((k * 61) % 100) / 100.0
        x = 40 * s + fx * max(1, self.width() - w - 80 * s)
        y = 40 * s + fy * max(1, self.height() - h - 80 * s)
        p.drawText(QRectF(x, y, w, h), Qt.AlignCenter, txt)


class LoadingCard(OsdWindow):
    """Kaartje midden in beeld tijdens het starten van een zender of film (logo, naam, draaiend rondje),
    en een duidelijke melding als een zender niet wil spelen - in plaats van een zwart of stilstaand beeld."""
    LAYOUT_KEY = None

    def __init__(self, main):
        super().__init__(main)
        self.state = None              # None | 'load' | 'retry' | 'error'
        self.title = ""
        self.sub = ""
        self.image = None              # functie die een QPixmap (logo/poster) geeft, of None
        self.kind = "zender"
        self.attempt = 0
        self.angle = 0
        self.t0 = 0.0
        self.spin = QTimer(self)
        self.spin.setInterval(33)
        self.spin.timeout.connect(self._tick)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self._appear)
        self._geo = None

    @property
    def active(self):
        return self.state is not None

    def start(self, title, image=None, kind="zender", sub=""):
        self.title, self.image, self.kind, self.sub = title, image, kind, sub
        self.state, self.attempt, self.t0 = "load", 0, time.time()
        if self.isVisible() and not self._hiding:
            self.update()
        else:
            self.delay.start(350)          # snelle zenders: geen geflits

    def retry(self, n):
        if self.state is None:
            return
        self.attempt = n
        self.state = "error" if n >= 3 else "retry"
        if self.isVisible() and not self._hiding:
            self.update()
        else:
            self._appear()

    def done(self):
        if self.state is None:
            return
        self.state = None
        self.delay.stop()
        self.spin.stop()
        self.fade_out()

    def _appear(self):
        if self.state and self.can_show():
            self.pop(0)
            self.spin.start()

    def _tick(self):
        if not self.isVisible():
            return
        self.angle = (self.angle + 9) % 360
        r = self._want_rect()
        if r != self._geo:
            self.place()
        self.update()

    def _want_rect(self):
        vr, s = self.vrect(), self.sc()
        w = int(min(vr.width() * 0.86, 560 * s))
        h = int(min(vr.height() * 0.8, 150 * s))
        return QRect(vr.x() + (vr.width() - w) // 2, vr.y() + (vr.height() - h) // 2, w, h)

    def place(self):
        self._geo = self._want_rect()
        super().setGeometry(self._geo)

    def _paint(self, p):
        if not self.state:
            return
        s = self.sc()
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 18 * s, 18 * s)
        o = T.OSD
        p.fillPath(path, QColor(o[0], o[1], o[2], 246))
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.drawPath(path)
        pad = 18 * s
        # links: logo / poster op een wit tegeltje
        tw, th = (76 * s, 112 * s) if self.kind == "film" else (124 * s, 72 * s)
        th = min(th, r.height() - 2 * pad)
        tile = QRectF(r.x() + pad, r.y() + (r.height() - th) / 2, tw, th)
        tp = QPainterPath()
        tp.addRoundedRect(tile, 10 * s, 10 * s)
        pm = None
        try:
            pm = self.image() if self.image else None
        except Exception:
            pm = None
        if pm is not None and not pm.isNull():
            light = self.kind != "film" and T.logo_is_light(pm)
            p.fillPath(tp, QColor(32, 36, 52, 238) if light else QColor(255, 255, 255, 238))
            sc_pm = pm.scaled(int(tile.width() - 12 * s), int(tile.height() - 10 * s), Qt.KeepAspectRatio,
                              Qt.SmoothTransformation)
            p.drawPixmap(int(tile.center().x() - sc_pm.width() / 2), int(tile.center().y() - sc_pm.height() / 2), sc_pm)
        else:
            p.fillPath(tp, QColor(255, 255, 255, 22))
            ic = icons.pixmap("film" if self.kind == "film" else "tv", T.TEXT, int(36 * s))
            p.drawPixmap(int(tile.center().x() - 18 * s), int(tile.center().y() - 18 * s), ic)
        x = tile.right() + 18 * s
        right = r.right() - pad - 46 * s
        w = right - x
        # titel
        p.setPen(TXT)
        p.setFont(self.font(15, True))
        fm = QFontMetrics(p.font())
        p.drawText(QRectF(x, r.y() + 20 * s, w, 34 * s), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(self.title, Qt.ElideRight, int(w)))
        # status
        secs = int(time.time() - self.t0)
        if self.state == "load":
            what = "Film laden…" if self.kind == "film" else "Zender laden…"
            status, col = (what + (f"  {secs} s" if secs >= 3 else "")), QColor(T.SUBTLE)
        elif self.state == "retry":
            status, col = f"Opnieuw verbinden…  (poging {self.attempt})", ACC
        else:
            status, col = "Deze zender geeft nu geen beeld", QColor("#ff8a7a")
        p.setPen(col)
        p.setFont(self.font(11.5, self.state == "error"))
        p.drawText(QRectF(x, r.y() + 56 * s, w, 26 * s), Qt.AlignLeft | Qt.AlignVCenter, status)
        hint = self.sub
        if self.state == "error":
            hint = "Enter = opnieuw   ·   ↑ ↓ = andere zender   ·   Backspace = vorige"
        elif self.state == "retry":
            hint = "ZoomTV blijft het proberen. Kies gerust een andere zender."
        if hint:
            p.setPen(MUT)
            p.setFont(self.font(9.5))
            fm2 = QFontMetrics(p.font())
            p.drawText(QRectF(x, r.y() + 86 * s, w + 46 * s, 40 * s), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                       fm2.elidedText(hint, Qt.ElideRight, int((w + 46 * s) * 2)))
        # rechts: draaiend rondje of waarschuwing
        cx, cy, rad = r.right() - pad - 18 * s, r.y() + 42 * s, 14 * s
        if self.state == "error":
            ic = icons.pixmap("warn", "#ff8a7a", int(32 * s))
            p.drawPixmap(int(cx - 16 * s), int(cy - 16 * s), ic)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 40), 3 * s))
            p.drawEllipse(QRectF(cx - rad, cy - rad, 2 * rad, 2 * rad))
            p.setPen(QPen(ACC, 3 * s, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(QRectF(cx - rad, cy - rad, 2 * rad, 2 * rad), int(-self.angle * 16), int(100 * 16))
