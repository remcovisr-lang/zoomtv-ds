"""ZoomTV - weergave van de zenderlijst (met nu/straks) en de zenderlijst-overlay in fullscreen."""
from PySide6.QtCore import (Qt, QSize, QRectF, QPropertyAnimation, QEasingCurve, QAbstractListModel, QModelIndex,
                            Signal)
from PySide6.QtGui import QPalette, QColor, QFont, QFontMetrics, QIcon
from PySide6.QtWidgets import (QStyledItemDelegate, QStyle, QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QSlider,
                               QLabel, QListView, QAbstractItemView)

ROW_H = 62
import ui_theme as T
from iptv_core import event_label, event_over
C_HOVER = QColor(255, 255, 255, 26)
C_SEL, C_SEL_TXT, C_SEL_SUB = QColor(T.SEL_BG), QColor(T.SEL_TEXT), QColor(T.SEL_SUB)
C_NAME_SEL = QColor(T.NAME_SEL)              # oranje naam van de gekozen zender (MYTV)
C_TEXT, C_NOW, C_NEXT = QColor(T.TEXT), QColor(T.SUBTLE), QColor(T.MUTED)
C_BAR_BG, C_BAR = QColor(255, 255, 255, 60), QColor("white")


class RowItem:
    """Lichtgewicht 'regel' van de zenderlijst (zelfde aanroepen als een QListWidgetItem: data(), text())."""
    __slots__ = ("view", "row")

    def __init__(self, view, row):
        self.view, self.row = view, row

    def data(self, role):
        mdl = self.view.model()
        return mdl.data(mdl.index(self.row, 0), role)

    def text(self):
        return self.data(Qt.DisplayRole) or ""


class ChannelModel(QAbstractListModel):
    """De zenderlijst als 'model': Qt vraagt alleen de regels op die in beeld zijn. Een groep van 10.000
    zenders tonen kost zo ~1 ms in plaats van 10.000 losse lijst-items aanmaken (en weer opruimen)."""

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.rows = []
        self.pos = {}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def flags(self, index):
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable if index.isValid() else Qt.NoItemFlags

    def data(self, index, role=Qt.DisplayRole):
        r = index.row()
        if not index.isValid() or r >= len(self.rows):
            return None
        i = self.rows[r]
        if role == Qt.UserRole:
            return i
        m = self.main
        if i >= len(m.channels):
            return None
        c = m.channels[i]
        if role == Qt.DisplayRole:
            star = "★ " if c.url in m.fav_set else ""
            return f"{c.number:>4}   {star}{c.name}"
        if role == Qt.DecorationRole:
            if m.s.get("show_logos") and c.logo:
                return m.logos.icons.get(c.logo)
            return None
        if role == Qt.ToolTipRole:
            return c.name
        return None

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.pos = {i: r for r, i in enumerate(self.rows)}
        self.endResetModel()

    def row_of(self, i):
        return self.pos.get(i, -1)


class ChannelListView(QListView):
    """QListView met dezelfde handige aanroepen als het oude QListWidget (item(), count(), currentItem(), ...)."""
    itemClicked = Signal(object)
    itemActivated = Signal(object)

    def __init__(self, main):
        super().__init__()
        self.setModel(ChannelModel(main))
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)     # regels passen altijd in de breedte
        self.clicked.connect(lambda ix: self.itemClicked.emit(RowItem(self, ix.row())))
        self.activated.connect(lambda ix: self.itemActivated.emit(RowItem(self, ix.row())))

    def count(self):
        return self.model().rowCount()

    def item(self, r):
        return RowItem(self, r) if 0 <= r < self.count() else None

    def set_rows(self, rows):
        self.model().set_rows(rows)

    def row_of(self, i):
        return self.model().row_of(i)

    def channel_at(self, r):
        rows = self.model().rows
        return rows[r] if 0 <= r < len(rows) else None

    def clear(self):
        self.model().set_rows([])

    def currentRow(self):
        ix = self.currentIndex()
        return ix.row() if ix.isValid() else -1

    def currentItem(self):
        r = self.currentRow()
        return RowItem(self, r) if r >= 0 else None

    def setCurrentRow(self, r):
        if 0 <= r < self.count():
            self.setCurrentIndex(self.model().index(r, 0))

    def setCurrentItem(self, it):
        if it is not None:
            self.setCurrentRow(it.row)

    def itemAt(self, pos):
        ix = self.indexAt(pos)
        return RowItem(self, ix.row()) if ix.isValid() else None

    def visualItemRect(self, it):
        return self.visualRect(self.model().index(it.row, 0)) if it is not None else self.rect()

    def scrollToItem(self, it, hint=QAbstractItemView.EnsureVisible):
        if it is not None and 0 <= it.row < self.count():
            self.scrollTo(self.model().index(it.row, 0), hint)


class ChannelDelegate(QStyledItemDelegate):
    """Zenderregel in MYTVOnline-3-stijl: nummer | logo op wit tegeltje | naam (+ nu / straks).
    Gekozen zender = witte 'pil' met oranje naam."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.f_num = QFont(main.font())
        self.f_num.setPointSizeF(main.font().pointSizeF() * 1.0)
        self.f_name = QFont(main.font())
        self.f_name.setPointSizeF(main.font().pointSizeF() * 1.18)
        self.f_prog = QFont(main.font())
        self.f_prog.setPointSizeF(main.font().pointSizeF() * 0.94)
        self.f_tag = QFont(main.font())
        self.f_tag.setPointSizeF(main.font().pointSizeF() * 0.76)
        self.f_tag.setBold(True)
        # in volledig beeld (zenderlijst links): zelfde letters en kleuren als de mini-gids
        self.f_num_b = QFont(self.f_num)
        self.f_num_b.setBold(True)
        self.f_name_b = QFont(self.f_name)
        self.f_name_b.setPointSizeF(main.font().pointSizeF() * 1.12)
        self.f_name_b.setBold(True)

    def _ms(self):
        """Schaal van de mini-gids (volledig beeld) - de zwevende zenderlijst volgt die exact."""
        mg = getattr(self.main, "mini", None)
        try:
            return mg.sc() if mg is not None else 1.0
        except Exception:
            return 1.0

    def _mini_mode(self):
        return bool(getattr(self.main, "player_mode", False))

    def sizeHint(self, option, index):
        if self._mini_mode():
            return QSize(option.rect.width(), int(round(62 * self._ms())))
        return QSize(option.rect.width(), ROW_H)

    def _f(self, pt, bold=False):
        f = QFont(self.main.font())
        f.setPointSizeF(pt * self._ms())
        f.setBold(bold)
        return f

    def _paint_mini(self, p, opt, index, c):
        """Zenderregel precies zoals in de mini-gids: nummer | logo | naam | nu (+balkje) / straks."""
        import time
        from PySide6.QtGui import QPainterPath
        m, s = self.main, self._ms()
        selected = bool(opt.state & QStyle.State_Selected)
        hover = bool(opt.state & QStyle.State_MouseOver)
        i = index.data(Qt.UserRole)
        rr = QRectF(opt.rect).adjusted(2, 2 * s, -2, -2 * s)
        path = QPainterPath()
        path.addRoundedRect(rr, 10 * s, 10 * s)
        if selected:
            p.fillPath(path, QColor(T.SEL_BG))
        elif i == m.current:
            p.fillPath(path, QColor(*(min(255, v + 14) for v in T.OSD), 235))
        elif hover:
            p.fillPath(path, C_HOVER)
        x = rr.x() + 10 * s
        p.setFont(self._f(11, True))
        p.setPen(QColor(T.SEL_SUB) if selected else QColor(T.ACCENT))
        p.drawText(QRectF(x, rr.y(), 54 * s, rr.height()), Qt.AlignLeft | Qt.AlignVCenter, str(c.number))
        x += 56 * s
        if m.s.get("show_logos"):
            ic = index.data(Qt.DecorationRole)
            if isinstance(ic, QIcon) and not ic.isNull():
                pm = ic.pixmap(int(56 * s), int(32 * s))
                pm = pm.scaled(int(56 * s), int(32 * s), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                p.drawPixmap(int(x), int(rr.y() + (rr.height() - pm.height()) / 2), pm)
            x += 66 * s
        avail = rr.right() - x - 10 * s
        if avail < 420 * s:
            return self._paint_mini_narrow(p, rr, x, s, c, selected)
        name_w = min(230 * s, max(110 * s, avail * 0.42))
        p.setFont(self._f(11.5, True))
        p.setPen(QColor(T.NAME_SEL) if selected else QColor(T.MUTED if event_over(c.event_ts) else T.TEXT))
        fm = QFontMetrics(p.font())
        star = "★ " if c.url in m.fav_set else ""
        p.drawText(QRectF(x, rr.y(), name_w, rr.height()), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(f"{star}{c.name}", Qt.ElideRight, int(name_w)))
        x += name_w + 12 * s
        cur, nxt = m.now_next(c, fetch=False)
        w_left = rr.right() - x - 10 * s
        if w_left < 30 * s:
            return
        if cur:
            p.setFont(self._f(10.5))
            p.setPen(QColor(T.SEL_TEXT) if selected else QColor(T.TEXT))
            fm2 = QFontMetrics(p.font())
            p.drawText(QRectF(x, rr.y() + 4 * s, w_left, rr.height() / 2), Qt.AlignLeft | Qt.AlignVCenter,
                       fm2.elidedText(cur[2] or "", Qt.ElideRight, int(w_left)))
            s0, e0 = cur[0].timestamp(), cur[1].timestamp()
            frac = max(0.0, min(1.0, (time.time() - s0) / max(1.0, e0 - s0)))
            bar = QRectF(x, rr.y() + rr.height() * 0.68, min(140 * s, w_left * 0.35), 4 * s)
            p.fillRect(bar, QColor(27, 35, 80, 60) if selected else QColor(T.LINE))
            p.fillRect(QRectF(bar.x(), bar.y(), bar.width() * frac, bar.height()),
                       QColor(T.SEL_TEXT) if selected else QColor(T.ACCENT))
            if nxt:
                p.setFont(self._f(9))
                p.setPen(QColor(T.SEL_SUB) if selected else QColor(T.MUTED))
                nx = bar.right() + 10 * s
                fm3 = QFontMetrics(p.font())
                p.drawText(QRectF(nx, rr.y() + rr.height() / 2, rr.right() - nx - 10 * s, rr.height() / 2),
                           Qt.AlignLeft | Qt.AlignVCenter,
                           fm3.elidedText(f"{self._hm(nxt[0])}  {nxt[2]}", Qt.ElideRight, int(rr.right() - nx - 10 * s)))
        else:
            p.setFont(self._f(10))
            p.setPen(QColor(T.SEL_SUB) if selected else QColor(T.MUTED))
            p.drawText(QRectF(x, rr.y(), w_left, rr.height()), Qt.AlignLeft | Qt.AlignVCenter,
                       event_label(c.event_ts) or "geen programma-info")

    @staticmethod
    def _hm(t):
        return f"{t.astimezone():%H:%M}"

    def _paint_mini_narrow(self, p, rr, x, s, c, selected):
        """Smalle zenderlijst: zelfde letters en kleuren als de mini-gids, maar naam boven en programma eronder."""
        import time
        m = self.main
        w = rr.right() - x - 10 * s
        top = QRectF(x, rr.y() + 3 * s, w, rr.height() / 2 - 1 * s)
        bot = QRectF(x, rr.y() + rr.height() / 2, w, rr.height() / 2 - 4 * s)
        p.setFont(self._f(11.5, True))
        p.setPen(QColor(T.NAME_SEL) if selected else QColor(T.MUTED if event_over(c.event_ts) else T.TEXT))
        star = "★ " if c.url in m.fav_set else ""
        p.drawText(top, Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(p.font()).elidedText(f"{star}{c.name}", Qt.ElideRight, int(w)))
        cur, nxt = m.now_next(c, fetch=False)
        if cur:
            s0, e0 = cur[0].timestamp(), cur[1].timestamp()
            frac = max(0.0, min(1.0, (time.time() - s0) / max(1.0, e0 - s0)))
            bw = 34 * s
            bar = QRectF(x, bot.center().y() - 2 * s, bw, 4 * s)
            p.fillRect(bar, QColor(27, 35, 80, 60) if selected else QColor(T.LINE))
            p.fillRect(QRectF(bar.x(), bar.y(), bw * frac, bar.height()),
                       QColor(T.SEL_TEXT) if selected else QColor(T.ACCENT))
            tx = x + bw + 8 * s
            tw = rr.right() - 10 * s - tx
            p.setFont(self._f(10.5))
            fm = QFontMetrics(p.font())
            now_txt = cur[2] or ""
            now_w = min(fm.horizontalAdvance(now_txt) + 4, int(tw * (0.6 if nxt else 1.0)))
            p.setPen(QColor(T.SEL_TEXT) if selected else QColor(T.TEXT))
            p.drawText(QRectF(tx, bot.y(), now_w, bot.height()), Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(now_txt, Qt.ElideRight, int(now_w)))
            if nxt and tw - now_w > 60 * s:
                p.setFont(self._f(9))
                p.setPen(QColor(T.SEL_SUB) if selected else QColor(T.MUTED))
                rest = int(tw - now_w - 8 * s)
                p.drawText(QRectF(tx + now_w + 8 * s, bot.y(), rest, bot.height()), Qt.AlignLeft | Qt.AlignVCenter,
                           QFontMetrics(p.font()).elidedText(f"{self._hm(nxt[0])}  {nxt[2]}", Qt.ElideRight, rest))
        else:
            p.setFont(self._f(10))
            p.setPen(QColor(T.SEL_SUB) if selected else QColor(T.MUTED))
            p.drawText(bot, Qt.AlignLeft | Qt.AlignVCenter, event_label(c.event_ts) or "geen programma-info")

    def paint(self, p, opt, index):
        from PySide6.QtGui import QPainterPath
        m = self.main
        i = index.data(Qt.UserRole)
        if i is None or i >= len(m.channels):
            return
        c = m.channels[i]
        p.save()
        p.setRenderHint(p.RenderHint.Antialiasing)
        if self._mini_mode():
            try:
                self._paint_mini(p, opt, index, c)
            finally:
                p.restore()
            return
        selected = bool(opt.state & QStyle.State_Selected)
        hover = bool(opt.state & QStyle.State_MouseOver)
        pill = QRectF(opt.rect).adjusted(4, 3, -4, -3)
        if selected or hover:
            path = QPainterPath()
            path.addRoundedRect(pill, 9, 9)
            p.fillPath(path, C_SEL if selected else C_HOVER)
        r = pill.adjusted(10, 2, -10, -2)
        x = r.x()
        mini = bool(getattr(m, "player_mode", False))
        # nummer
        p.setFont(self.f_num_b if mini else self.f_num)
        p.setPen(C_SEL_SUB if selected else (QColor(T.ACCENT) if mini else C_NEXT))
        num_w = QFontMetrics(self.f_num_b if mini else self.f_num).horizontalAdvance("0000")
        p.drawText(QRectF(x, r.y(), num_w, r.height()), Qt.AlignLeft | Qt.AlignVCenter, str(c.number))
        x += num_w + 6
        # logo op een wit afgerond tegeltje
        if m.s.get("show_logos"):
            tile = QRectF(x, r.y() + (r.height() - 34) / 2, 58, 34)
            tp = QPainterPath()
            tp.addRoundedRect(tile, 6, 6)
            ic = index.data(Qt.DecorationRole)
            pm = ic.pixmap(52, 28) if isinstance(ic, QIcon) and not ic.isNull() else None
            if pm is not None and T.logo_is_light(pm):
                p.fillPath(tp, QColor(32, 36, 52, 235))          # wit logo: donker tegeltje
            else:
                p.fillPath(tp, QColor(255, 255, 255, 235) if not selected else QColor("#eef0f8"))
            if pm is not None:
                p.drawPixmap(int(tile.x() + (tile.width() - pm.width()) / 2),
                             int(tile.y() + (tile.height() - pm.height()) / 2), pm)
            x += 70
        w = r.right() - x
        # regel 1: naam
        fname = self.f_name_b if mini else self.f_name
        p.setFont(fname)
        p.setPen(C_NAME_SEL if selected else (C_NEXT if event_over(c.event_ts) else C_TEXT))
        star = "★ " if c.url in m.fav_set else ""
        fm = QFontMetrics(fname)
        tag = getattr(c, "tag", "") or ""
        ft = QFontMetrics(self.f_tag)
        tag_w = ft.horizontalAdvance(tag) + 10 if tag else 0
        name_txt = fm.elidedText(f"{star}{c.name}", Qt.ElideRight, int(max(40, w - tag_w - 6)))
        p.drawText(QRectF(x, r.y(), w, r.height() / 2 + 2), Qt.AlignLeft | Qt.AlignBottom, name_txt)
        if tag:
            # kwaliteit als klein, rustig labeltje achter de naam (i.p.v. superschrift in de naam)
            nx = x + fm.horizontalAdvance(name_txt) + 7
            th = ft.height() + 1
            mid = r.y() + r.height() / 2 + 2 - fm.height() / 2          # midden van de naamregel
            tr = QRectF(nx, mid - th / 2, tag_w, th)
            if tr.right() <= r.right():
                tp2 = QPainterPath()
                tp2.addRoundedRect(tr, 4, 4)
                col = QColor(C_SEL_SUB if selected else C_NEXT)
                pen = p.pen()
                p.setPen(col)
                p.drawPath(tp2)
                p.setFont(self.f_tag)
                p.drawText(tr, Qt.AlignCenter, tag)
                p.setPen(pen)
                p.setFont(fname)
        # regel 2: • nu (met voortgang) › straks
        cur, nxt = m.now_next(c, fetch=False)
        y2 = r.y() + r.height() / 2 + 2
        h2 = r.height() / 2 - 2
        p.setFont(self.f_prog)
        fp = QFontMetrics(self.f_prog)
        if cur:
            import time
            s0, e0 = cur[0].timestamp(), cur[1].timestamp()
            frac = max(0.0, min(1.0, (time.time() - s0) / max(1.0, e0 - s0)))
            bar = QRectF(x, y2 + h2 / 2 - 1.5, 26, 3)
            p.fillRect(bar, QColor(27, 35, 80, 60) if selected else C_BAR_BG)
            p.fillRect(QRectF(bar.x(), bar.y(), bar.width() * frac, bar.height()),
                       QColor(T.SEL_TEXT) if selected else (QColor(T.ACCENT) if mini else C_BAR))
            tx = x + 32
            now_txt = cur[2] or "?"
            nxt_txt = f"  ›  {self._hm(nxt[0])} {nxt[2]}" if nxt else ""
            avail = int(r.right() - tx)
            now_w = min(fp.horizontalAdvance(now_txt) + 6, int(avail * (0.62 if nxt else 1.0)))
            p.setPen(C_SEL_TXT if selected else C_NOW)
            p.drawText(QRectF(tx, y2, now_w, h2), Qt.AlignLeft | Qt.AlignTop,
                       fp.elidedText(now_txt, Qt.ElideRight, now_w))
            if nxt_txt:
                p.setPen(C_SEL_SUB if selected else C_NEXT)
                p.drawText(QRectF(tx + now_w, y2, r.right() - tx - now_w, h2), Qt.AlignLeft | Qt.AlignTop,
                           fp.elidedText(nxt_txt, Qt.ElideRight, int(r.right() - tx - now_w)))
        elif nxt:
            p.setPen(C_SEL_SUB if selected else C_NEXT)
            p.drawText(QRectF(x, y2, w, h2), Qt.AlignLeft | Qt.AlignTop,
                       fp.elidedText(f"Straks {self._hm(nxt[0])} {nxt[2]}", Qt.ElideRight, int(w)))
        elif c.event_ts:
            # eventzender: begintijd uit de naam (de naam zelf is opgeschoond tot alleen de titel)
            p.setPen(C_SEL_TXT if selected else (C_NEXT if event_over(c.event_ts) else QColor(T.ACCENT)))
            p.drawText(QRectF(x, y2, w, h2), Qt.AlignLeft | Qt.AlignTop, event_label(c.event_ts))
        elif m.epg is not None:
            p.setPen(C_SEL_SUB if selected else C_NEXT)
            p.drawText(QRectF(x, y2, w, h2), Qt.AlignLeft | Qt.AlignTop, "Geen informatie")
        p.restore()


class _WidthGrip(QWidget):
    """Randje rechts van de zenderlijst: slepen = breder/smaller."""

    def __init__(self, overlay):
        super().__init__(overlay)
        self.ov = overlay
        self.setFixedWidth(10)
        self.setCursor(Qt.SizeHorCursor)
        self.setToolTip("Sleep om de zenderlijst breder of smaller te maken")
        self.setStyleSheet(f"background:{T.LINE};")
        self._x0 = None

    def enterEvent(self, e):
        self.setStyleSheet(f"background:{T.ACCENT};")

    def leaveEvent(self, e):
        if self._x0 is None:
            self.setStyleSheet(f"background:{T.LINE};")

    def mousePressEvent(self, e):
        self._x0 = (e.globalPosition().x(), self.ov.width())

    def mouseMoveEvent(self, e):
        if self._x0 is None:
            return
        x0, w0 = self._x0
        g = self.ov.main.screen().geometry()
        w = int(max(420, min(g.width() * 0.8, w0 + e.globalPosition().x() - x0)))
        self.ov.main.s["overlay_w"] = w
        self.ov.place()

    def mouseReleaseEvent(self, e):
        self._x0 = None
        self.setStyleSheet(f"background:{T.LINE};")
        self.ov.main.save_now()


class _SeeThroughCombo(QComboBox):
    """Groepkeuze in de zwevende zenderlijst: de uitklaplijst is net zo doorzichtig als de lijst zelf."""
    def __init__(self, overlay):
        super().__init__()
        self._ov = overlay

    def showPopup(self):
        super().showPopup()
        try:
            self.view().window().setWindowOpacity(self._ov.target_opacity())
        except Exception:
            pass


class _OverlayHead(QWidget):
    """Kop van de zwevende zenderlijst, net als de mini-gids: GROEP, [‹] groepnaam ▾ [›], 3 / 40, ×."""

    def __init__(self, ov):
        super().__init__(ov)
        self.ov = ov
        self._hdr, self._hot = {}, None
        self.setMouseTracking(True)
        self.setCursor(Qt.ArrowCursor)

    def sc(self):
        mg = getattr(self.ov.main, "mini", None)
        try:
            return mg.sc() if mg is not None else 1.0
        except Exception:
            return 1.0

    def sizeHint(self):
        return QSize(200, int(74 * self.sc()))

    def minimumSizeHint(self):
        return self.sizeHint()

    def _f(self, pt, bold=False):
        f = QFont(self.ov.main.font())
        f.setPointSizeF(pt * self.sc())
        f.setBold(bold)
        return f

    def paintEvent(self, e):
        from PySide6.QtGui import QPainter, QPainterPath
        import icons
        m, s = self.ov.main, self.sc()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W = self.width()
        p.setFont(self._f(9, True))
        p.setPen(QColor(T.MUTED))
        p.drawText(QRectF(14 * s, 12 * s, 200 * s, 22 * s), Qt.AlignLeft | Qt.AlignVCenter, "GROEP")
        hot = self._hot
        y0, hh = 32 * s, 34 * s
        lst = m.list
        n = lst.count()
        cur = lst.currentRow()
        cnt_txt = f"{cur + 1} / {n}" if cur >= 0 else f"{n} zenders"
        cnt_w = QFontMetrics(self._f(10)).horizontalAdvance(cnt_txt) + 16 * s
        left = QRectF(10 * s, y0, 36 * s, hh)
        right = QRectF(W - cnt_w - 10 * s - 36 * s, y0, 36 * s, hh)
        name = QRectF(left.right() + 6 * s, y0, right.left() - left.right() - 12 * s, hh)
        cl = QRectF(W - 36 * s, 6 * s, 26 * s, 26 * s)
        self._hdr = {"left": left, "name": name, "right": right, "close": cl}
        cp = QPainterPath()
        cp.addRoundedRect(cl, 13 * s, 13 * s)
        p.fillPath(cp, QColor("white") if hot == "close" else QColor(255, 255, 255, 30))
        ci = int(13 * s)
        p.drawPixmap(QRectF(cl.center().x() - ci / 2, cl.center().y() - ci / 2, ci, ci).toRect(),
                     icons.cached_pixmap("close", T.SEL_TEXT if hot == "close" else T.TEXT, ci))
        for key, rr in (("left", left), ("right", right)):
            path = QPainterPath()
            path.addRoundedRect(rr, hh / 2, hh / 2)
            p.fillPath(path, QColor("white") if hot == key else QColor(255, 255, 255, 30))
            p.setFont(self._f(12, True))
            p.setPen(QColor(T.SEL_TEXT) if hot == key else QColor(T.TEXT))
            p.drawText(rr, Qt.AlignCenter, "‹" if key == "left" else "›")
        if hot == "name":
            path = QPainterPath()
            path.addRoundedRect(name, 8 * s, 8 * s)
            p.fillPath(path, QColor(255, 255, 255, 30))
        g = m.group
        gi = max(0, g.currentIndex())
        it = g.item(gi) if hasattr(g, "item") else None
        gtxt = it.text() if it else g.itemText(gi)
        p.setFont(self._f(14, True))
        p.setPen(QColor(T.TEXT))
        p.drawText(name.adjusted(10 * s, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(p.font()).elidedText(f"{gtxt}  ▾", Qt.ElideRight, int(name.width() - 14 * s)))
        p.setFont(self._f(10))
        p.setPen(QColor(T.MUTED))
        p.drawText(QRectF(W - cnt_w - 10 * s, y0, cnt_w, hh), Qt.AlignRight | Qt.AlignVCenter, cnt_txt)
        p.end()

    def _step(self, d):
        g = self.ov.main.group
        cnt = g.count()
        i = max(0, g.currentIndex())
        for _ in range(cnt):
            i = (i + d) % max(1, cnt)
            if self.ov.main.channels_in_group(i):
                self.ov._group_chosen(i)
                break
        self.update()

    def _menu(self):
        from PySide6.QtWidgets import QMenu
        m = self.ov.main
        g = m.group
        menu = QMenu(self)
        for i in range(g.count()):
            it = g.item(i) if hasattr(g, "item") else None
            a = menu.addAction(it.text() if it else g.itemText(i), lambda i=i: self.ov._group_chosen(i))
            a.setCheckable(True)
            a.setChecked(i == g.currentIndex())
        menu.exec(self.mapToGlobal(self._hdr["name"].bottomLeft().toPoint()))
        self.ov.leave_ticks = 0
        self.update()

    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() != Qt.LeftButton:
            return
        if self._hdr.get("left") and self._hdr["left"].contains(pos):
            return self._step(-1)
        if self._hdr.get("right") and self._hdr["right"].contains(pos):
            return self._step(1)
        if self._hdr.get("name") and self._hdr["name"].contains(pos):
            return self._menu()
        if self._hdr.get("close") and self._hdr["close"].contains(pos):
            return self.ov.slide_out()

    def wheelEvent(self, e):
        self._step(-1 if e.angleDelta().y() > 0 else 1)

    def mouseMoveEvent(self, e):
        pos = e.position()
        hot = next((k for k, r in self._hdr.items() if r.contains(pos)), None)
        if hot != self._hot:
            self._hot = hot
            self.setCursor(Qt.PointingHandCursor if hot else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        if self._hot is not None:
            self._hot = None
            self.update()


class ChannelOverlay(QWidget):
    """Zwevend venster aan de linkerrand in fullscreen; de zenderlijst wordt hierin 'geleend'."""
    WIDTH = 520   # keuzelijst groepen boven, zenders eronder

    def __init__(self, main):
        super().__init__(main, Qt.Tool | Qt.FramelessWindowHint)
        self.main = main
        self.setObjectName("ChanOverlay")
        # zelfde uiterlijk als de mini-gids: donker paneel met dun randje, half doorzichtig via de
        # vensterdoorzichtigheid (een 'echt' doorzichtig venster kan hier niet: de zenderlijst erin is een
        # eigen Windows-venstertje en zou dan onzichtbaar worden)
        # alleen de zenderlijst zelf doorzichtig (het paneel tekent de achtergrond); de uitklaplijst van de
        # groepen is een eigen venster en krijgt hieronder een vaste donkere achtergrond
        self.setStyleSheet("#ChanOverlay ChannelListView, #ChanOverlay QListWidget { background:transparent; }"
                           "#ChanOverlay QLabel { background:transparent; }")
        lay = QHBoxLayout(self)          # [groepkeuze + zenderlijst] | sleeprandje
        lay.setContentsMargins(6, 0, 0, 0)
        lay.setSpacing(4)
        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(10, 12, 4, 6)
        bl.setSpacing(6)
        # verborgen keuzelijst blijft bestaan als 'geheugen' van de groepen (oude aanroepen werken nog)
        self.combo = _SeeThroughCombo(self)
        self.combo.setMaxVisibleItems(25)
        self.combo.activated.connect(self._group_chosen)
        self.combo.hide()
        self._style_popup()

        self.head = _OverlayHead(self)
        bl.addWidget(self.head)
        self.hint = QLabel("Klik = kijken   ‹ › of scrollen op de kop = groep   klik op de groepnaam = alle groepen"
                           "   L of × = sluiten")
        self.hint.setWordWrap(True)
        bl.addWidget(self.hint)
        op = QHBoxLayout()
        lab = QLabel("Doorzichtig")
        lab.setStyleSheet(f"color:{T.MUTED}; background:transparent;")
        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(35, 100)
        self.opacity.setValue(int(round(float(main.s.get("osd_opacity", 1.0)) * 100)))
        self.opacity.setToolTip("Hoe doorzichtig de menu's zijn: zenderlijst, balk, gids-in-beeld, rechtsklikmenu (links = meer doorzichtig)")
        self.opacity.setCursor(Qt.PointingHandCursor)
        self.opacity.valueChanged.connect(self._opacity_changed)
        self.opacity.sliderReleased.connect(self.main.save_now)
        op.addWidget(lab)
        op.addWidget(self.opacity, 1)
        bl.addLayout(op)
        self._op_lab = lab
        lay.addWidget(self.body, 1)
        self.grip = _WidthGrip(self)
        lay.addWidget(self.grip)
        self.anim = QPropertyAnimation(self, b"windowOpacity", self)
        self.anim.setDuration(160)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.finished.connect(self._anim_done)
        self._hiding = False
        self.leave_ticks = 0

    def _style_popup(self):
        """Uitklaplijst van de groepen: vast donker (themakleur), witte pil voor de gekozen groep."""
        self.combo.setStyleSheet("QComboBox { font-size:13pt; font-weight:bold; padding:7px 12px; border:none;"
                                 " border-radius:12px; background:rgba(255,255,255,30);"
                                 f" selection-background-color:{T.SEL_BG}; selection-color:{T.SEL_TEXT}; }}"
                                 "QComboBox:hover { background:rgba(255,255,255,48); }")
        pop = (f"QListView {{ background:{T.OSD_SOLID}; color:{T.TEXT}; border:1px solid {T.LINE}; outline:0;"
               f" padding:4px; font-size:11pt; }}"
               f"QListView::item {{ padding:6px 10px; border-radius:8px; }}"
               f"QListView::item:hover {{ background:rgba(255,255,255,28); }}"
               f"QListView::item:selected {{ background:{T.SEL_BG}; color:{T.SEL_TEXT}; }}")
        self.combo.view().setStyleSheet(pop)
        pal = self.combo.view().palette()
        pal.setColor(QPalette.Highlight, QColor(T.SEL_BG))
        pal.setColor(QPalette.HighlightedText, QColor(T.SEL_TEXT))
        self.combo.view().setPalette(pal)
        self.combo.view().window().setStyleSheet(f"background:{T.OSD_SOLID}; border:none;")

    def paintEvent(self, e):
        from PySide6.QtGui import QPainter
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(*T.OSD))            # zelfde paneelkleur als de mini-gids
        p.fillRect(self.width() - 1, 0, 1, self.height(), QColor(T.LINE))
        p.end()

    def place(self):
        g = self.main.screen().geometry()
        mg = getattr(self.main, "mini", None)
        mini_w = int(min(g.width() * 0.6, 820 * mg.sc())) if mg is not None else self.WIDTH
        w = int(self.main.s.get("overlay_w") or 0) or min(mini_w, int(g.width() * 0.55))
        w = max(420, min(w, int(g.width() * 0.8)))
        self.setGeometry(g.x(), g.y(), w, g.height())

    def slide_in(self):
        if self.isVisible() and not self._hiding:
            return
        self._hiding = False
        self.place()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.anim.stop()
        self.anim.setStartValue(self.windowOpacity())
        self.anim.setEndValue(self.target_opacity())
        self.anim.start()
        self.leave_ticks = 0
        self.sync_groups()
        self._restyle()
        self.main.list.scrollToItem(self.main.list.currentItem()) if self.main.list.currentItem() else None

    def target_opacity(self):
        # net zo doorzichtig als de mini-gids (paneel 228/255 x de schuif 'Doorzichtig')
        return max(0.32, min(0.9, float(self.main.s.get("osd_opacity", 1.0)) * 228 / 255))

    def _restyle(self):
        """Letters van kop, regels en voet op de maat van de mini-gids (hangt af van de schermhoogte)."""
        s = self.head.sc()
        self.head.setFixedHeight(int(74 * s))
        self.hint.setStyleSheet(f"color:{T.MUTED}; background:transparent; font-size:{9 * s:.1f}pt;"
                                f" padding:{int(6 * s)}px {int(4 * s)}px 0 {int(4 * s)}px;")
        self._op_lab.setStyleSheet(f"color:{T.MUTED}; background:transparent; font-size:{9 * s:.1f}pt;")
        v = self.main.list
        if not getattr(self, "_hooked", False) and v.selectionModel() is not None:
            v.selectionModel().currentChanged.connect(lambda *a: self.head.update())
            v.model().modelReset.connect(self.head.update)
            self._hooked = True
        # regelhoogte volgt de mini-gids: lijst opnieuw laten opmeten
        v.setUniformItemSizes(False)
        v.setUniformItemSizes(True)
        v.doItemsLayout()
        self.head.update()

    def _opacity_changed(self, v):
        self.main.set_osd_opacity(v / 100.0)

    def sync_groups(self):
        """Keuzelijst vullen met dezelfde groepen (en aantallen) als de groepenkolom in het venster."""
        self._style_popup()        # thema kan intussen gewisseld zijn
        g = self.main.group
        self.combo.blockSignals(True)
        self.combo.clear()
        for i in range(g.count()):
            it = g.item(i)
            self.combo.addItem(it.text(), g.itemText(i))
        self.combo.setCurrentIndex(max(0, g.currentIndex()))
        self.combo.blockSignals(False)
        self.opacity.blockSignals(True)
        self.opacity.setValue(int(round(self.target_opacity() * 100)))
        self.opacity.blockSignals(False)

    def _group_chosen(self, i):
        self.main.group.setCurrentIndex(i)
        self.leave_ticks = 0
        self.head.update()

    def slide_out(self):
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
            self.main.video.setFocus()
