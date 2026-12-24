"""Beeld-ondertitels van dvd (VobSub in mkv) voor ZoomTV DS. Zelfde vorm als dspgs.Track: blokken bewaren, pas uitpakken in beeld.
Een blok = één ondertitel: grootte, plaatjes per beeldlijn-helft (4 kleuren), en opdrachten met kleur, plek, begin en eind."""
import bisect
import re


def header(text):
    """De .idx-tekst uit de mkv -> (breedte, hoogte, 16 kleuren als 0xRRGGBB)"""
    m = re.search(r"^\s*size:\s*(\d+)\s*x\s*(\d+)", text, re.M | re.I)
    w, h = (int(m[1]), int(m[2])) if m else (720, 576)
    m = re.search(r"^\s*palette:\s*(.+)$", text, re.M | re.I)
    pal = [int(c, 16) & 0xFFFFFF for c in re.findall(r"[0-9a-fA-F]{6}", m[1])][:16] if m else []
    if not (0 < w <= 4096 and 0 < h <= 2304):
        w, h = 720, 576
    return w, h, pal or [0x000000, 0xFFFFFF, 0x808080] + [0xFFFFFF] * 13


def _lines(d, at, w, h):
    """Eén helft van het plaatje: h regels van w kleurnummers (0-3)"""
    out, i, end = [], at * 2, len(d) * 2

    def nib():
        nonlocal i
        v = d[i >> 1] >> 4 if not i & 1 else d[i >> 1] & 15
        i += 1
        return v
    for _ in range(h):
        row = bytearray()
        while len(row) < w and i < end:
            v = nib()
            for lim in (4, 16, 64):
                if v < lim and i < end:
                    v = v << 4 | nib()
                else:
                    break
            row += bytes((v & 3,)) * ((v >> 2) or w - len(row))
        i += i & 1                                      # elke regel begint op een hele byte
        out.append(bytes(row[:w]).ljust(w, b"\0"))
    return out


def parse(d, pal):
    """-> [(vanaf s, x, y, w, h, kleurnummers, kleuren) of (vanaf s, None)] : wat er na dit blok wanneer in beeld staat"""
    if len(d) < 6:
        return []
    cols, alpha, box, offs, out = [0, 1, 2, 3], [0, 15, 15, 15], None, None, []
    i, seen = int.from_bytes(d[2:4], "big"), set()
    while i + 4 <= len(d) and i not in seen:
        seen.add(i)
        t, nxt, k, show, change = int.from_bytes(d[i:i + 2], "big") * 1024 / 90000, int.from_bytes(d[i + 2:i + 4], "big"), i + 4, None, False
        while k < len(d) and d[k] != 0xFF:
            c, a = d[k], d[k + 1:k + 7]
            k += 1
            if c in (0, 1):
                show = True
            elif c == 2:
                show = False
            elif c in (3, 4) and len(a) >= 2:
                v = [a[1] & 15, a[1] >> 4, a[0] & 15, a[0] >> 4]            # kleur 0 (achtergrond) staat achteraan
                cols, alpha, change = (v, alpha, True) if c == 3 else (cols, v, True)
                k += 2
            elif c == 5 and len(a) >= 6:
                x1, x2 = a[0] << 4 | a[1] >> 4, (a[1] & 15) << 8 | a[2]
                y1, y2 = a[3] << 4 | a[4] >> 4, (a[4] & 15) << 8 | a[5]
                box = (x1, y1, x2 - x1 + 1, y2 - y1 + 1)
                k += 6
            elif c == 6 and len(a) >= 4:
                offs = int.from_bytes(a[:2], "big"), int.from_bytes(a[2:4], "big")
                k += 4
            elif c == 7 and len(a) >= 2:
                k += max(2, int.from_bytes(a[:2], "big"))
            else:
                break
        on = bool(out and out[-1][1] is not None)
        if show is False:
            out.append((t, None))
        elif (show or change and on) and box and offs and 0 < box[2] <= 4096 and 0 < box[3] <= 2304:
            x, y, w, h = box
            if on and out[-1][3:5] == (w, h):
                px = out[-1][5]                         # alleen de kleur verandert (in- of uitfaden)
            else:
                even, odd = _lines(d, offs[0], w, (h + 1) // 2), _lines(d, offs[1], w, h // 2)
                px = b"".join((odd if r & 1 else even)[r >> 1] for r in range(h))
            pals = [alpha[n] * 17 << 24 | (pal[cols[n]] if cols[n] < len(pal) else 0) for n in range(4)] + [0] * 252
            out.append((t, x, y, w, h, px, pals))
        if nxt == i or nxt < 4:
            break
        i = nxt
    return out


class Track:
    def __init__(self, text=""):
        self.w, self.h, self.pal = header(text)
        self.t, self.raw, self.cache = [], [], (None, None)

    def add(self, t, data):
        i = bisect.bisect_left(self.t, t)
        if i < len(self.t) and self.t[i] == t and self.raw[i] == data:
            return
        self.t.insert(i, t)
        self.raw.insert(i, data)
        self.cache = (None, None)

    def at(self, pos):
        """Als dspgs.Track.at, met achteraan "dvd": beeldpunten zijn niet vierkant"""
        i = bisect.bisect_right(self.t, pos) - 1
        if i < 0 or pos - self.t[i] > 30:
            return None
        if self.cache[0] != i:
            self.cache = (i, parse(self.raw[i], self.pal))
        hit = None
        for n, e in enumerate(self.cache[1]):
            if e[0] <= pos - self.t[i] + 0.001:
                hit = (n, e)
        if hit is None or hit[1][1] is None or pos - self.t[i] > 10 and self.cache[1][-1][1] is not None:
            return None
        return ((i, hit[0]), self.w, self.h, [hit[1][1:]], "dvd")


def shape(w, h, va):
    """Factor voor de hoogte zodat 720x576 / 720x480 (ingedrukt) de vorm van een 16:9- of 4:3-beeld krijgt."""
    if w not in (704, 720) or h not in (480, 576):
        return 1.0
    return w / (16 / 9 if va > 1.45 else 4 / 3) / h
