"""Korte meldingen linksboven in beeld voor ZoomTV DS ("Superzoom 30%", "Zoom gereset", "Opname gestart").
In ZoomTV tekent mpv die (show-text); hier een eigen laagje in dezelfde stijl als de andere OSD's."""
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFontMetrics

from osd import OsdWindow


class MessageOsd(OsdWindow):
    LAYOUT_KEY, LAYOUT_LABEL = "melding", "Korte meldingen"

    def __init__(self, main):
        super().__init__(main)
        self.text = ""

    def message(self, text, ms=2000):
        self.text = str(text).strip()
        if self.text:
            self.pop(max(600, int(ms)))
        else:
            self.fade_out()

    def place(self):
        vr, s = self.vrect(), self.sc()
        fm = QFontMetrics(self.font(13, True))
        r = fm.boundingRect(QRect(0, 0, int(vr.width() * 0.6), 10000), Qt.TextWordWrap, self.text)
        y = vr.y() + int(24 * s)
        for n in ("topnav", "status_osd"):              # niet over de bovenbalk of 'REC / PAUZE' heen
            o = getattr(self.main, n, None)
            if o is not None and o.isVisible() and not o._hiding:
                y += o.height() + (int(8 * s) if n == "status_osd" else 0)
        self.setGeometry(vr.x() + int(24 * s), y, r.width() + int(36 * s), r.height() + int(20 * s))

    def _paint(self, p):
        s = self.sc()
        self.panel(p, self.rect().adjusted(1, 1, -1, -1), 10 * s)
        p.setFont(self.font(13, True))
        p.setPen(QColor("white"))
        p.drawText(self.rect().adjusted(int(18 * s), int(10 * s), 0, -int(10 * s)), Qt.TextWordWrap | Qt.AlignVCenter, self.text)
