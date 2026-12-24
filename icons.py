"""ZoomTV - eigen strakke lijn-pictogrammen (in de stijl van moderne icon-sets: 24x24 raster, ronde
lijnuiteinden, 2 px lijn). Ze worden getekend in de kleur van het gekozen thema, dus passen altijd.
Geen afbeeldingsbestanden of lettertypen nodig: alles is wiskunde (QPainterPath)."""
import math

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def _poly(pts, close=True):
    p = QPainterPath(QPointF(*pts[0]))
    for x, y in pts[1:]:
        p.lineTo(x, y)
    if close:
        p.closeSubpath()
    return p


def _arc(cx, cy, r, start, span):
    """Boog (graden, tegen de klok in, 0 = rechts)."""
    p = QPainterPath()
    p.arcMoveTo(QRectF(cx - r, cy - r, 2 * r, 2 * r), start)
    p.arcTo(QRectF(cx - r, cy - r, 2 * r, 2 * r), start, span)
    return p


def _draw(p, name):
    """Tekent pictogram `name` op een 24x24 raster. Lijnen met de pen, vlakken met fill()."""
    line = p.drawPath
    fill = lambda path: p.fillPath(path, p.pen().color())

    def rr(x, y, w, h, r):
        path = QPainterPath()
        path.addRoundedRect(QRectF(x, y, w, h), r, r)
        return path

    if name == "play":
        fill(_poly([(8, 5.5), (19, 12), (8, 18.5)]))
    elif name == "pause":
        fill(rr(6.5, 5, 4, 14, 1.2))
        fill(rr(13.5, 5, 4, 14, 1.2))
    elif name == "prev":          # vorige zender
        fill(_poly([(18, 6), (9, 12), (18, 18)]))
        line(_poly([(6.5, 6), (6.5, 18)], False))
    elif name in ("next", "nextep"):
        fill(_poly([(6, 6), (15, 12), (6, 18)]))
        line(_poly([(17.5, 6), (17.5, 18)], False))
    elif name == "rew":
        fill(_poly([(11.5, 6.5), (3.5, 12), (11.5, 17.5)]))
        fill(_poly([(20, 6.5), (12, 12), (20, 17.5)]))
    elif name == "ff":
        fill(_poly([(4, 6.5), (12, 12), (4, 17.5)]))
        fill(_poly([(12.5, 6.5), (20.5, 12), (12.5, 17.5)]))
    elif name in ("back", "restart"):     # pijl tegen de klok in
        line(_arc(12, 12.5, 7.5, 160, -290))
        line(_poly([(3.2, 6.2), (4.9, 10.6), (9.2, 8.8)], False))
    elif name == "fwd":
        line(_arc(12, 12.5, 7.5, 20, 290))
        line(_poly([(20.8, 6.2), (19.1, 10.6), (14.8, 8.8)], False))
    elif name == "list":
        for y in (7, 12, 17):
            line(_poly([(9, y), (20, y)], False))
            fill(rr(3.6, y - 1.2, 2.4, 2.4, 1.2))
    elif name == "guide":         # kalender / gids-raster
        line(rr(3.5, 5, 17, 15, 2.5))
        line(_poly([(3.5, 9.5), (20.5, 9.5)], False))
        line(_poly([(8, 3), (8, 6.5)], False))
        line(_poly([(16, 3), (16, 6.5)], False))
        for x in (7.5, 12, 16.5):
            fill(rr(x - 1, 12.4, 2, 2, 0.6))
            fill(rr(x - 1, 16, 2, 2, 0.6))
    elif name == "guide2":        # scherm
        line(rr(2.5, 4, 19, 13, 2))
        line(_poly([(8.5, 20.5), (15.5, 20.5)], False))
        line(_poly([(12, 17), (12, 20.5)], False))
    elif name == "audio":         # golfjes
        for x, h in ((4, 4), (8, 10), (12, 16), (16, 8), (20, 3)):
            line(_poly([(x, 12 - h / 2), (x, 12 + h / 2)], False))
    elif name == "subs":          # ondertitel-kader
        line(rr(3, 5, 18, 14, 3))
        line(_poly([(6.5, 13), (10.5, 13)], False))
        line(_poly([(12.5, 13), (17.5, 13)], False))
        line(_poly([(6.5, 16), (14, 16)], False))
    elif name == "zoom":          # hoeken naar buiten
        for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
            cx, cy = 12 - 8.5 * sx, 12 - 8.5 * sy
            line(_poly([(cx, cy + 5 * sy), (cx, cy), (cx + 5 * sx, cy)], False))
        line(rr(8.5, 8.5, 7, 7, 1.5))
    elif name == "rec":
        circ = QPainterPath()
        circ.addEllipse(QPointF(12, 12), 6, 6)
        fill(circ)
    elif name == "stop":
        fill(rr(6, 6, 12, 12, 2))
    elif name in ("vol", "mute"):
        fill(_poly([(3.5, 9.5), (7.5, 9.5), (12.5, 5), (12.5, 19), (7.5, 14.5), (3.5, 14.5)]))
        if name == "vol":
            line(_arc(13, 12, 4, -50, 100))
            line(_arc(13, 12, 7.5, -50, 100))
        else:
            line(_poly([(16, 9), (21, 15)], False))
            line(_poly([(21, 9), (16, 15)], False))
    elif name == "fs":            # volledig beeld verlaten: hoeken naar binnen
        for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
            cx, cy = 12 - 3.5 * sx, 12 - 3.5 * sy
            line(_poly([(cx, cy - 5 * sy), (cx, cy), (cx - 5 * sx, cy)], False))
    elif name == "set":           # tandwiel
        path = QPainterPath()
        n = 8
        for i in range(n * 2):
            a = math.pi * i / n
            r = 9 if i % 2 == 0 else 7
            a1, a2 = a - math.pi / (n * 2) * 0.55, a + math.pi / (n * 2) * 0.55
            for aa in (a1, a2):
                pt = QPointF(12 + r * math.cos(aa), 12 + r * math.sin(aa))
                if i == 0 and aa == a1:
                    path.moveTo(pt)
                else:
                    path.lineTo(pt)
        path.closeSubpath()
        line(path)
        c = QPainterPath()
        c.addEllipse(QPointF(12, 12), 2.8, 2.8)
        line(c)
    elif name == "home":
        line(_poly([(3.5, 11), (12, 4), (20.5, 11)], False))
        line(_poly([(6, 9.5), (6, 20), (18, 20), (18, 9.5)], False))
        line(_poly([(10, 20), (10, 14.5), (14, 14.5), (14, 20)], False))
    elif name == "quit":          # aan/uit
        line(_arc(12, 13, 8, 60, -300))
        line(_poly([(12, 3), (12, 12)], False))
    elif name == "tv":
        line(rr(2.5, 6, 19, 13, 2.5))
        line(_poly([(8, 2.5), (12, 6), (16, 2.5)], False))
        line(_poly([(8, 21.5), (16, 21.5)], False))
    elif name == "film":           # filmstrook
        line(rr(4, 3, 16, 18, 2))
        line(_poly([(8.5, 3), (8.5, 21)], False))
        line(_poly([(15.5, 3), (15.5, 21)], False))
        for y in (7.5, 12, 16.5):
            line(_poly([(4, y), (8.5, y)], False))
            line(_poly([(15.5, y), (20, y)], False))
    elif name == "series":         # gestapelde schermen met afspeelknop
        line(rr(3, 7, 15, 11, 2))
        line(_poly([(6, 4), (19, 4), (21, 6), (21, 15)], False))
        fill(_poly([(9, 10), (13.5, 12.5), (9, 15)]))
    elif name == "search":
        c = QPainterPath()
        c.addEllipse(QPointF(10.5, 10.5), 6.5, 6.5)
        line(c)
        line(_poly([(15.5, 15.5), (20.5, 20.5)], False))
    elif name == "recs":           # opname-symbool: ring met stip
        c = QPainterPath()
        c.addEllipse(QPointF(12, 12), 8.5, 8.5)
        line(c)
        d = QPainterPath()
        d.addEllipse(QPointF(12, 12), 3.8, 3.8)
        fill(d)
    elif name == "star":
        pts = []
        for k in range(10):
            a = -math.pi / 2 + k * math.pi / 5
            r = 9 if k % 2 == 0 else 4
            pts.append((12 + r * math.cos(a), 12.5 + r * math.sin(a)))
        line(_poly(pts))
    elif name == "starfill":
        pts = []
        for k in range(10):
            a = -math.pi / 2 + k * math.pi / 5
            r = 9 if k % 2 == 0 else 4
            pts.append((12 + r * math.cos(a), 12.5 + r * math.sin(a)))
        fill(_poly(pts))
    elif name == "moon":           # slaaptimer
        path = QPainterPath()
        path.arcMoveTo(QRectF(3.5, 3.5, 17, 17), 60)
        path.arcTo(QRectF(3.5, 3.5, 17, 17), 60, 270)
        path.arcTo(QRectF(9, 1.5, 13, 13), 300, -170)
        line(path)
    elif name == "bell":           # herinnering
        path = QPainterPath(QPointF(5, 17))
        path.lineTo(6.5, 15)
        path.lineTo(6.5, 10.5)
        path.arcTo(QRectF(6.5, 4.5, 11, 11), 180, -180)
        path.lineTo(17.5, 15)
        path.lineTo(19, 17)
        path.closeSubpath()
        line(path)
        line(_arc(12, 18.5, 2.2, 200, 140))
    elif name == "info":
        c = QPainterPath()
        c.addEllipse(QPointF(12, 12), 9, 9)
        line(c)
        line(_poly([(12, 11), (12, 16.5)], False))
        fill(rr(11, 6.8, 2, 2, 1))
    elif name == "clock":
        c = QPainterPath()
        c.addEllipse(QPointF(12, 12), 9, 9)
        line(c)
        line(_poly([(12, 7), (12, 12), (15.5, 14)], False))
    elif name == "check":
        line(_poly([(5, 12.5), (10, 17.5), (19, 7)], False))
    elif name == "close":
        line(_poly([(6, 6), (18, 18)], False))
        line(_poly([(18, 6), (6, 18)], False))
    elif name == "warn":
        line(_poly([(12, 3.5), (21, 19.5), (3, 19.5)]))
        line(_poly([(12, 9.5), (12, 14)], False))
        fill(rr(11, 15.8, 2, 2, 1))
    elif name == "user":
        c = QPainterPath()
        c.addEllipse(QPointF(12, 8.5), 3.8, 3.8)
        line(c)
        line(_arc(12, 21, 7.5, 20, 140))
    elif name == "menu":
        for y in (6.5, 12, 17.5):
            line(_poly([(4, y), (20, y)], False))
    elif name == "live":
        circ = QPainterPath()
        circ.addEllipse(QPointF(12, 12), 3.2, 3.2)
        fill(circ)
        line(_arc(12, 12, 7, 135, 90))
        line(_arc(12, 12, 7, -45, 90))
    elif name == "palette":        # uiterlijk / kleurthema
        path = QPainterPath()
        path.moveTo(12, 3.5)
        path.cubicTo(17.5, 3.5, 21, 7.2, 21, 11.5)
        path.cubicTo(21, 14.5, 18.6, 15.6, 16.6, 15.2)
        path.cubicTo(14.6, 14.8, 13.4, 16.4, 14.6, 18.2)
        path.cubicTo(15.6, 19.8, 14.4, 21, 12, 21)
        path.cubicTo(6.8, 21, 3, 17, 3, 12.2)
        path.cubicTo(3, 7.2, 7, 3.5, 12, 3.5)
        line(path)
        for x, y in ((8, 10), (11.5, 7.5), (15.5, 9), (7.5, 14.5)):
            d = QPainterPath()
            d.addEllipse(QPointF(x, y), 1.35, 1.35)
            fill(d)
    elif name == "help":
        c = QPainterPath()
        c.addEllipse(QPointF(12, 12), 9, 9)
        line(c)
        q = QPainterPath()
        q.arcMoveTo(QRectF(9, 6.5, 6, 6), 160)
        q.arcTo(QRectF(9, 6.5, 6, 6), 160, -250)
        q.lineTo(12, 13.8)
        line(q)
        fill(rr(11, 15.8, 2, 2, 1))
    elif name == "sparkle":        # beeldkwaliteit
        pts = []
        for k in range(8):
            a = -math.pi / 2 + k * math.pi / 4
            r = 8.5 if k % 2 == 0 else 2.6
            pts.append((11 + r * math.cos(a), 12.5 + r * math.sin(a)))
        line(_poly(pts))
        for x, y, r in ((19, 5, 1.6),):
            line(_poly([(x - r, y), (x + r, y)], False))
            line(_poly([(x, y - r), (x, y + r)], False))
    elif name == "folder":         # groepen
        line(_poly([(3, 7), (3, 18.5), (21, 18.5), (21, 8.5), (12, 8.5), (10, 5.5), (3, 5.5), (3, 7)], False))
        line(_poly([(3, 11), (21, 11)], False))
    elif name == "keyboard":       # sneltoetsen
        line(rr(2.5, 6, 19, 12.5, 2.5))
        for y in (9.6, 12.4):
            for x in (6, 9.3, 12.6, 16, 18.3 if y > 10 else 18.3):
                fill(rr(x - 0.9, y - 0.9, 1.8, 1.8, 0.5))
        line(_poly([(8, 15.6), (16, 15.6)], False))
    elif name == "trash":
        line(_poly([(4, 6.5), (20, 6.5)], False))
        line(_poly([(9.5, 6.5), (9.5, 4), (14.5, 4), (14.5, 6.5)], False))
        line(_poly([(6, 6.5), (7, 20), (17, 20), (18, 6.5)], False))
        line(_poly([(10, 10), (10, 16.5)], False))
        line(_poly([(14, 10), (14, 16.5)], False))
    elif name == "plus":
        line(_poly([(12, 5), (12, 19)], False))
        line(_poly([(5, 12), (19, 12)], False))
    elif name == "refresh":
        line(_arc(12, 12, 7.5, 30, 150))
        line(_arc(12, 12, 7.5, 210, 150))
        line(_poly([(18.6, 4.8), (18.6, 9), (14.4, 9)], False))
        line(_poly([(5.4, 19.2), (5.4, 15), (9.6, 15)], False))
    else:
        c = QPainterPath()
        c.addEllipse(QPointF(12, 12), 3, 3)
        fill(c)


def pixmap(name, color, size=24, dpr=2.0):
    px = int(size * dpr)
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = px / 24.0
    p.scale(s, s)
    pen = QPen(QColor(color), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    _draw(p, name)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


_CACHE = {}
_PM_CACHE = {}


def cached_pixmap(name, color, size):
    """Zelfde als pixmap(), maar bewaard: voor plekken die heel vaak opnieuw tekenen (TV-gids)."""
    key = (name, str(color), int(size))
    pm = _PM_CACHE.get(key)
    if pm is None:
        if len(_PM_CACHE) > 400:
            _PM_CACHE.clear()
        pm = _PM_CACHE[key] = pixmap(name, color, int(size))
    return pm


def icon(name, color, size=24):
    """Pictogram (bewaard, zodat wisselen bij hover niets kost)."""
    key = (name, str(color), int(size))
    ic = _CACHE.get(key)
    if ic is None:
        ic = _CACHE[key] = QIcon(pixmap(name, color, size))
    return ic


def menu_icon(name, normal, active, size=18):
    """Pictogram voor menu's en lijsten: licht, en donker op de witte pil van de gekozen regel."""
    key = ("menu", name, str(normal), str(active), int(size))
    ic = _CACHE.get(key)
    if ic is None:
        ic = QIcon()
        ic.addPixmap(pixmap(name, normal, size), QIcon.Normal)
        for mode in (QIcon.Active, QIcon.Selected):
            ic.addPixmap(pixmap(name, active, size), mode)
        _CACHE[key] = ic
    return ic


NAMES = ("play", "pause", "prev", "next", "nextep", "rew", "ff", "back", "fwd", "restart", "list", "guide",
         "guide2", "audio", "subs", "zoom", "rec", "stop", "vol", "mute", "fs", "set", "home", "quit", "live", "menu", "user", "tv", "film", "series", "search", "recs", "star", "starfill",
         "moon", "bell", "info", "clock", "check", "close", "warn", "palette", "help", "sparkle", "folder", "keyboard",
         "refresh", "trash", "plus")
