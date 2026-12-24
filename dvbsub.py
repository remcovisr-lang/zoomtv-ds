"""DVB-ondertitels (plaatjes in de tv-stream, ETSI EN 300 743) voor ZoomTV DS. Geen Qt; draait in het speler-proces."""


def _default(depth):
    out = []
    for i in range(1 << depth):
        if depth == 2:
            out.append((0, 0xFFFFFFFF, 0xFF000000, 0xFF7F7F7F)[i])
        elif depth == 4:
            f = 255 if i < 8 else 127
            out.append(0xFF000000 | (f if i & 1 else 0) << 16 | (f if i & 2 else 0) << 8 | (f if i & 4 else 0) if i else 0)
        elif i < 8:
            out.append(0x40000000 | (255 if i & 1 else 0) << 16 | (255 if i & 2 else 0) << 8 | (255 if i & 4 else 0) if i else 0)
        else:
            m, lo, hi, base = i & 0x88, 85, 170, 0
            a = 255 if m in (0, 0x80, 0x88) else 127
            if m == 0x80:
                base = 127
            if m in (0x80, 0x88):
                lo, hi = 43, 85
            c = [base + (lo if i >> k & 1 else 0) + (hi if i >> (k + 4) & 1 else 0) for k in range(3)]
            out.append(a << 24 | min(255, c[0]) << 16 | min(255, c[1]) << 8 | min(255, c[2]))
    return out


DEF = {2: _default(2), 4: _default(4), 8: _default(8)}


class _Bits:
    def __init__(self, d, i):
        self.d, self.p = d, i * 8

    def u(self, n):
        v = 0
        for _ in range(n):
            b = self.p >> 3
            v = v << 1 | (self.d[b] >> (7 - (self.p & 7)) & 1 if b < len(self.d) else 0)
            self.p += 1
        return v

    def end(self):
        return self.p + 7 >> 3


def _run(b, bits):
    """-> (aantal, kleur) of None aan het einde van de reeks"""
    v = b.u(bits)
    if v:
        return 1, v
    if bits == 2:
        if b.u(1):
            n = b.u(3) + 3
            return n, b.u(2)
        if b.u(1):
            return 1, 0
        s = b.u(2)
        if s == 0:
            return None
        if s == 1:
            return 2, 0
        n = b.u(4) + 12 if s == 2 else b.u(8) + 29
        return n, b.u(2)
    if bits == 4:
        if not b.u(1):
            n = b.u(3)
            return (n + 2, 0) if n else None
        if not b.u(1):
            n = b.u(2) + 4
            return n, b.u(4)
        s = b.u(2)
        if s < 2:
            return s + 1, 0
        n = b.u(4) + 9 if s == 2 else b.u(8) + 25
        return n, b.u(4)
    if not b.u(1):
        n = b.u(7)
        return (n, 0) if n else None
    n = b.u(7)
    return n, b.u(8)


class Decoder:
    """feed(PES-inhoud, tijd) -> on_show(tijd, einde, breedte, hoogte, [(x, y, w, h, beeldpunten, 256 kleuren)])"""

    def __init__(self, page, anc, on_show):
        self.page, self.anc, self.on_show = page, anc, on_show
        self.size = (720, 576)
        self._reset()

    def _reset(self):
        self.regions, self.cluts, self.objects, self.shown, self.ready, self.timeout = {}, {}, {}, [], False, 30

    def feed(self, d, t):
        if len(d) < 3 or d[0] != 0x20 or d[1] != 0:
            return
        i, any_page = 2, False
        while i + 6 <= len(d) and d[i] == 0x0F:
            typ, page, n = d[i + 1], d[i + 2] << 8 | d[i + 3], d[i + 4] << 8 | d[i + 5]
            s = d[i + 6:i + 6 + n]
            i += 6 + n
            if page not in (self.page, self.anc):
                continue
            try:
                if typ == 0x10:
                    any_page = self._pcs(s) or any_page
                elif typ == 0x11:
                    self._region(s)
                elif typ == 0x12:
                    self._clut(s)
                elif typ == 0x13:
                    self._object(s)
                elif typ == 0x14 and len(s) >= 5:
                    self.size = (s[1] << 8 | s[2]) + 1, (s[3] << 8 | s[4]) + 1
            except IndexError:
                pass
        if any_page and self.ready:
            self._show(t)

    def _pcs(self, s):
        if s[1] >> 2 & 3:
            t = self.timeout
            self._reset()
            self.timeout, self.ready = t, True
        self.timeout = s[0] or 30
        self.shown = [(s[k], s[k + 2] << 8 | s[k + 3], s[k + 4] << 8 | s[k + 5]) for k in range(2, len(s) - 5, 6)]
        return True

    def _region(self, s):
        rid, fill = s[0], s[1] >> 3 & 1
        w, h = s[2] << 8 | s[3], s[4] << 8 | s[5]
        depth = {1: 2, 2: 4, 3: 8}.get(s[6] >> 2 & 7, 4)
        if not (0 < w <= 1920 and 0 < h <= 1088):
            return
        bg = s[8] if depth == 8 else s[9] >> 4 if depth == 4 else s[9] >> 2 & 3
        old = self.regions.get(rid)
        if old is None or old["w"] != w or old["h"] != h:
            old = self.regions[rid] = {"w": w, "h": h, "px": bytearray(w * h)}
            fill = 1
        if fill:
            old["px"][:] = bytes((bg,)) * (w * h)
        old.update(depth=depth, clut=s[7], objs=[])
        k = 10
        while k + 6 <= len(s):
            oid, typ = s[k] << 8 | s[k + 1], s[k + 2] >> 6
            x, y = (s[k + 2] & 15) << 8 | s[k + 3], (s[k + 4] & 15) << 8 | s[k + 5]
            old["objs"].append((oid, x, y))
            if oid in self.objects:
                self._draw(old, x, y, *self.objects[oid])
            k += 8 if typ in (1, 2) else 6

    def _clut(self, s):
        c = self.cluts.setdefault(s[0], {2: list(DEF[2]), 4: list(DEF[4]), 8: list(DEF[8])})
        k = 2
        while k + 4 <= len(s):
            e, f = s[k], s[k + 1]
            if f & 1:
                y, cr, cb, tr = s[k + 2:k + 6]
                k += 6
            else:
                v = s[k + 2] << 8 | s[k + 3]
                y, cr, cb, tr = (v >> 10) << 2, (v >> 6 & 15) << 4, (v >> 2 & 15) << 4, (v & 3) << 6 | (0x3F if v & 3 == 3 else 0)
                k += 4
            if y == 0:
                col = 0
            else:
                r = 1.164 * (y - 16) + 1.596 * (cr - 128)
                g = 1.164 * (y - 16) - 0.813 * (cr - 128) - 0.391 * (cb - 128)
                b = 1.164 * (y - 16) + 2.018 * (cb - 128)
                r, g, b = (max(0, min(255, round(v))) for v in (r, g, b))
                col = 255 - tr << 24 | r << 16 | g << 8 | b
            for bit, depth in ((0x80, 2), (0x40, 4), (0x20, 8)):
                if f & bit and e < 1 << depth:
                    c[depth][e] = col

    def _object(self, s):
        oid, coding, keep = s[0] << 8 | s[1], s[2] >> 2 & 3, s[2] >> 1 & 1
        if coding:
            return
        a, b = s[3] << 8 | s[4], s[5] << 8 | s[6]
        top = s[7:7 + a]
        self.objects[oid] = (top, s[7 + a:7 + a + b] if b else top, keep)
        for r in self.regions.values():
            for o, x, y in r.get("objs", ()):
                if o == oid:
                    self._draw(r, x, y, *self.objects[oid])

    def _draw(self, r, x0, y0, top, bottom, keep):
        w, h, px, depth = r["w"], r["h"], r["px"], r["depth"]
        for field, d in ((0, top), (1, bottom)):
            x, y, i = x0, y0 + field, 0
            m24, m28, m48 = [0, 7, 8, 15], [0, 0x77, 0x88, 0xFF], [k * 17 for k in range(16)]
            while i < len(d):
                t = d[i]
                i += 1
                if t == 0xF0:
                    x, y = x0, y + 2
                elif t == 0x20:
                    m24 = [d[i] >> 4, d[i] & 15, d[i + 1] >> 4, d[i + 1] & 15]
                    i += 2
                elif t == 0x21:
                    m28 = list(d[i:i + 4])
                    i += 4
                elif t == 0x22:
                    m48 = list(d[i:i + 16])
                    i += 16
                elif t in (0x10, 0x11, 0x12):
                    bits = {0x10: 2, 0x11: 4, 0x12: 8}[t]
                    m = None if bits >= depth else m24 if depth == 4 else m28 if bits == 2 else m48
                    b = _Bits(d, i)
                    while b.p >> 3 < len(d):
                        run = _run(b, bits)
                        if run is None:
                            break
                        n, c = run
                        if y < h and x < w and not (keep and c == 1):
                            n2 = min(n, w - x)
                            px[y * w + x:y * w + x + n2] = bytes((m[c] if m else c,)) * n2
                        x += n
                        if bits == 8 and x >= w and d[b.p >> 3:(b.p >> 3) + 1] == b"\0" and d[(b.p >> 3) + 1:(b.p >> 3) + 2] != b"\0":
                            b.p += 8                    # ffmpeg sluit een volle regel met één nul af in plaats van twee
                            break
                    i = b.end()
                elif t:
                    break

    def _show(self, t):
        out = []
        for rid, x, y in self.shown:
            r = self.regions.get(rid)
            if r is None:
                continue
            col = self.cluts.get(r["clut"], DEF)[r["depth"]]
            see = bytes(1 if c >> 24 else 0 for c in col).ljust(256, b"\0")
            vis = bytes(r["px"]).translate(see)
            if 1 not in vis:
                continue                                # leeg vak
            w = r["w"]
            a, b = vis.index(1) // w, vis.rindex(1) // w + 1        # lege regels boven en onder weg
            out.append((x, y + a, w, b - a, bytes(r["px"][a * w:b * w]), list(col)))
        self.on_show(t, t + self.timeout, *self.size, out)
