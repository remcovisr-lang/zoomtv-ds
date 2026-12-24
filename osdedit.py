"""ZoomTV - indeling aanpassen met de muis.

- LayoutEditor: laag over het beeld (volledig beeld). Alle OSD-onderdelen staan in beeld met een
  stippelkader: slepen = verplaatsen, hoekje rechtsonder = groter/kleiner, randje rechts = breder/smaller.
- BarButtonsDialog: knoppen van de bedieningsbalk aan/uit zetten en in een andere volgorde slepen.
"""
from PySide6.QtCore import Qt, QRect, QRectF, QPoint
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QCursor
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QDialogButtonBox, QAbstractItemView, QFrame)

import ui_theme as T
from osd import OsdWindow
from controls import BAR_ITEMS, BAR_DEFAULT, SPACERS, BAR_ICONS, BAR_HIDDEN_DEFAULT
import icons

HANDLE = 22


class LayoutEditor(OsdWindow):
    USE_OSD_OPACITY = False
    def __init__(self, main):
        super().__init__(main, interactive=True)
        self.setMouseTracking(True)
        self.drag = None            # (soort, element, startpunt, startwaarden)
        self.hover = None
        bar = QFrame(self)
        bar.setObjectName("EdBar")
        vb = QVBoxLayout(bar)
        vb.setContentsMargins(16, 12, 16, 12)
        vb.setSpacing(8)
        title = QLabel("Indeling aanpassen")
        title.setObjectName("EdTitle")
        vb.addWidget(title)
        tip = QLabel("• Sleep een kader om het te verplaatsen\n• Blauw hoekje: groter / kleiner\n"
                     "• Blauw randje: breder / smaller\n• Dubbelklik op een kader: terug naar standaard\n"
                     "• Dit venster kun je ook verslepen")
        vb.addWidget(tip)
        h = QHBoxLayout()
        h.setSpacing(8)
        vb.addLayout(h)
        for txt, fn in (("Knoppen in de balk…", self._buttons), ("Alles standaard", self._reset),
                        ("✓  Klaar", self.finish)):
            b = QPushButton(txt)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            if txt.startswith("✓"):
                b.setObjectName("EdDone")
            h.addWidget(b)
        self.toolbar = bar
        self.setStyleSheet(f"""
            #EdBar {{ background:rgb(8,18,28); border:2px solid {T.ACCENT}; border-radius:12px; }}
            QLabel {{ color:white; font-size:11pt; background:transparent; }}
            QPushButton {{ background:rgba(255,255,255,24); color:white; border:none; border-radius:8px;
                           padding:7px 14px; font-size:11pt; }}
            QPushButton:hover {{ background:{T.ACCENT2}; }}
            #EdDone {{ background:{T.ACCENT}; font-weight:bold; }}
            #EdTitle {{ font-size:13pt; font-weight:bold; }}
        """)

    # ------------------------------------------------------------------ elementen
    def elements(self):
        m = self.main
        return [w for w in (m.ctl, m.banner, m.vol_osd, m.status_osd, m.mini) if w.isVisible()]

    def _rect(self, w):
        g = w.geometry()
        return QRect(self.mapFromGlobal(g.topLeft()), g.size())

    def place(self):
        self.setGeometry(self.vrect())
        self.toolbar.adjustSize()
        tb = self.toolbar
        # rechts van het midden: daar staat standaard niets (mini-gids links, volume/status boven, balk onder)
        tb.move(int(self.width() * 0.62 - tb.width() / 2), int(self.height() * 0.30))
        tb.installEventFilter(self)

    def eventFilter(self, obj, e):
        """Werkbalk zelf verslepen (pak hem bij de tekst)."""
        from PySide6.QtCore import QEvent
        if obj is self.toolbar:
            if e.type() == QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
                self._tb_drag = e.globalPosition().toPoint() - self.toolbar.pos()
                return True
            if e.type() == QEvent.MouseMove and getattr(self, "_tb_drag", None) is not None:
                p = e.globalPosition().toPoint() - self._tb_drag
                p.setX(max(0, min(p.x(), self.width() - self.toolbar.width())))
                p.setY(max(0, min(p.y(), self.height() - self.toolbar.height())))
                self.toolbar.move(p)
                return True
            if e.type() == QEvent.MouseButtonRelease:
                self._tb_drag = None
        return False

    def start(self):
        m = self.main
        m.osd_edit = True
        m.ctl.show_bar()
        m.banner.show_channel(0)
        m.vol_osd.pop(0)
        m.status_osd.refresh()
        m.status_osd.pop(0)
        m.mini.open()
        m.mini.pop(0)
        self.place()
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.update()

    def finish(self):
        m = self.main
        m.osd_edit = False
        self.hide()
        m.hide_osds()
        m.save_now()
        m.osd("Indeling opgeslagen", 1500)

    def _reset(self):
        m = self.main
        m.s["osd_layout"] = {}
        for w in (m.ctl, m.banner, m.vol_osd, m.status_osd, m.mini):
            w.place()
        self.update()

    def _buttons(self):
        d = BarButtonsDialog(self.main, self)
        if d.exec() == QDialog.Accepted:
            self.main.ctl.apply_order()
            self.main.ctl.refresh()
            self.main.ctl.place()
            self.raise_()
            self.update()

    # ------------------------------------------------------------------ tekenen
    def _paint(self, p):
        p.fillRect(self.rect(), QColor(0, 0, 0, 70))
        f = QFont(self.main.font())
        f.setPointSizeF(11)
        f.setBold(True)
        p.setFont(f)
        for w in self.elements():
            r = self._rect(w)
            hot = self.hover is not None and self.hover[1] is w
            p.setPen(QPen(QColor(T.ACCENT) if hot else QColor("white"), 2, Qt.DashLine))
            p.setBrush(QColor(47, 111, 222, 40) if hot else Qt.NoBrush)
            p.drawRect(r.adjusted(1, 1, -2, -2))
            lab = QRect(r.x() + 6, r.y() - 26 if r.y() - 26 > 0 else r.y() + 4, 260, 22)
            p.fillRect(QRect(lab.x(), lab.y(), p.fontMetrics().horizontalAdvance(w.LAYOUT_LABEL) + 16, 22),
                       QColor(T.ACCENT))
            p.setPen(QColor("white"))
            p.drawText(lab.adjusted(8, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, w.LAYOUT_LABEL)
            # hoekje rechtsonder: groter/kleiner
            hr = self._corner(r)
            p.fillRect(hr, QColor(T.ACCENT))
            p.drawText(hr, Qt.AlignCenter, self._corner_glyph(r))
            # randje rechts: breder/smaller
            if self._can_width(w):
                er = self._edge(r)
                p.fillRect(er, QColor(T.ACCENT))

    def _sides(self, r):
        """Grepen altijd aan de kant van het midden van het beeld (rand van het scherm = niet bereikbaar)."""
        c = self.rect().center()
        return (r.center().x() <= c.x()), (r.center().y() <= c.y())    # rechts?, onder?

    def _corner(self, r):
        right, below = self._sides(r)
        x = r.right() - HANDLE + 1 if right else r.left()
        y = r.bottom() - HANDLE + 1 if below else r.top()
        return QRect(x, y, HANDLE, HANDLE)

    def _corner_glyph(self, r):
        right, below = self._sides(r)
        return {(True, True): "◢", (False, True): "◣", (True, False): "◥", (False, False): "◤"}[(right, below)]

    def _edge(self, r):
        right, _ = self._sides(r)
        return QRect(r.right() - 7 if right else r.left(), r.center().y() - 22, 8, 44)

    def _can_width(self, w):
        m = self.main
        return w in (m.ctl, m.banner, m.mini)

    # ------------------------------------------------------------------ muis
    def _hit(self, pos):
        for w in reversed(self.elements()):
            r = self._rect(w)
            if self._corner(r).adjusted(-4, -4, 4, 4).contains(pos):
                return "scale", w
            if self._can_width(w) and self._edge(r).adjusted(-6, -6, 6, 6).contains(pos):
                return "width", w
            if r.contains(pos):
                return "move", w
        return None

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            return self.finish()
        if e.button() != Qt.LeftButton:
            return
        pos = e.position().toPoint()
        hit = self._hit(pos)
        if not hit:
            return
        kind, w = hit
        lay = w.user_lay()
        vr = self.vrect()
        self.drag = (kind, w, pos, dict(lay), w.geometry(), vr)

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        if not self.drag:
            hit = self._hit(pos)
            if hit != self.hover:
                self.hover = hit
                self.update()
            cur = {"scale": Qt.SizeFDiagCursor, "width": Qt.SizeHorCursor, "move": Qt.SizeAllCursor}
            self.setCursor(cur.get(hit[0], Qt.ArrowCursor) if hit else Qt.ArrowCursor)
            return
        kind, w, p0, lay0, g0, vr = self.drag
        d = pos - p0
        sx = 1 if self._sides(self._rect(w))[0] else -1        # grepen links: naar links slepen = groter
        if kind == "move":
            w.set_user_lay(dx=lay0.get("dx", 0) + d.x() / vr.width(), dy=lay0.get("dy", 0) + d.y() / vr.height())
        elif kind == "scale":
            f = max(0.4, min(3.0, lay0.get("s", 1.0) * (g0.width() + sx * d.x()) / max(60, g0.width())))
            w.set_user_lay(s=round(f, 3))
        elif kind == "width":
            nw = max(200, min(vr.width(), g0.width() + 2 * sx * d.x()))   # vanuit het midden breder
            w.set_user_lay(w=nw / vr.width())
        w.place()
        self.update()

    def mouseReleaseEvent(self, e):
        self.drag = None
        self.update()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter):
            self.finish()

    def mouseDoubleClickEvent(self, e):
        """Dubbelklik op een kader = dat onderdeel terug naar standaard."""
        hit = self._hit(e.position().toPoint())
        if hit:
            lay = self.main.s.setdefault("osd_layout", {})
            lay.pop(hit[1].LAYOUT_KEY, None)
            hit[1].place()
            self.update()


class BarButtonsDialog(QDialog):
    """Knoppen van de bedieningsbalk: vinkje = tonen, slepen = volgorde."""

    def __init__(self, main, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.setWindowTitle("Knoppen in de bedieningsbalk")
        self.setMinimumSize(420, 360)
        T.fit_to_screen(self, 460, 640)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Vinkje = knop tonen. Sleep een regel omhoog of omlaag voor een andere volgorde.\n"
                           "\"⟷ Rek\" duwt alles wat erna komt naar rechts; \"— ruimte —\" is een klein gat."))
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setDefaultDropAction(Qt.MoveAction)
        self.list.setStyleSheet("QListWidget::item { padding:6px; }")
        v.addWidget(self.list, 1)
        row = QHBoxLayout()
        up = QPushButton("▲ Omhoog")
        dn = QPushButton("▼ Omlaag")
        rs = QPushButton("Standaard")
        up.clicked.connect(lambda: self._move(-1))
        dn.clicked.connect(lambda: self._move(1))
        rs.clicked.connect(lambda: self._fill(BAR_DEFAULT, list(BAR_HIDDEN_DEFAULT)))
        for b in (up, dn, rs):
            row.addWidget(b)
        v.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Opslaan")
        bb.button(QDialogButtonBox.Cancel).setText("Annuleren")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._fill(main.ctl.order(), main.s.get("bar_hidden") or [])

    def _fill(self, order, hidden):
        names = dict(BAR_ITEMS)
        self.list.clear()
        for k in order:
            if k in SPACERS:
                label = "⟷  Rek (duwt de rest naar rechts)" if k == "stretch" else "—  ruimte  —"
            else:
                label = names.get(k, k)
            it = QListWidgetItem(label)
            if k not in SPACERS:
                it.setIcon(icons.icon(BAR_ICONS.get(k, k), T.TEXT, 20))
            it.setData(Qt.UserRole, k)
            if k not in SPACERS:
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Unchecked if k in hidden else Qt.Checked)
            else:
                it.setForeground(QColor(T.MUTED))
            self.list.addItem(it)

    def _move(self, d):
        r = self.list.currentRow()
        if r < 0 or not (0 <= r + d < self.list.count()):
            return
        it = self.list.takeItem(r)
        self.list.insertItem(r + d, it)
        self.list.setCurrentRow(r + d)

    def _save(self):
        order, hidden = [], []
        for i in range(self.list.count()):
            it = self.list.item(i)
            k = it.data(Qt.UserRole)
            order.append(k)
            if k not in SPACERS and it.checkState() != Qt.Checked:
                hidden.append(k)
        if "quit" in hidden and "fs" in hidden:
            hidden.remove("quit")             # altijd een uitweg in volledig beeld
        self.main.s["bar_order"] = order
        self.main.s["bar_hidden"] = hidden
        for k, w in self.main.ctl.items_map.items():
            if k not in hidden:
                w.setVisible(True)
        self.main.save_now()
        self.accept()
