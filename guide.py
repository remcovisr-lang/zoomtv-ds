"""ZoomTV - TV-gids (EPG-raster). Klik op een programma of zender = overschakelen."""
import bisect
import datetime as dt
import time

from PySide6.QtCore import Qt, Signal, QRectF, QTimer, QPoint, QSize
from PySide6.QtGui import QPainterPath, QPainter, QColor, QFont, QFontMetrics, QPen, QGuiApplication
from PySide6.QtWidgets import (QSizePolicy, QAbstractScrollArea, QDialog, QVBoxLayout, QHBoxLayout, QComboBox,
                               QCheckBox, QLineEdit, QPushButton, QLabel, QToolTip, QWidget)

import icons
import ui_theme as T
# Zelfde stijl als de mini-gids en de menu's: donkere achtergrond, zachte afgeronde vlakken,
# themakleur voor wat nu loopt, witte 'pil' onder de muis.
BG = QColor(T.OSD_SOLID)
ROW_ALT = QColor(255, 255, 255, 5)
PROG = QColor(255, 255, 255, 16)
_a = QColor(T.ACCENT)
PROG_NOW = QColor(_a.red(), _a.green(), _a.blue(), 52)
PROG_HOVER = QColor(T.SEL_BG)
BORDER = QColor(T.LINE)
TEXT = QColor(T.TEXT)
SUB = QColor(T.MUTED)
NAME_BG = QColor(*(min(255, c + 10) for c in T.OSD))
PLAYING = QColor(T.ACCENT)
NOWLINE = QColor(T.RED)
DAGEN = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]


def dag(d, kort=True):
    n = DAGEN[d.weekday()]
    return n[:2] if kort else n


REC = QColor("#ff4a4a")


def clean_overlaps(progs):
    """Sommige providers leveren per zender twee gidsen door elkaar (iets andere tijden). Dan lagen
    programma's over elkaar en stond de tekst dubbel. Houd per tijdvak één programma over."""
    out_s, out_e, out = [], [], []
    for pr in sorted(progs, key=lambda x: (x[0], -(x[1] - x[0]).total_seconds())):
        st, en = pr[0].timestamp(), pr[1].timestamp()
        if en <= st:
            continue
        if out_e and st < out_e[-1]:
            if en - out_e[-1] < 120:          # (bijna) helemaal overlapt door het vorige: overslaan
                continue
            st = out_e[-1]                    # klein stukje overlap: laat dit programma pas daarna beginnen
            if out_e[-1] - pr[0].timestamp() > 0.5 * (en - pr[0].timestamp()):
                continue                      # meer dan de helft overlapt: dubbel, overslaan
        out_s.append(st)
        out_e.append(en)
        out.append(pr)
    return out_s, out_e, out


class GuideView(QAbstractScrollArea):
    clicked = Signal(int)
    prog_clicked = Signal(int, int)       # rij, programma-index (linksklik op een programma)
    context = Signal(int, int, QPoint)   # rij, programma-index, schermpositie
    scaled = Signal(float)

    BASE = dict(ROW_H=46, HEAD_H=28, NAME_W=240, PPM=6.0)   # PPM = pixels per minuut
    SCALES = (1.0, 1.15, 1.3, 1.5, 1.75, 2.0, 2.3)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.rows = []          # (kanaal-index, Channel, starts[], stops[], progs[])
        self.t0 = self.t1 = 0.0
        self.hover = None
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.horizontalScrollBar().setSingleStep(60)
        self.horizontalScrollBar().valueChanged.connect(lambda _: self.viewport().update())
        self.verticalScrollBar().valueChanged.connect(lambda _: self.viewport().update())
        self.scale = 0
        self.scale_key = "guide_scale"           # venster; volledig scherm = guide_scale_fs
        self.set_scale(float(main.s.get("guide_scale") or 1.3), keep_time=False)

    def set_scale(self, f, keep_time=True):
        """Lettergrootte van de gids: alles (rijen, zenderkolom, tijdschaal) groeit mee."""
        f = max(0.8, min(3.0, f))
        if f == self.scale:
            return
        mid = self.ts_of(self.NAME_W + (self.viewport().width() - self.NAME_W) * 0.2) if keep_time and self.rows else None
        top = self.verticalScrollBar().value() / self.ROW_H if keep_time and self.scale else 0
        self.scale = f
        self.ROW_H = int(self.BASE["ROW_H"] * f)
        self.HEAD_H = int(self.BASE["HEAD_H"] * f)
        self.NAME_W = int(self.BASE["NAME_W"] * f)
        self.PPM = self.BASE["PPM"] * f
        base = QFont(self.font()).pointSizeF()
        if base <= 0:
            base = 10.0
        self.f_title = QFont(self.font())
        self.f_title.setPointSizeF(base * 0.95 * f)
        self.f_title.setBold(True)
        self.f_sub = QFont(self.font())
        self.f_sub.setPointSizeF(base * 0.82 * f)
        self.verticalScrollBar().setSingleStep(self.ROW_H)
        self._update_bars()
        if mid is not None:
            vw = self.viewport().width() - self.NAME_W
            self.horizontalScrollBar().setValue(int((mid - self.t0) / 60.0 * self.PPM - vw * 0.2))
            self.verticalScrollBar().setValue(int(top * self.ROW_H))
        self.viewport().update()

    def step_scale(self, d):
        sc = self.SCALES
        i = min(range(len(sc)), key=lambda k: abs(sc[k] - self.scale))
        self.set_scale(sc[max(0, min(len(sc) - 1, i + d))])
        self.main.s[self.scale_key] = self.scale
        return self.scale

    def use_mode(self, fullscreen):
        self.scale_key = "guide_scale_fs" if fullscreen else "guide_scale"
        default = 1.75 if fullscreen else 1.3
        self.set_scale(float(self.main.s.get(self.scale_key) or default), keep_time=bool(self.rows))

    # ---------------------------------------------------------- data / geometrie
    def set_rows(self, rows, t0, t1):
        self.rows, self.t0, self.t1 = rows, t0, t1
        self.hover = None
        self._update_bars()
        self.viewport().update()

    def _update_bars(self):
        vw, vh = self.viewport().width(), self.viewport().height()
        total_w = (self.t1 - self.t0) / 60.0 * self.PPM
        hb, vb = self.horizontalScrollBar(), self.verticalScrollBar()
        hb.setPageStep(max(1, vw - self.NAME_W))
        hb.setRange(0, max(0, int(total_w - (vw - self.NAME_W))))
        vb.setPageStep(max(1, vh - self.HEAD_H))
        vb.setRange(0, max(0, len(self.rows) * self.ROW_H - (vh - self.HEAD_H)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._update_bars()

    def x_of(self, ts):
        return self.NAME_W + (ts - self.t0) / 60.0 * self.PPM - self.horizontalScrollBar().value()

    def ts_of(self, x):
        return self.t0 + (x - self.NAME_W + self.horizontalScrollBar().value()) / self.PPM * 60.0

    def row_at(self, y):
        if y < self.HEAD_H:
            return None
        r = int((y - self.HEAD_H + self.verticalScrollBar().value()) // self.ROW_H)
        return r if 0 <= r < len(self.rows) else None

    def prog_at(self, pos):
        r = self.row_at(pos.y())
        if r is None or pos.x() < self.NAME_W:
            return r, None
        _, _, starts, stops, progs = self.rows[r]
        ts = self.ts_of(pos.x())
        k = bisect.bisect_right(stops, ts)
        if k < len(progs) and starts[k] <= ts:
            return r, k
        return r, None

    def scroll_to(self, ts=None, channel_index=None):
        ts = ts or time.time()
        vw = self.viewport().width() - self.NAME_W
        self.horizontalScrollBar().setValue(int((ts - self.t0) / 60.0 * self.PPM - vw * 0.2))
        if channel_index is not None:
            for r, row in enumerate(self.rows):
                if row[0] == channel_index:
                    vh = self.viewport().height() - self.HEAD_H
                    self.verticalScrollBar().setValue(max(0, r * self.ROW_H - vh // 3))
                    break

    # ---------------------------------------------------------- tekenen
    def paintEvent(self, e):
        p = QPainter(self.viewport())
        vw, vh = self.viewport().width(), self.viewport().height()
        p.fillRect(0, 0, vw, vh, BG)
        if not self.rows:
            p.setPen(SUB)
            p.drawText(QRectF(0, 0, vw, vh), Qt.AlignCenter,
                       "Geen zenders met programma-informatie.\n"
                       "Is de TV-gids al geladen? Kijk rechtsonder in de statusbalk, of zet\n"
                       "\"Alleen zenders met gids\" uit.")
            return
        vval = self.verticalScrollBar().value()
        first = max(0, vval // self.ROW_H)
        last = min(len(self.rows), (vval + vh - self.HEAD_H) // self.ROW_H + 1)
        ts_l, ts_r = self.ts_of(self.NAME_W), self.ts_of(vw)
        now = time.time()
        fm_t, fm_s = QFontMetrics(self.f_title), QFontMetrics(self.f_sub)
        current = self.main.current
        rems = {(r["channel_url"], int(r["start"] // 60)) for r in self.main.s.get("reminders", [])}
        recs = {}
        for rc in self.main.recs:
            if rc["status"] in ("gepland", "bezig"):
                recs.setdefault(rc["channel_url"], []).append((rc["start"], rc["stop"], rc["status"]))

        for r in range(first, last):
            idx, ch, starts, stops, progs = self.rows[r]
            y = self.HEAD_H + r * self.ROW_H - vval
            if r % 2:
                p.fillRect(self.NAME_W, y, vw - self.NAME_W, self.ROW_H, ROW_ALT)
            k = bisect.bisect_right(stops, ts_l)
            while k < len(progs) and starts[k] < ts_r:
                s, st = starts[k], stops[k]
                x1, x2 = max(self.x_of(s), self.NAME_W), self.x_of(st)
                rect = QRectF(x1 + 1, y + 2, max(0.0, x2 - x1 - 2), self.ROW_H - 4)
                live = s <= now < st
                hot = self.hover == (r, k)
                col = PROG_HOVER if hot else (PROG_NOW if live else PROG)
                blk = QPainterPath()
                blk.addRoundedRect(rect, 9, 9)
                p.setRenderHint(QPainter.Antialiasing)
                p.fillPath(blk, BG)                   # eerst dicht, zodat nooit twee teksten door elkaar lopen
                p.fillPath(blk, col)
                rec_hit = next((x for x in recs.get(ch.url, ())   # minstens half opgenomen (niet: alleen de extra minuten)
                                if min(x[1], st) - max(x[0], s) >= 0.5 * max(60, st - s)), None)
                if rec_hit:
                    p.setPen(QPen(REC, 2))
                    rb = QPainterPath()
                    rb.addRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)
                    p.drawPath(rb)
                if live and rect.width() > 14:  # voortgang van het lopende programma
                    frac = (now - s) / max(1.0, st - s)
                    bh = max(3, int(4 * self.scale * 0.8))
                    track = QRectF(rect.x() + 8, rect.bottom() - bh - 3, rect.width() - 16, bh)
                    p.fillRect(track, QColor(27, 35, 80, 60) if hot else BORDER)
                    p.fillRect(QRectF(track.x(), track.y(), track.width() * frac, bh),
                               QColor(T.SEL_TEXT) if hot else PLAYING)
                p.setRenderHint(QPainter.Antialiasing, False)
                if rect.width() > 18:
                    tr = rect.adjusted(6, 3, -4, -3)
                    catch = s < now and ch.archive_days and s > now - ch.archive_days * 86400 and self.main.xtream
                    bell = (ch.url, int(s // 60)) in rems or (ch.url, int(s // 60) - 1) in rems or (ch.url, int(s // 60) + 1) in rems
                    # kleine pictogrammen vóór de titel: opname, herinnering, terugkijken
                    tags = ([("rec", "#ff6b75")] if rec_hit else []) + ([("bell", T.ACCENT)] if bell else []) + \
                           ([("restart", T.SUBTLE)] if catch and not live else [])
                    p.setFont(self.f_title)
                    tx = tr.x()
                    ih = max(10, int(fm_t.height() * 0.85))
                    ty = tr.y() + (tr.height() / 2 + 2 - ih) / 2
                    for name, colr in tags:
                        if tx + ih > tr.right() - 12:
                            break
                        p.drawPixmap(QRectF(tx, ty, ih, ih).toRect(), icons.cached_pixmap(name, colr, ih))
                        tx += ih + 4
                    tw = max(0, int(tr.right() - tx))
                    p.setPen(QColor(T.SEL_TEXT) if hot else TEXT)
                    p.drawText(QRectF(tx, tr.y(), tw, tr.height() / 2 + 2), Qt.AlignLeft | Qt.AlignVCenter,
                               fm_t.elidedText(progs[k][2] or "?", Qt.ElideRight, tw))
                    p.setFont(self.f_sub)
                    p.setPen(QColor(T.SEL_SUB) if hot else SUB)
                    when = f"{progs[k][0].astimezone():%H:%M}–{progs[k][1].astimezone():%H:%M}"
                    p.drawText(QRectF(tr.x(), tr.y() + tr.height() / 2, tr.width(), tr.height() / 2),
                               Qt.AlignLeft | Qt.AlignVCenter, fm_s.elidedText(when, Qt.ElideRight, int(tr.width())))
                k += 1
            # zenderkolom (zender die speelt: lichter vlak met een streepje in de themakleur)
            p.fillRect(0, y, self.NAME_W, self.ROW_H, NAME_BG)
            playing = idx == current
            if playing:
                pill = QPainterPath()
                pill.addRoundedRect(QRectF(3, y + 2, self.NAME_W - 7, self.ROW_H - 4), 10, 10)
                p.setRenderHint(QPainter.Antialiasing)
                p.fillPath(pill, QColor(T.SEL_BG))
                p.setRenderHint(QPainter.Antialiasing, False)
            x = 10
            logos = self.main.logos
            if self.main.s.get("show_logos") and ch.logo:
                ic = logos.icon(ch.logo)
                if ic:
                    pm = ic.pixmap(int(56 * self.scale), int(32 * self.scale))
                    p.drawPixmap(x, y + (self.ROW_H - pm.height()) // 2, pm)
                x += int(62 * self.scale)
            p.setFont(self.f_title)              # nummer in de themakleur, naam vet (zoals de mini-gids)
            num = f"{ch.number}"
            nw = fm_t.horizontalAdvance(num) + 8
            p.setPen(QColor(T.SEL_SUB) if playing else QColor(T.ACCENT))
            p.drawText(QRectF(x, y, nw, self.ROW_H), Qt.AlignLeft | Qt.AlignVCenter, num)
            p.setPen(QColor(T.NAME_SEL) if playing else TEXT)
            p.drawText(QRectF(x + nw, y, self.NAME_W - x - nw - 6, self.ROW_H), Qt.AlignLeft | Qt.AlignVCenter,
                       fm_t.elidedText(ch.name, Qt.ElideRight, int(self.NAME_W - x - nw - 6)))

        # tijdbalk bovenaan
        p.fillRect(0, 0, vw, self.HEAD_H, NAME_BG)
        p.setFont(self.f_sub)
        step = 1800
        t = (int(ts_l) // step) * step
        while t <= ts_r:
            x = self.x_of(t)
            if x >= self.NAME_W:
                p.setPen(BORDER)
                p.drawLine(int(x), 0, int(x), self.HEAD_H)
                p.setPen(TEXT if t % 3600 == 0 else SUB)
                lt = dt.datetime.fromtimestamp(t)
                txt = f"{dag(lt)} {lt:%H:%M}" if lt.hour == 0 and lt.minute == 0 else f"{lt:%H:%M}"
                p.drawText(QRectF(x + 4, 0, 90 * self.scale, self.HEAD_H), Qt.AlignLeft | Qt.AlignVCenter, txt)
            t += step
        p.setPen(SUB)
        p.drawText(QRectF(8, 0, self.NAME_W - 8, self.HEAD_H), Qt.AlignLeft | Qt.AlignVCenter,
                   f"{dag(dt.datetime.now(), False)} {dt.datetime.now():%d-%m}")

        # nu-lijn
        nx = self.x_of(now)
        if self.NAME_W <= nx <= vw:
            p.setPen(QPen(NOWLINE, 2))
            p.drawLine(int(nx), 0, int(nx), vh)

    # ---------------------------------------------------------- muis
    def mouseMoveEvent(self, e):
        r, k = self.prog_at(e.position().toPoint())
        hov = (r, k) if k is not None else None
        if hov != self.hover:
            self.hover = hov
            self.viewport().update()
        if hov:
            pr = self.rows[r][4][k]
            tip = (f"<b>{pr[2]}</b><br>{self.rows[r][1].name} · "
                   f"{dag(pr[0].astimezone())} {pr[0].astimezone():%H:%M}–{pr[1].astimezone():%H:%M}")
            if pr[3]:
                tip += f"<br><br>{pr[3][:500]}"
            tip += "<br><br><i>Klik om naar deze zender te gaan</i>"
            QToolTip.showText(e.globalPosition().toPoint(), f"<div style='max-width:420px'>{tip}</div>", self)
        else:
            QToolTip.hideText()
        self.viewport().setCursor(Qt.PointingHandCursor if (hov or (r is not None and e.position().x() < self.NAME_W))
                                  else Qt.ArrowCursor)

    def leaveEvent(self, e):
        self.hover = None
        self.viewport().update()

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            r, k = self.prog_at(e.position().toPoint())
            if r is not None and k is not None:
                self.context.emit(r, k, e.globalPosition().toPoint())
            return
        if e.button() != Qt.LeftButton:
            return
        r, k = self.prog_at(e.position().toPoint())
        if r is not None and k is not None:
            self.prog_clicked.emit(r, k)
        elif r is not None:
            self.clicked.emit(self.rows[r][0])
        self.viewport().update()

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:          # Ctrl+scroll = letters groter/kleiner
            self.step_scale(1 if e.angleDelta().y() > 0 else -1)
            self.scaled.emit(self.scale)
            return
        if e.modifiers() & Qt.ShiftModifier or abs(e.angleDelta().x()) > abs(e.angleDelta().y()):
            d = e.angleDelta().x() or e.angleDelta().y()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - d)
        else:
            super().wheelEvent(e)


class GuideDialog(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("TV-gids — ZoomTV")
        # Normaal venster met minimaliseren/maximaliseren/sluiten op de titelbalk
        self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint |
                            Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        T.fit_to_screen(self, 1600, 850)
        self.setObjectName("GuideDlg")
        # zelfde uitstraling als de mini-gids: donker paneel, ronde 'pillen' (wit bij aanwijzen), gedempte uitleg
        self._base_css = (
            f"#GuideDlg {{ background:{T.OSD_SOLID}; }}"
            f"#GuideDlg QPushButton {{ background:rgba(255,255,255,30); color:{T.TEXT}; border:none;"
            f" border-radius:12px; padding:6px 14px; font-weight:bold; }}"
            f"#GuideDlg QPushButton:hover, #GuideDlg QPushButton:checked {{ background:white; color:{T.SEL_TEXT}; }}"
            f"#GuideDlg QComboBox {{ font-size:12pt; font-weight:bold; padding:6px 12px; border:none;"
            f" border-radius:12px; background:rgba(255,255,255,30); color:{T.TEXT}; }}"
            f"#GuideDlg QComboBox:hover {{ background:rgba(255,255,255,48); }}"
            f"#GuideDlg QLineEdit {{ background:rgba(255,255,255,18); border:1px solid {T.LINE};"
            f" border-radius:15px; padding:5px 12px; color:{T.TEXT}; }}"
            f"#GuideDlg QLabel, #GuideDlg QCheckBox {{ background:transparent; }}")
        self.setStyleSheet(self._base_css)
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        bar = QHBoxLayout()
        self.group = QComboBox()
        self.group.setMinimumWidth(220)
        self.group.view().setStyleSheet(
            f"QListView {{ background:{T.OSD_SOLID}; color:{T.TEXT}; border:1px solid {T.LINE}; outline:0;"
            f" padding:4px; font-size:11pt; }}"
            f"QListView::item {{ padding:6px 10px; border-radius:8px; }}"
            f"QListView::item:hover {{ background:rgba(255,255,255,28); }}"
            f"QListView::item:selected {{ background:{T.SEL_BG}; color:{T.SEL_TEXT}; }}")
        self.only_epg = QCheckBox("Alleen zenders met gids")
        self.only_epg.setChecked(True)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Zoek zender…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(260)
        self.scr_btn = QPushButton("Naar ander scherm ⇄")
        self.scr_btn.setToolTip("Verplaats de gids naar je andere monitor")
        self.scr_btn.clicked.connect(self.next_screen)
        self.fs_btn = QPushButton()
        self.fs_btn.setIcon(T.micon("fs", 16))
        self.fs_btn.setCheckable(True)
        self.fs_btn.setToolTip("Gids op volledig scherm / terug naar venster (F11)")
        self.close_btn = QPushButton()
        self.close_btn.setIcon(T.micon("close", 16))
        self.close_btn.setToolTip("Gids sluiten (G)")
        self.close_btn.clicked.connect(self.hide)
        self.fs_btn.toggled.connect(self.set_fullscreen)
        srch = QPushButton()
        srch.setIcon(T.micon("search", 16))
        srch.setToolTip("Zoeken in zenders, de hele gids, films en series (Ctrl+F)")
        srch.clicked.connect(lambda: self.main.open_search())
        for b in (self.fs_btn, self.close_btn, srch):        # alleen icoon (uitleg in de tooltip)
            b.setStyleSheet("QPushButton { padding:6px 12px; }")
            b.setIconSize(QSize(18, 18))
        now_btn = QPushButton("Nu")
        now_btn.clicked.connect(lambda: self.view.scroll_to(channel_index=self.main.current))
        self.sz_dn = QPushButton("A−")
        self.sz_dn.setToolTip("Kleinere letters (Ctrl+scroll of Ctrl −)")
        self.sz_up = QPushButton("A+")
        self.sz_up.setToolTip("Grotere letters (Ctrl+scroll of Ctrl +)")
        for b in (self.sz_dn, self.sz_up):
            b.setStyleSheet("QPushButton { font-weight:bold; font-size:12pt; padding:4px 12px; }")
        self.sz_lbl = QLabel("")
        self.sz_lbl.setStyleSheet(f"color:{T.MUTED};")
        self.count = QLabel("")
        self.count.setStyleSheet(f"color:{T.MUTED};")
        hint = QLabel("Klik = kijken (⟲ = terugkijken) · Rechtsklik = opnemen / herinnering · Shift+scroll = door de tijd")
        hint.setStyleSheet(f"color:{T.MUTED};")
        # De uitleg mag de gids nooit breder maken dan het scherm: eigen regel, en hij mag afgekapt worden
        hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        hint.setMinimumWidth(0)
        self.group.setMinimumWidth(160)
        self.group.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.group.setMinimumContentsLength(14)
        self.search.setMinimumWidth(120)
        for w in (self.group, self.only_epg, self.search, srch, now_btn, self.sz_dn, self.sz_up, self.sz_lbl,
                  self.scr_btn, self.fs_btn, self.count):
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(self.close_btn)
        v.addLayout(bar)
        # dagknoppen: in één klik naar een dag (de gids loopt tot 7 dagen vooruit)
        self.days = QHBoxLayout()
        self.days.setSpacing(6)
        v.addLayout(self.days)
        v.addWidget(hint)
        self.view = GuideView(main)
        self.view.clicked.connect(self.on_click)
        self.view.context.connect(self.on_context)
        self.view.prog_clicked.connect(self.on_prog_click)
        v.addWidget(self.view, 1)
        self.sz_dn.clicked.connect(lambda: self._resize_text(-1))
        self.sz_up.clicked.connect(lambda: self._resize_text(1))
        self.view.scaled.connect(self._show_scale)
        self._show_scale(self.view.scale)

        self.group.currentIndexChanged.connect(self.rebuild)
        self.only_epg.toggled.connect(self.rebuild)
        self.search.textChanged.connect(self.rebuild)
        main.logos.loaded.connect(lambda _u: self.view.viewport().update())
        self.timer = QTimer(self)
        self.timer.setInterval(30000)
        self.timer.timeout.connect(self.view.viewport().update)
        self.timer.start()

    def _resize_text(self, d):
        self._show_scale(self.view.step_scale(d))

    def _show_scale(self, f):
        self.sz_lbl.setText(f"{f * 100:.0f}%")
        try:
            self.main.save_now()
        except Exception:
            pass

    def sync_groups(self):
        """Neemt de groepen en de huidige keuze over uit het hoofdvenster."""
        self.group.blockSignals(True)
        self.group.clear()
        for i in range(self.main.group.count()):
            raw = self.main.group.itemText(i)
            self.group.addItem(self.main.group_label(raw) if hasattr(self.main, "group_label") else raw, raw)
        self.group.setCurrentIndex(self.main.group.currentIndex())
        self.group.blockSignals(False)

    def rebuild(self):
        m = self.main
        epg = m.epg
        g, gname = self.group.currentIndex(), (self.group.currentData() or self.group.currentText())
        q = self.search.text().strip().lower()
        favs = set(m.s["favorites"])
        now = time.time()
        back = 3600
        if m.xtream and any(c.archive_days for c in m.channels):
            back = 3 * 86400        # terugkijken: gids tot 3 dagen terug
        t0 = (int(now - back) // 1800) * 1800
        t1 = now + 6 * 3600
        rows = []
        hidden = set(m.s.get("hidden_groups", []))
        in_list = None
        if g > 1 and str(gname).startswith(getattr(m, "LIST_KEY", "\x01")):
            in_list = set(m.channels_in_group(g))          # eigen zenderlijst
        for i, c in enumerate(m.channels):
            if g == 1 and c.url not in favs:
                continue
            if in_list is not None:
                if i not in in_list:
                    continue
            elif g > 1 and c.group != gname:
                continue
            if g == 0 and c.group in hidden:
                continue
            if q and q not in c.name.lower():
                continue
            progs = epg._programmes(c) if epg else []
            if not progs and c.stream_id is not None and c.stream_id in m.short_epg:
                progs = m.short_epg[c.stream_id][1]
            progs = [pr for pr in progs if pr[1].timestamp() > t0]
            if not progs and self.only_epg.isChecked():
                continue
            starts, stops, progs = clean_overlaps(progs)
            if stops:
                t1 = max(t1, min(stops[-1], now + 7 * 86400 + 6 * 3600))
            rows.append((i, c, starts, stops, progs))
        self.view.set_rows(rows, t0, t1)
        self._day_buttons(t1)
        self.count.setText(f"{len(rows)} zenders")
        if not epg:
            self.count.setText("TV-gids nog niet geladen")

    def _day_buttons(self, t1):
        """Knoppen Vandaag / Morgen / ma 7-12 ... zolang er gids is (max. 7 dagen)."""
        while self.days.count():
            it = self.days.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        lab = QLabel("Naar dag:")
        lab.setStyleSheet(f"color:{T.MUTED};")
        self.days.addWidget(lab)
        today = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        for n in range(8):
            d = today + dt.timedelta(days=n)
            if d.timestamp() >= t1:
                break
            name = "Vandaag" if n == 0 else "Morgen" if n == 1 else f"{dag(d)} {d:%d-%m}"
            b = QPushButton(name)
            b.setStyleSheet("QPushButton { padding:3px 12px; border-radius:10px; }")
            # vandaag: naar nu; andere dagen: naar 's avonds (19:00), dan staat de avond in beeld
            ts = time.time() if n == 0 else (d + dt.timedelta(hours=19)).timestamp()
            b.clicked.connect(lambda _=False, ts=ts: self.view.scroll_to(ts))
            self.days.addWidget(b)
        plan = QPushButton("Opnames plannen…")
        plan.setIcon(T.micon("rec", 16))
        plan.setToolTip("Per zender en per dag programma's aanvinken om op te nemen")
        plan.clicked.connect(lambda: self.main.open_planner())
        self.days.addStretch(1)
        self.days.addWidget(plan)

    # ---------------------------------------------------------- monitor / fullscreen
    def target_screen(self):
        screens = QGuiApplication.screens()
        name = self.main.s.get("guide_screen") or ""
        return next((sc for sc in screens if sc.name() == name), None) or self.main.screen()

    def apply_placement(self):
        scr = self.target_screen()
        fs = bool(self.main.s.get("guide_fullscreen"))
        self.fs_btn.blockSignals(True)
        self.fs_btn.setChecked(fs)
        self.fs_btn.setToolTip("Terug naar venster (F11)" if fs else "Gids op volledig scherm (F11)")
        self.fs_btn.blockSignals(False)
        self.scr_btn.setVisible(len(QGuiApplication.screens()) > 1)
        # eigen sluitknop alleen op volledig scherm; in een venster zit het kruisje al op de titelbalk
        self.close_btn.setVisible(fs)
        # Lettergrootte/knoppen eerst, dan pas plaatsen (anders klopt de maat niet bij de eerste keer)
        self.setStyleSheet(self._base_css + (
            "#GuideDlg QPushButton, #GuideDlg QLabel, #GuideDlg QComboBox, #GuideDlg QLineEdit,"
            " #GuideDlg QCheckBox { font-size: 14pt; }"
            "#GuideDlg QPushButton { padding: 6px 16px; border-radius:14px; }" if fs else ""))
        self.view.use_mode(fs)
        self.sz_lbl.setText(f"{self.view.scale * 100:.0f}%")
        self._watch_screens()
        self._place(scr, fs)
        # Windows past schermwissels (andere DPI/grootte) soms pas later toe of zet de oude maat terug:
        # even later nog eens controleren en zo nodig rechtzetten.
        self._place_gen = getattr(self, "_place_gen", 0) + 1
        gen = self._place_gen
        for ms in (120, 400):
            QTimer.singleShot(ms, lambda g=gen, sc=scr, f=fs: g == self._place_gen and self._verify_place(sc, f))

    def _watch_screens(self):
        """Verandert een scherm (andere resolutie/Hz, monitor aan/uit)? Dan de gids opnieuw passend maken."""
        if getattr(self, "_screens_hooked", None) is not None:
            return
        app = QGuiApplication.instance()
        self._screens_hooked = set()

        def hook(sc):
            if id(sc) in self._screens_hooked:
                return
            self._screens_hooked.add(id(sc))
            sc.geometryChanged.connect(lambda *_: self._screen_changed())
            sc.availableGeometryChanged.connect(lambda *_: self._screen_changed())
        for sc in QGuiApplication.screens():
            hook(sc)
        app.screenAdded.connect(lambda sc: (hook(sc), self._screen_changed()))
        app.screenRemoved.connect(lambda *_: QTimer.singleShot(300, self._screen_changed))

    def _screen_changed(self):
        if self.isVisible():
            QTimer.singleShot(500, self._refit)

    def _refit(self):
        if not self.isVisible():
            return
        if self.main.s.get("guide_fullscreen"):
            self.apply_placement()
            return
        # Venster: de eigen maat van de gebruiker houden, tenzij hij niet (meer) op het scherm past
        here = self.screen().availableGeometry()
        g = self.geometry()
        if g.width() > here.width() or g.height() > here.height() or not here.contains(g.center()):
            self.apply_placement()

    def _want_rect(self, scr, fs):
        return scr.geometry() if fs else scr.availableGeometry().adjusted(40, 40, -40, -40)

    def _place(self, scr, fs):
        was_visible = self.isVisible()
        wrong_screen = self.windowHandle() is not None and self.windowHandle().screen() is not scr
        if self.isFullScreen() or self.isMaximized():
            # Uit volledig scherm via verbergen: anders zet Windows na showNormal() de oude maat terug
            self.hide()
            self.setWindowState(Qt.WindowNoState)
        elif wrong_screen and was_visible:
            self.hide()
        if self.windowHandle() is None:
            self.winId()                     # venster aanmaken zodat we het scherm kunnen kiezen
        self.windowHandle().setScreen(scr)
        rect = self._want_rect(scr, fs)
        self.move(rect.topLeft())            # eerst naar het juiste scherm (DPI van dat scherm geldt dan)
        self.setGeometry(rect)
        if fs:
            self.showFullScreen()
        else:
            self.showNormal()
        self.raise_()

    def _verify_place(self, scr, fs):
        if not self.isVisible():
            return
        want = self._want_rect(scr, fs)
        here = self.windowHandle().screen() if self.windowHandle() else None
        got = self.geometry()
        off = (abs(got.width() - want.width()) > 24 or abs(got.height() - want.height()) > 24
               or not scr.geometry().contains(got.center()))
        if here is not scr or off:
            self._place(scr, fs)

    def next_screen(self):
        screens = QGuiApplication.screens()
        if len(screens) < 2:
            return
        cur = self.target_screen()
        i = screens.index(cur) if cur in screens else 0
        self.main.s["guide_screen"] = screens[(i + 1) % len(screens)].name()
        self.apply_placement()

    def set_fullscreen(self, on):
        self.main.s["guide_fullscreen"] = bool(on)
        self.apply_placement()

    def open_guide(self):
        self.sync_groups()
        self.rebuild()
        self.apply_placement()
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(50, lambda: self.view.scroll_to(channel_index=self.main.current))

    def on_prog_click(self, r, k):
        """Klik op een afgelopen programma met terugkijken = terugkijken; anders naar de zender."""
        idx, ch, starts, stops, progs = self.view.rows[r]
        pr = progs[k]
        if stops[k] <= time.time() and self.main.can_catchup(ch, pr):
            self.main.catchup_play(idx, pr)
        else:
            self.on_click(idx)

    def on_context(self, r, k, gpos):
        from PySide6.QtWidgets import QMenu
        idx, ch, starts, stops, progs = self.view.rows[r]
        pr = progs[k]
        m = self.main
        menu = QMenu(self)
        ic = T.micon
        T.menu_header(menu, pr[2] or "Programma", "title")
        T.menu_header(menu, f"{pr[0].astimezone():%H:%M}–{pr[1].astimezone():%H:%M}  ·  {ch.name}", "sub")
        menu.addAction(ic("play"), "Kijken (live)", lambda: self.on_click(idx))
        if m.can_catchup(ch, pr):
            menu.addAction(ic("restart"), "Vanaf het begin" if stops[k] > time.time() else "Terugkijken",
                           lambda: m.catchup_play(idx, pr))
        existing = m.rec_for_programme(ch.url, starts[k], stops[k])
        if existing:
            menu.addAction(ic("close" if existing["status"] == "gepland" else "stop"),
                           "Opname annuleren" if existing["status"] == "gepland" else "Opname stoppen",
                           lambda: (m.cancel_recording(existing), self.view.viewport().update()))
        elif stops[k] > time.time():
            menu.addAction(ic("rec"), "Opnemen", lambda: (m.plan_programme(idx, pr), self.view.viewport().update()))
        if pr[2]:
            rule = m.series_rule_for(ch.url, pr[2])
            if rule:
                menu.addAction(ic("close"), "Serie-opname stoppen (" + ("rond %02d:%02d" % divmod(rule["minute"], 60)
                               if rule.get("minute") is not None else "elk tijdstip") + ")",
                               lambda: (m.remove_series_rule(rule), self.view.viewport().update()))
            else:
                sm = menu.addMenu(ic("rec"), "Elke aflevering opnemen")
                sm.addAction(f"Alleen rond {pr[0].astimezone():%H:%M} (aanbevolen: geen nachtelijke herhalingen)",
                             lambda: (m.add_series_rule(idx, pr, True), self.view.viewport().update()))
                sm.addAction("Op elk tijdstip (ook herhalingen)",
                             lambda: (m.add_series_rule(idx, pr, False), self.view.viewport().update()))
        if starts[k] > time.time():
            menu.addAction(ic("bell"), "Herinnering weghalen" if m.find_reminder(ch.url, starts[k]) else "Herinner me",
                           lambda: (m.toggle_reminder(idx, pr), self.view.viewport().update()))
            menu.addAction(ic("clock"), "Opnemen met eigen tijden…",
                           lambda: (m.schedule_dialog(idx, starts[k] - 60 * int(m.s["pad_before"]),
                                                      stops[k] + 60 * int(m.s["pad_after"]), pr[2]),
                                    self.view.viewport().update()))
        menu.addSeparator()
        menu.addAction(ic("recs"), "Opnames en planning…", m.open_recordings)
        menu.exec(gpos)

    def on_click(self, idx):
        if idx != self.main.current:
            self.main.play(idx)

    def keyPressEvent(self, e):
        if e.modifiers() & Qt.ControlModifier and e.key() in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus, Qt.Key_0):
            if e.key() == Qt.Key_0:
                d = 1.75 if self.isFullScreen() else 1.3
                self.view.set_scale(d)
                self.main.s[self.view.scale_key] = d
                return self._show_scale(d)
            return self._resize_text(-1 if e.key() == Qt.Key_Minus else 1)
        if e.key() in (Qt.Key_F11, Qt.Key_F) and not self.search.hasFocus():
            self.fs_btn.toggle()
        elif e.key() == Qt.Key_Escape and self.isFullScreen():
            self.fs_btn.setChecked(False)
        elif e.key() == Qt.Key_Escape or (e.key() == Qt.Key_G and not self.search.hasFocus()):
            self.hide()
        else:
            super().keyPressEvent(e)

    def closeEvent(self, e):
        """Sluiten (kruisje, Alt+F4, afsluiten van ZoomTV) = echt dicht, ook vanuit volledig scherm."""
        if self.isFullScreen():
            self.showNormal()
        self.hide()
        e.accept()

    def reject(self):  # Esc via QDialog: laat keyPressEvent het afhandelen
        if self.isFullScreen():
            self.fs_btn.setChecked(False)
        else:
            self.hide()


class LiveStrip(QWidget):
    """Gidsstrook onder het beeld (Live TV, indeling 'beeld + gids'): de zenders van de gekozen groep,
    van een half uur terug tot een paar uur vooruit. Klik = kijken, rechtsklik = opnemen/herinnering."""
    HOURS_BACK, HOURS_AHEAD = 0.5, 6

    def __init__(self, main):
        super().__init__()
        from PySide6.QtWidgets import QVBoxLayout, QHBoxLayout, QLabel, QPushButton
        self.main = main
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        head = QHBoxLayout()
        self.title = QLabel("TV-GIDS")
        self.title.setObjectName("ColTitle")
        head.addWidget(self.title)
        head.addStretch(1)
        now_btn = QPushButton("Nu")
        now_btn.setToolTip("Terug naar nu en de zender die speelt")
        now_btn.clicked.connect(lambda: self.follow())
        full = QPushButton("Volledige gids")
        full.setToolTip("De hele TV-gids openen (G)")
        full.clicked.connect(main.open_guide)
        # lettergrootte van deze strook (onthouden; Ctrl+scroll in de strook kan ook)
        sz_dn, sz_up = QPushButton("A−"), QPushButton("A+")
        sz_dn.setToolTip("Kleinere letters in de gids onder het beeld")
        sz_up.setToolTip("Grotere letters in de gids onder het beeld")
        sz_dn.clicked.connect(lambda: self._size(-1))
        sz_up.clicked.connect(lambda: self._size(1))
        for b in (sz_dn, sz_up):
            b.setStyleSheet("QPushButton { font-weight:bold; padding:4px 10px; }")
        for b in (sz_dn, sz_up, now_btn, full):
            b.setCursor(Qt.PointingHandCursor)
            head.addWidget(b)
        v.addLayout(head)
        self.view = GuideView(main)
        self.view.scale_key = "strip_scale"
        self.view.set_scale(float(main.s.get("strip_scale") or 1.15), keep_time=False)
        self.view.clicked.connect(lambda r: self.on_click(self.view.rows[r][0]) if r < len(self.view.rows) else None)
        self.view.prog_clicked.connect(self.on_prog_click)
        self.view.context.connect(self.on_context)
        v.addWidget(self.view, 1)
        self._sig = None
        self.timer = QTimer(self)
        self.timer.setInterval(60000)
        self.timer.timeout.connect(lambda: self.isVisible() and self.view.viewport().update())
        self.timer.start()

    def _size(self, d):
        self.view.step_scale(d)
        try:
            self.main.save_now()
        except Exception:
            pass

    # dezelfde acties als in de grote gids
    on_prog_click = GuideDialog.on_prog_click
    on_context = GuideDialog.on_context
    on_click = GuideDialog.on_click

    def refresh(self, follow=False):
        m = self.main
        if not self.isVisible() and not follow:
            self._sig = None                      # bij tonen opnieuw opbouwen
            return
        try:
            idx = m.visible_indices()
        except Exception:
            idx = []
        now = time.time()
        t0 = (int(now - self.HOURS_BACK * 3600) // 1800) * 1800
        t1 = now + self.HOURS_AHEAD * 3600
        epg = m.epg
        rows = []
        for i in idx[:400]:
            c = m.channels[i]
            progs = epg._programmes(c) if epg else []
            if not progs and c.stream_id is not None and c.stream_id in getattr(m, "short_epg", {}):
                progs = m.short_epg[c.stream_id][1]
            progs = [pr for pr in progs if pr[1].timestamp() > t0 and pr[0].timestamp() < t1]
            if not progs:
                continue
            starts, stops, progs = clean_overlaps(progs)
            rows.append((i, c, starts, stops, progs))
        g = m.group.currentIndex()
        gname = m.group_label(m.group.itemText(g)) if g > 0 else "Alle zenders"
        self.title.setText(f"TV-GIDS  ·  {gname.upper()}" if rows else
                           ("TV-GIDS  ·  nog geen programma-informatie" if epg is None else
                            f"TV-GIDS  ·  {gname.upper()}  ·  geen programma-informatie"))
        sig = (tuple(r[0] for r in rows), id(epg), t0)
        if sig != self._sig:
            self._sig = sig
            self.view.set_rows(rows, t0, t1)
            QTimer.singleShot(0, self.follow)
        elif follow:
            self.follow()
        self.view.viewport().update()

    def follow(self):
        """Naar nu, en de zender die speelt in het midden (netjes op een hele rij)."""
        v, m = self.view, self.main
        v.scroll_to()
        r = next((k for k, row in enumerate(v.rows) if row[0] == m.current), None)
        if r is not None:
            vis = max(1, (v.viewport().height() - v.HEAD_H) // v.ROW_H)
            v.verticalScrollBar().setValue(max(0, r - (vis - 1) // 2) * v.ROW_H)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, lambda: self.refresh(follow=True))

