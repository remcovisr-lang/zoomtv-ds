"""ZoomTV - startscherm: compacte tegels, 'Straks', 'Sport en events', 'Favorieten · nu op tv', 'Laatst gekeken' en 'Verder kijken'."""
import datetime as dt
import time

from PySide6.QtCore import Qt, QSize, QRect, QRectF, QTimer, QPoint, QPointF, QEvent, QObject
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QFrame, QListWidget,
                               QListWidgetItem, QListView, QScrollArea, QStyledItemDelegate, QStyle, QAbstractItemView)

import icons
import ui_theme as T
from iptv_core import event_label

CARD = QSize(268, 92)          # zender-kaartje (logo, naam, wat er nu op is, voortgang)
POSTER_CARD = QSize(300, 104)  # 'verder kijken': poster + titel + voortgang


class Tile(QFrame):
    def __init__(self, icon, title, on_click):
        super().__init__()
        self.setObjectName("Tile")
        self.setCursor(Qt.PointingHandCursor)
        self.on_click = on_click
        # compact: pictogram links, titel met één regel uitleg ernaast (de zijbalk heeft dezelfde onderdelen;
        # de tegels laten vooral zien wát er is: aantallen, opnames, ...)
        h = QHBoxLayout(self)
        h.setContentsMargins(16, 12, 16, 12)
        h.setSpacing(14)
        self.icon = QLabel()
        self.icon.setObjectName("TileIcon")
        self.icon.setPixmap(T.ui_qicon(icon, 30).pixmap(34, 34))
        h.addWidget(self.icon, 0, Qt.AlignVCenter)
        tv = QVBoxLayout()
        tv.setSpacing(1)
        self.title = QLabel(title)
        self.title.setObjectName("TileTitle")
        self.sub = QLabel("")
        self.sub.setObjectName("TileSub")
        tv.addWidget(self.title)
        tv.addWidget(self.sub)
        h.addLayout(tv, 1)
        self.setMinimumHeight(72)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.on_click()


def _card_path(r, radius=12):
    path = QPainterPath()
    path.addRoundedRect(QRectF(r), radius, radius)
    return path


class NowCardDelegate(QStyledItemDelegate):
    """Zender als kaartje: logo, naam, wat er nu op is en hoe ver het programma al is.
    closable=True: klein kruisje rechtsboven (Laatst gekeken: weghalen uit de lijst)."""

    def __init__(self, main, parent, closable=False):
        super().__init__(parent)
        self.main = main
        self.closable = closable
        self.mouse = QPoint(-1, -1)
        self.f_name = QFont()
        self.f_name.setPointSizeF(10.5)
        self.f_name.setBold(True)
        self.f_now = QFont()
        self.f_now.setPointSizeF(9.5)
        self.f_time = QFont()
        self.f_time.setPointSizeF(8.5)

    def sizeHint(self, opt, index):
        return CARD

    def paint(self, p, opt, index):
        m = self.main
        i = index.data(Qt.UserRole)
        if i is None or i >= len(m.channels):
            return
        c = m.channels[i]
        r = opt.rect.adjusted(5, 5, -5, -5)
        hov = bool(opt.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.fillPath(_card_path(r), QColor(255, 255, 255, 32 if hov else 14))
        if hov:
            p.setPen(QPen(QColor(255, 255, 255, 200), 1.5))
            p.drawPath(_card_path(QRectF(r).adjusted(0.75, 0.75, -0.75, -0.75)))
        logo = QRect(r.left() + 10, r.top() + 10, 56, 32)
        ic = (m.logos.icons.get(c.logo) or m.logos.icon(c.logo)) if c.logo and m.s.get("show_logos") else None
        if ic is not None:
            ic.paint(p, logo, Qt.AlignCenter)
        else:
            p.fillPath(_card_path(logo, 6), QColor(255, 255, 255, 20))
            p.setFont(self.f_time)
            p.setPen(QColor(T.MUTED))
            p.drawText(logo, Qt.AlignCenter, str(c.number))
        tx, tw = logo.right() + 12, r.right() - logo.right() - (46 if self.closable else 22)
        if self.closable:
            cr = PosterCardDelegate.close_rect(opt.rect)
            on_x = hov and cr.contains(self.mouse)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 80, 80, 230) if on_x else QColor(255, 255, 255, 60 if hov else 26))
            p.drawEllipse(cr)
            p.drawPixmap(QRect(cr.center().x() - 6, cr.center().y() - 6, 12, 12),
                         icons.cached_pixmap("close", "#ffffff", 12))
        p.setFont(self.f_name)
        p.setPen(QColor("white"))
        p.drawText(QRect(tx, r.top() + 7, tw, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(self.f_name).elidedText(c.name, Qt.ElideRight, tw))
        cur = m.now_next(c, fetch=False)[0]
        p.setFont(self.f_now)
        ev = "" if cur else event_label(getattr(c, "event_ts", 0))
        p.setPen(QColor(T.ACCENT) if ev and not ev.startswith("afgelopen") else QColor(T.SUBTLE))
        now_txt = (cur[2] or "") if cur else (ev or "Geen programma-informatie")
        p.drawText(QRect(tx, r.top() + 27, tw, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(self.f_now).elidedText(now_txt, Qt.ElideRight, tw))
        if not cur and ev and c.group:
            p.setFont(self.f_time)
            p.setPen(QColor(T.MUTED))
            p.drawText(QRect(r.left() + 10, r.bottom() - 30, r.width() - 20, 16), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetrics(self.f_time).elidedText(m.group_label(c.group) if hasattr(m, "group_label")
                                                            else c.group, Qt.ElideRight, r.width() - 20))
        if cur:
            st, en = cur[0].timestamp(), cur[1].timestamp()
            frac = max(0.0, min(1.0, (time.time() - st) / max(1.0, en - st)))
            p.setFont(self.f_time)
            p.setPen(QColor(T.MUTED))
            p.drawText(QRect(r.left() + 10, r.bottom() - 30, r.width() - 20, 16), Qt.AlignLeft | Qt.AlignVCenter,
                       f"{cur[0].astimezone():%H:%M}–{cur[1].astimezone():%H:%M}")
            left = int((en - time.time()) // 60)
            p.drawText(QRect(r.left() + 10, r.bottom() - 30, r.width() - 20, 16), Qt.AlignRight | Qt.AlignVCenter,
                       f"nog {left} min" if left >= 1 else "bijna afgelopen")
            bar = QRectF(r.left() + 10, r.bottom() - 11, r.width() - 20, 3)
            p.fillRect(bar, QColor(255, 255, 255, 45))
            p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * frac, 3), QColor("white"))
        p.restore()


class AgendaDelegate(QStyledItemDelegate):
    """'Straks': herinnering of geplande opname als kaartje - tijd groot, titel, zender."""

    def __init__(self, parent):
        super().__init__(parent)
        self.f_time = QFont()
        self.f_time.setPointSizeF(15)
        self.f_time.setBold(True)
        self.f_title = QFont()
        self.f_title.setPointSizeF(10.5)
        self.f_title.setBold(True)
        self.f_sub = QFont()
        self.f_sub.setPointSizeF(9)

    def sizeHint(self, opt, index):
        return CARD

    def paint(self, p, opt, index):
        d = index.data(Qt.UserRole + 1) or {}
        r = opt.rect.adjusted(5, 5, -5, -5)
        hov = bool(opt.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.fillPath(_card_path(r), QColor(255, 255, 255, 32 if hov else 14))
        if hov:
            p.setPen(QPen(QColor(255, 255, 255, 200), 1.5))
            p.drawPath(_card_path(QRectF(r).adjusted(0.75, 0.75, -0.75, -0.75)))
        rec = d.get("kind") == "rec"
        ic = 16
        p.drawPixmap(QRect(r.left() + 12, r.top() + 12, ic, ic),
                     icons.cached_pixmap("rec" if rec else "bell", "#ff6b75" if rec else T.ACCENT, ic))
        t = dt.datetime.fromtimestamp(d.get("start", 0))
        days = (t.date() - dt.date.today()).days
        when = f"{t:%H:%M}" if days == 0 else ("morgen " + f"{t:%H:%M}" if days == 1 else f"{t:%d-%m %H:%M}")
        p.setFont(self.f_time)
        p.setPen(QColor("white"))
        p.drawText(QRect(r.left() + 36, r.top() + 4, r.width() - 46, 30), Qt.AlignLeft | Qt.AlignVCenter, when)
        tw = r.width() - 22
        p.setFont(self.f_title)
        p.drawText(QRect(r.left() + 12, r.top() + 36, tw, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(self.f_title).elidedText(d.get("title") or "?", Qt.ElideRight, tw))
        p.setFont(self.f_sub)
        p.setPen(QColor(T.MUTED))
        sub = ("Opname" if rec else "Herinnering") + "  ·  " + (d.get("channel_name") or "")
        p.drawText(QRect(r.left() + 12, r.top() + 58, tw, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(self.f_sub).elidedText(sub, Qt.ElideRight, tw))
        p.restore()


def _tidy_resume_title(title):
    """Oudere 'verder kijken'-titels: 'Serie – S1E03 Serie - S01E03 - Titel' -> 'Serie – S1E03 · Titel'."""
    import re
    m = re.match(r"^(.*?) – (S\d+E\d+)\s+(?!·)(.+)$", title or "")
    if not m:
        return title or ""
    from vod import clean_ep_title
    rest = clean_ep_title(m.group(1), m.group(3))
    return f"{m.group(1)} – {m.group(2)}" + (f" · {rest}" if rest else "")


class PosterCardDelegate(QStyledItemDelegate):
    """'Verder kijken': kaartje met poster, titel, hoeveel er nog over is en een voortgangsbalkje."""

    def __init__(self, main, parent):
        super().__init__(parent)
        self.main = main
        self.f_title = QFont()
        self.f_title.setPointSizeF(10)
        self.f_title.setBold(True)
        self.f_sub = QFont()
        self.f_sub.setPointSizeF(8.5)

    def sizeHint(self, opt, index):
        return POSTER_CARD

    @staticmethod
    def close_rect(rect):
        """Klein kruisje rechtsboven op het kaartje: uit Verder kijken halen."""
        r = rect.adjusted(5, 5, -5, -5)
        return QRect(r.right() - 28, r.top() + 6, 22, 22)

    def paint(self, p, opt, index):
        m = self.main
        v = index.data(Qt.UserRole + 1) or {}
        r = opt.rect.adjusted(5, 5, -5, -5)
        hov = bool(opt.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillPath(_card_path(r), QColor(255, 255, 255, 32 if hov else 14))
        if hov:
            p.setPen(QPen(QColor(255, 255, 255, 200), 1.5))
            p.drawPath(_card_path(QRectF(r).adjusted(0.75, 0.75, -0.75, -0.75)))
        ph = r.height() - 16
        poster = QRect(r.left() + 8, r.top() + 8, int(ph / 1.5), ph)
        ic = m.posters.icon(v.get("poster")) or m.posters.placeholder
        p.setClipPath(_card_path(poster, 6))
        p.drawPixmap(poster, ic.pixmap(QSize(150, 225)))
        p.setClipping(False)
        if hov:
            s = 30
            p.fillPath(_card_path(QRect(poster.center().x() - s // 2, poster.center().y() - s // 2, s, s), s / 2),
                       QColor(0, 0, 0, 160))
            p.drawPixmap(QRect(poster.center().x() - 9, poster.center().y() - 9, 18, 18),
                         icons.cached_pixmap("play", "#ffffff", 18))
        tx, tw = poster.right() + 12, r.right() - poster.right() - 46     # ruimte voor het kruisje
        cr = self.close_rect(opt.rect)
        on_x = hov and cr.contains(getattr(self, "mouse", QPoint(-1, -1)))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 80, 80, 230) if on_x else QColor(255, 255, 255, 60 if hov else 26))
        p.drawEllipse(cr)
        p.drawPixmap(QRect(cr.center().x() - 6, cr.center().y() - 6, 12, 12),
                     icons.cached_pixmap("close", "#ffffff", 12))
        p.setFont(self.f_title)
        p.setPen(QColor("white"))
        p.drawText(QRect(tx, r.top() + 6, tw, 44), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                   QFontMetrics(self.f_title).elidedText(_tidy_resume_title(v.get("title", "")), Qt.ElideRight,
                                                        tw * 2 - 20))
        pct = v.get("pos", 0) / v["dur"] if v.get("dur") else 0
        left = max(0, int((v.get("dur", 0) - v.get("pos", 0)) // 60))
        p.setFont(self.f_sub)
        p.setPen(QColor(T.MUTED))
        kind = {"movie": "Film", "series": "Serie", "catchup": "Terugkijken"}.get(v.get("kind"), "")
        p.drawText(QRect(tx, r.bottom() - 30, tw, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   "  ·  ".join(x for x in (kind, f"nog {left} min" if left else "") if x))
        bar = QRectF(tx, r.bottom() - 11, tw, 3)
        p.fillRect(bar, QColor(255, 255, 255, 45))
        p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * max(0.0, min(1.0, pct)), 3), QColor(T.ACCENT))
        p.restore()


class _CloseClick(QObject):
    """Klik op het kruisje van een kaartje = weghalen (en niet afspelen). Houdt ook de muispositie bij
    zodat het kruisje rood kan oplichten."""

    def __init__(self, lw, rect_of, on_close, enabled=lambda: True):
        super().__init__(lw)
        self.lw, self.rect_of, self.on_close, self.enabled = lw, rect_of, on_close, enabled
        lw.viewport().installEventFilter(self)

    def eventFilter(self, obj, e):
        t = e.type()
        if t == QEvent.MouseMove:
            d = self.lw.itemDelegate()
            d.mouse = e.position().toPoint()
            self.lw.viewport().update()
        elif t in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick) \
                and e.button() == Qt.LeftButton and self.enabled():
            pos = e.position().toPoint()
            it = self.lw.itemAt(pos)
            if it is not None and self.rect_of(self.lw.visualItemRect(it)).contains(pos):
                if t == QEvent.MouseButtonRelease:
                    self.on_close(it)
                return True                          # niet ook nog afspelen
        return False


def _row_list(main, height, grid, delegate):
    lw = QListWidget()
    lw.setViewMode(QListView.IconMode)
    lw.setFlow(QListView.LeftToRight)
    lw.setWrapping(False)
    lw.setGridSize(grid)
    lw.setFixedHeight(height)
    lw.setMovement(QListView.Static)
    lw.setSelectionMode(QAbstractItemView.NoSelection)
    lw.setFocusPolicy(Qt.NoFocus)
    lw.setMouseTracking(True)
    lw.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    lw.horizontalScrollBar().setSingleStep(40)
    lw.setItemDelegate(delegate)
    lw.setStyleSheet("QListWidget { background:transparent; padding:0; }")
    lw.setCursor(Qt.PointingHandCursor)
    lw.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)     # bladeren met de pijlen (zoals Netflix)
    lw._scroller = _RowScroller(lw)
    return lw


class _ArrowButton(QWidget):
    """Ronde knop met een getekende pijl precies in het midden (een tekstteken als '›' staat nooit
    helemaal in het midden van een rondje)."""
    from PySide6.QtCore import Signal as _Signal
    clicked = _Signal(bool)

    def __init__(self, parent, side):
        super().__init__(parent)
        self.side = side
        self.hover = False
        self.setFixedSize(44, 44)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)

    def enterEvent(self, e):
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(False)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(255, 255, 255, 90), 1))
        p.setBrush(QColor("white") if self.hover else QColor(10, 12, 24, 210))
        p.drawEllipse(r)
        c = r.center()
        w, h = r.width() * 0.13, r.height() * 0.24        # halve breedte en halve hoogte van de pijl
        dx = w * 0.35                                     # optisch midden: punt iets naar de pijlrichting
        if self.side == "right":
            pts = [QPointF(c.x() - w + dx, c.y() - h), QPointF(c.x() + w + dx, c.y()), QPointF(c.x() - w + dx, c.y() + h)]
        else:
            pts = [QPointF(c.x() + w - dx, c.y() - h), QPointF(c.x() - w - dx, c.y()), QPointF(c.x() + w - dx, c.y() + h)]
        pen = QPen(QColor("#101322") if self.hover else QColor("white"), 3.2)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(pts)
        p.end()


class _RowScroller(QObject):
    """Netflix-achtig bladeren door een rij kaartjes: ronde pijlen links/rechts (verschijnen als de muis
    boven de rij is en er meer is), een klik schuift soepel een 'pagina' op. Shift+scrollwiel en
    horizontaal scrollen (touchpad) werken ook; gewoon scrollen blijft de pagina op en neer bewegen."""

    def __init__(self, lw):
        super().__init__(lw)
        from PySide6.QtCore import QPropertyAnimation, QEasingCurve
        self.lw = lw
        self.bar = lw.horizontalScrollBar()
        self.anim = QPropertyAnimation(self.bar, b"value", self)
        self.anim.setDuration(380)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.btns = {}
        for side in ("left", "right"):
            b = _ArrowButton(lw, side)
            b.setToolTip("Vorige" if side == "left" else "Meer")
            b.clicked.connect(lambda _=False, d=(-1 if side == "left" else 1): self.page(d))
            b.hide()
            self.btns[side] = b
        lw.installEventFilter(self)
        lw.viewport().installEventFilter(self)
        self.bar.valueChanged.connect(lambda _v: self.update_buttons())
        self.bar.rangeChanged.connect(lambda *_: self.update_buttons())

    def page(self, d):
        step = max(200, int(self.lw.viewport().width() * 0.85))
        g = self.lw.gridSize().width() or 1
        from PySide6.QtCore import QAbstractAnimation
        running = self.anim.state() == QAbstractAnimation.Running and self.anim.endValue() is not None
        start = self.anim.endValue() if running else self.bar.value()
        target = max(0, min(self.bar.maximum(), int(start) + d * step))
        if d > 0 and target < self.bar.maximum():
            target = (target // g) * g             # netjes op een kaartje laten beginnen
        self.anim.stop()
        self.anim.setStartValue(self.bar.value())
        self.anim.setEndValue(target)
        self.anim.start()

    def update_buttons(self):
        lw = self.lw
        inside = lw.underMouse() or lw.viewport().underMouse() or any(b.underMouse() for b in self.btns.values())
        h = lw.height()
        y = max(0, (h - 44) // 2 - 6)
        self.btns["left"].move(6, y)
        self.btns["right"].move(lw.width() - 50, y)
        self.btns["left"].setVisible(inside and self.bar.value() > 0)
        self.btns["right"].setVisible(inside and self.bar.value() < self.bar.maximum())
        for b in self.btns.values():
            b.raise_()

    def eventFilter(self, obj, e):
        t = e.type()
        if t in (QEvent.Enter, QEvent.Leave, QEvent.Resize, QEvent.Show):
            QTimer.singleShot(0, self.update_buttons)
        elif t == QEvent.Wheel and obj is self.lw.viewport():
            dx, dy = e.angleDelta().x(), e.angleDelta().y()
            if dx or (e.modifiers() & Qt.ShiftModifier):
                d = dx or dy
                self.bar.setValue(self.bar.value() - int(d * 1.5))
                return True
            # gewoon scrollen: de hele pagina schuift op en neer (doorgeven aan het startscherm)
            w = self.lw.parentWidget()
            while w is not None and not isinstance(w, QScrollArea):
                w = w.parentWidget()
            if w is not None:
                from PySide6.QtWidgets import QApplication
                QApplication.sendEvent(w.verticalScrollBar(), e)
            return True
        return False


class HomePage(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()                     # kleine vensters: dan scrollt het startscherm
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        v = QVBoxLayout(body)
        v.setContentsMargins(36, 20, 36, 24)
        v.setSpacing(10)
        greet = QHBoxLayout()
        self.hello = QLabel("")
        self.hello.setStyleSheet("font-size:22pt; font-weight:bold; color:white;")
        self.subhello = QLabel("")
        self.subhello.setObjectName("Muted")
        gv = QVBoxLayout()
        gv.addWidget(self.hello)
        gv.addWidget(self.subhello)
        greet.addLayout(gv)
        greet.addStretch(1)
        v.addLayout(greet)

        grid = QGridLayout()
        grid.setSpacing(16)
        m = main
        self.t_live = Tile("tv", "Live TV", lambda: m.go("live"))
        self.t_movies = Tile("film", "Films", lambda: m.go("movies"))
        self.t_series = Tile("series", "Series", lambda: m.go("series"))
        self.t_guide = Tile("guide", "TV-gids", m.open_guide)
        self.t_recs = Tile("rec", "Opnames", lambda: m.go("recs"))
        self.t_search = Tile("search", "Zoeken", lambda: m.open_search())
        # Eén rustige rij van zes gelijke tegels: voorheen rekten de tegels uit tot het halve scherm en
        # bleef er weinig ruimte over voor wat je echt zoekt (laatst gekeken, verder kijken).
        for col, t in enumerate((self.t_live, self.t_movies, self.t_series, self.t_guide, self.t_recs, self.t_search)):
            t.setMinimumHeight(72)
            t.setMaximumHeight(84)
            grid.addWidget(t, 0, col)
            grid.setColumnStretch(col, 1)
        v.addLayout(grid)
        v.addSpacing(8)

        self.fav_title = QLabel("FAVORIETEN  ·  NU OP TV")
        self.fav_title.setObjectName("ColTitle")
        v.addWidget(self.fav_title)
        self.favs = _row_list(main, CARD.height() + 22, QSize(CARD.width() + 6, CARD.height() + 4),
                              NowCardDelegate(main, self))
        self.favs.itemClicked.connect(self._recent_click)
        v.addWidget(self.favs)
        self.fav_tip = QLabel("Tip: maak een zender favoriet met Ctrl+D (of rechtsklik → Mijn tv). "
                              "Hier zie je dan meteen wat er nu op je favorieten is.")
        self.fav_tip.setObjectName("Muted")
        self.fav_tip.setWordWrap(True)
        v.addWidget(self.fav_tip)

        self.agenda_title = QLabel("STRAKS  ·  HERINNERINGEN EN OPNAMES")
        self.agenda_title.setObjectName("ColTitle")
        v.addWidget(self.agenda_title)
        self.agenda = _row_list(main, CARD.height() + 22, QSize(CARD.width() + 6, CARD.height() + 4),
                                AgendaDelegate(self))
        self.agenda.itemClicked.connect(self._agenda_click)
        v.addWidget(self.agenda)

        self.ev_title = QLabel("SPORT EN EVENTS  ·  VANDAAG")
        self.ev_title.setObjectName("ColTitle")
        v.addWidget(self.ev_title)
        self.events = _row_list(main, CARD.height() + 22, QSize(CARD.width() + 6, CARD.height() + 4),
                                NowCardDelegate(main, self))
        self.events.itemClicked.connect(self._recent_click)
        v.addWidget(self.events)

        self.recent_title = QLabel("LAATST GEKEKEN ZENDERS")
        self.recent_title.setObjectName("ColTitle")
        v.addWidget(self.recent_title)
        self.recent = _row_list(main, CARD.height() + 22, QSize(CARD.width() + 6, CARD.height() + 4),
                                NowCardDelegate(main, self, closable=True))
        self.recent.itemClicked.connect(self._recent_click)
        self._xrecent = _CloseClick(self.recent, PosterCardDelegate.close_rect, self._recent_remove)
        v.addWidget(self.recent)

        self.cont_title = QWidget()                   # kop 'VERDER KIJKEN' met een knop om te wissen
        ct = QHBoxLayout(self.cont_title)
        ct.setContentsMargins(0, 0, 0, 0)
        lab = QLabel("VERDER KIJKEN")
        lab.setObjectName("ColTitle")
        ct.addWidget(lab)
        from PySide6.QtWidgets import QPushButton
        wipe = QPushButton()
        wipe.setIcon(T.micon("trash", 14))
        wipe.setToolTip("Verder kijken wissen: kies welke films/series eruit mogen")
        wipe.setStyleSheet("QPushButton { padding:3px 7px; }")
        wipe.clicked.connect(lambda: resume_clear_dialog(main))
        ct.addWidget(wipe)
        ct.addStretch(1)
        v.addWidget(self.cont_title)
        self.cont = _row_list(main, POSTER_CARD.height() + 22, QSize(POSTER_CARD.width() + 6, POSTER_CARD.height() + 4),
                              PosterCardDelegate(main, self))
        self.cont.itemClicked.connect(self._cont_click)
        self._xfilter = _CloseClick(self.cont, PosterCardDelegate.close_rect,
                                    lambda it: self.main.remove_resume([it.data(Qt.UserRole)]))
        self.cont.setContextMenuPolicy(Qt.CustomContextMenu)
        self.cont.customContextMenuRequested.connect(self._cont_menu)
        v.addWidget(self.cont)
        v.addStretch(1)
        main.posters.loaded.connect(lambda _u: self.isVisible() and self.cont.viewport().update())
        main.logos.loaded.connect(lambda _u: self.isVisible() and (self.favs.viewport().update(),
                                                                    self.recent.viewport().update()))
        self.tick = QTimer(self)                      # voortgangsbalkjes en 'wat is er nu' bijwerken
        self.tick.setInterval(30000)
        self.tick.timeout.connect(self._tick)

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self.tick.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.tick.stop()

    def _tick(self):
        if self.isVisible():
            self.favs.viewport().update()
            self.recent.viewport().update()
            self.events.viewport().update()

    def refresh(self):
        m = self.main
        h = dt.datetime.now().hour
        self.hello.setText("Goedemorgen" if 5 <= h < 12 else "Goedemiddag" if 12 <= h < 18 else
                           "Goedenavond" if h >= 18 else "Goedenacht")
        # Zelfde aantal als 'Alle zenders' bij Live TV: verborgen groepen tellen niet mee.
        try:
            n_vis = len(m.channels_in_group(0))
        except Exception:
            n_vis = len(m.channels)
        if not m.channels:
            self.subhello.setText("Geen account ingesteld — menu ☰ → Account en playlist → Xtream Codes-account (Ctrl+K)")
        else:
            n_rem = len(m._upcoming_reminders()) if hasattr(m, "_upcoming_reminders") else 0
            # De klok staat al rechtsboven; hier alleen wat er te kijken is.
            self.subhello.setText(f"{n_vis} zenders"
                                  + (f"  ·  {n_rem} herinnering{'en' if n_rem != 1 else ''} gezet" if n_rem else ""))
        self.t_live.sub.setText(f"{n_vis} zenders" if m.channels else "Nog geen zenders geladen")
        for tile, page in ((self.t_movies, m.films), (self.t_series, m.series)):
            if page.loaded:
                tile.sub.setText(f"{len(page.items)} titels")
            else:
                tile.sub.setText("Xtream-account nodig" if not m.xtream else "Klik om te laden")
        n_plan = sum(1 for r in m.recs if r["status"] == "gepland")
        n_done = sum(1 for r in m.recs if r["status"] == "klaar")
        self.t_recs.sub.setText(f"{n_done} opgenomen · {n_plan} gepland" if (n_done or n_plan)
                                else "Nog geen opnames")
        self.t_guide.sub.setText("Wat is er nu en straks")
        self.t_search.sub.setText("Zenders, programma's, films en series")
        self._fill_favs()
        self.fav_tip.setVisible(bool(m.channels) and not self.favs.count())
        self._fill_agenda()
        self._fill_events()
        self._fill_recent()
        self._fill_cont()

    def _fill_agenda(self):
        """Herinneringen en geplande opnames van de komende 24 uur."""
        m = self.main
        now = time.time()
        items = []
        for r in (m._upcoming_reminders() if hasattr(m, "_upcoming_reminders") else []):
            if r.get("start", 0) < now + 86400:
                items.append(dict(r, kind="rem"))
        for r in m.recs:
            if r.get("status") in ("gepland", "bezig") and r.get("start", 0) < now + 86400:
                items.append(dict(r, kind="rec"))
        items.sort(key=lambda d: d.get("start", 0))
        self.agenda.clear()
        for d in items[:20]:
            li = QListWidgetItem(d.get("title") or "")
            li.setData(Qt.UserRole + 1, d)
            li.setSizeHint(CARD)
            self.agenda.addItem(li)
        vis = self.agenda.count() > 0
        self.agenda.setVisible(vis)
        self.agenda_title.setVisible(vis)

    def _fill_events(self):
        """Eventzenders (sport) die vandaag beginnen of net bezig zijn, op begintijd."""
        m = self.main
        now = time.time()
        hidden = set(m.s.get("hidden_groups", []))
        ev = [(c.event_ts, i) for i, c in enumerate(m.channels)
              if getattr(c, "event_ts", 0) and now - 3 * 3600 <= c.event_ts <= now + 16 * 3600
              and c.group not in hidden]
        ev.sort()
        self._fill(self.events, self.ev_title, [i for _t, i in ev[:40]])

    def _agenda_click(self, it):
        d = it.data(Qt.UserRole + 1) or {}
        m = self.main
        if d.get("kind") == "rec":
            m.go("recs")
            return
        i = m.channel_by_url(d.get("channel_url", ""))
        if i is not None:
            m.go("live")
            m.play(i)

    def _fill(self, lw, title, indices):
        lw.clear()
        for i in indices:
            li = QListWidgetItem(f"{self.main.channels[i].number}  {self.main.channels[i].name}")
            li.setData(Qt.UserRole, i)
            li.setSizeHint(CARD)
            lw.addItem(li)
        vis = lw.count() > 0
        lw.setVisible(vis)
        title.setVisible(vis)

    def _fill_favs(self):
        m = self.main
        favs = set(m.s.get("favorites", []))
        hidden = set(m.s.get("hidden_groups", []))
        self._fill(self.favs, self.fav_title,
                   [i for i, c in enumerate(m.channels) if c.url in favs and c.group not in hidden][:40])

    def _fill_recent(self):
        m = self.main
        idx = {c.url: i for i, c in enumerate(m.channels)}
        self._fill(self.recent, self.recent_title,
                   [idx[u] for u in m.s.get("history", [])[:14] if u in idx])

    def _fill_cont(self):
        m = self.main
        self.cont.clear()
        items = sorted(m.s.get("vod_pos", {}).items(), key=lambda kv: -kv[1].get("ts", 0))[:15]
        for url, v in items:
            pct = int(100 * v.get("pos", 0) / v["dur"]) if v.get("dur") else 0
            li = QListWidgetItem(f"{v.get('title', '')}\n{pct}% gezien")
            li.setData(Qt.UserRole, url)
            li.setData(Qt.UserRole + 1, v)
            li.setToolTip(f"{v.get('title', '')}  —  {pct}% gezien")
            li.setSizeHint(POSTER_CARD)
            self.cont.addItem(li)
        vis = self.cont.count() > 0
        self.cont.setVisible(vis)
        self.cont_title.setVisible(vis)

    def _recent_remove(self, it):
        """Kruisje: zender uit 'Laatst gekeken' halen."""
        m = self.main
        i = it.data(Qt.UserRole)
        if i is None or i >= len(m.channels):
            return
        url = m.channels[i].url
        m.s["history"] = [u for u in m.s.get("history", []) if u != url]
        m.save_now()
        self.refresh()
        m.osd(f"{m.channels[i].name} uit Laatst gekeken gehaald", 2000)

    def _recent_click(self, it):
        self.main.go("live")
        self.main.play(it.data(Qt.UserRole))

    def _cont_menu(self, pt):
        from PySide6.QtWidgets import QMenu
        it = self.cont.itemAt(pt)
        if it is None:
            return
        url = it.data(Qt.UserRole)
        v = self.main.s.get("vod_pos", {}).get(url, {})
        menu = QMenu(self)
        T.menu_header(menu, v.get("title", "") or "Verder kijken", "title")
        menu.addAction(T.micon("play"), "Verder kijken", lambda: self._cont_click(it))
        menu.addAction(T.micon("trash"), "Weghalen uit Verder kijken", lambda: self.main.remove_resume([url]))
        menu.addSeparator()
        menu.addAction(T.micon("trash"), "Meer wissen…", lambda: resume_clear_dialog(self.main))
        menu.exec(self.cont.viewport().mapToGlobal(pt))

    def _cont_click(self, it):
        url = it.data(Qt.UserRole)
        v = self.main.s.get("vod_pos", {}).get(url)
        if v:
            self.main.play_vod(url, v.get("title", ""), {k: v.get(k) for k in ("kind", "item_id", "season", "episode_id", "poster")})


def resume_clear_dialog(main, kind=None):
    """Venster om 'Verder kijken' selectief te wissen: vink aan wat weg mag. kind = 'movie'/'series'/None (alles)."""
    from PySide6.QtWidgets import QDialog, QListWidgetItem, QPushButton, QDialogButtonBox
    store = main.s.get("vod_pos", {})
    d = QDialog(main)
    d.setWindowTitle("Verder kijken wissen")
    d.setObjectName("ResumeDlg")
    d.setStyleSheet(f"#ResumeDlg {{ background:{T.OSD_SOLID}; }}")
    d.resize(640, 560)
    v = QVBoxLayout(d)
    head = QLabel("Vink aan wat uit <b>Verder kijken</b> mag. Je kijkpositie van die titels wordt dan vergeten.")
    head.setWordWrap(True)
    v.addWidget(head)
    lst = QListWidget()
    lst.setStyleSheet("QListWidget::item { padding:7px 4px; }"
                      "QListWidget::indicator { width:18px; height:18px; border-radius:5px;"
                      " border:2px solid rgba(255,255,255,140); background:transparent; }"
                      f"QListWidget::indicator:checked {{ background:{T.ACCENT}; border-color:{T.ACCENT};"
                      " image:none; }")
    v.addWidget(lst, 1)
    for url, it in sorted(store.items(), key=lambda kv: -kv[1].get("ts", 0)):
        if kind and it.get("kind") != kind:
            continue
        pct = int(100 * it.get("pos", 0) / it["dur"]) if it.get("dur") else 0
        when = dt.datetime.fromtimestamp(it.get("ts", 0)).strftime("%d-%m %H:%M") if it.get("ts") else ""
        soort = "Serie" if it.get("kind") == "series" else "Film"
        li = QListWidgetItem(f"{it.get('title', '?')}     ·  {soort}  ·  {pct}% gezien  ·  {when}")
        li.setFlags(li.flags() | Qt.ItemIsUserCheckable)
        li.setCheckState(Qt.Unchecked)
        li.setData(Qt.UserRole, url)
        lst.addItem(li)
    if not lst.count():
        lst.addItem("Er staat niets in Verder kijken.")
    lst.itemClicked.connect(lambda li: li.data(Qt.UserRole) and li.setCheckState(
        Qt.Unchecked if li.checkState() == Qt.Checked else Qt.Checked))
    row = QHBoxLayout()
    all_b, none_b = QPushButton("Alles aanvinken"), QPushButton("Niets aanvinken")
    all_b.clicked.connect(lambda: [lst.item(i).setCheckState(Qt.Checked) for i in range(lst.count())
                                   if lst.item(i).data(Qt.UserRole)])
    none_b.clicked.connect(lambda: [lst.item(i).setCheckState(Qt.Unchecked) for i in range(lst.count())
                                    if lst.item(i).data(Qt.UserRole)])
    row.addWidget(all_b)
    row.addWidget(none_b)
    row.addStretch(1)
    v.addLayout(row)
    bb = QDialogButtonBox()
    wipe = bb.addButton("Aangevinkte wissen", QDialogButtonBox.AcceptRole)
    wipe.setIcon(T.micon("trash", 16))
    bb.addButton("Sluiten", QDialogButtonBox.RejectRole)
    bb.accepted.connect(d.accept)
    bb.rejected.connect(d.reject)
    v.addWidget(bb)
    if d.exec() == QDialog.Accepted:
        urls = [lst.item(i).data(Qt.UserRole) for i in range(lst.count())
                if lst.item(i).data(Qt.UserRole) and lst.item(i).checkState() == Qt.Checked]
        main.remove_resume(urls)
