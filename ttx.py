"""Teletekst voor ZoomTV DS (ETSI EN 300 706 / EN 300 472): pagina's uit de tv-stream, en ondertitels (pagina 888) daaruit.
Geen Qt, draait in het speler-proces; draw-gegevens (raster) worden in het venster gebruikt."""
import unicodedata

REV = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def _ham84():
    t = [-1] * 256
    for d in range(16):
        d1, d2, d3, d4 = d & 1, d >> 1 & 1, d >> 2 & 1, d >> 3 & 1
        p1, p2, p3 = 1 ^ d1 ^ d3 ^ d4, 1 ^ d1 ^ d2 ^ d4, 1 ^ d1 ^ d2 ^ d3
        p4 = 1 ^ p1 ^ d1 ^ p2 ^ d2 ^ p3 ^ d3 ^ d4
        c = p1 | d1 << 1 | p2 << 2 | d2 << 3 | p3 << 4 | d3 << 5 | p4 << 6 | d4 << 7
        t[c] = d
        for b in range(8):
            t[c ^ 1 << b] = d                       # één fout bitje herstellen
    return t


HAM = _ham84()
PAR = [i & 0x7F if bin(i).count("1") & 1 else 0x20 for i in range(256)]
# plek 0x23 0x24 0x40 0x5B-0x60 0x7B-0x7E per taalgroep (C12 C13 C14)
_POS = (0x23, 0x24, 0x40, 0x5B, 0x5C, 0x5D, 0x5E, 0x5F, 0x60, 0x7B, 0x7C, 0x7D, 0x7E)
_NAT = ("£$@←½→↑#—¼‖¾÷", "#$§ÄÖÜ^_°äöüß", "#¤ÉÄÖÅÜ_éäöåü", "£$é°ç→↑#ùàòèì", "éïàëêùî#èâôûç", "ç$¡áéíóú¿üñèà", "#ůčťžýířéáěúš",
        "£$@←½→↑#—¼‖¾÷")
_G2 = (" ¡¢£$¥#§¤‘“«←↑→↓" "°±²³×µ¶·÷’”»¼½¾¿" " ̧̨̣̲̀́̂̃̄̆̇̈̊̋̌" "―¹®©™♪₠‰α   ⅛⅜⅝⅞"
       "ΩÆĐªĦ ĲĿŁØŒºÞŦŊŉ" "ĸæđðħıĳŀłøœßþŧŋ■")
_DIA = ("", "\u0300", "\u0301", "\u0302", "\u0303", "\u0304", "\u0306", "\u0307", "\u0308", "\u0323", "\u030A", "\u0327",
        "\u0338", "\u030B", "\u0328", "\u030C")


def g0(code, nat):
    if code == 0x7F:
        return "■"
    if code in _POS:
        return _NAT[nat][_POS.index(code)]
    return chr(code)


def _triplet(b):
    v = (b[0] >> 2 & 1) | (b[0] >> 4 & 7) << 1 | (b[1] & 0x7F) << 4 | (b[2] & 0x7F) << 11
    return v & 0x3F, v >> 6 & 0x1F, v >> 11 & 0x7F


class Page:
    def __init__(self, num, sub, nat, flags, t):
        self.num, self.sub, self.nat, self.flags, self.t = num, sub, nat, flags, t        # num: 0x100-0x8FF
        self.rows, self.extra, self.links, self.dirty = {}, {}, [], True

    def raw(self):
        return b"".join(bytes(self.rows.get(r, b" " * 40)) for r in range(25))


class Decoder:
    """feed(blok, tijd): inhoud van één PES. on_page(Page) bij elke bijgewerkte pagina."""

    def __init__(self, on_page):
        self.on_page, self.old, self.cur = on_page, {}, [None] * 9      # per magazijn (1-8) de pagina waar nu regels voor komen

    def feed(self, d, t):
        i = 1 if d and 0x10 <= d[0] <= 0x1F else 0
        while i + 2 <= len(d):
            typ, n = d[i], d[i + 1]
            if typ in (2, 3) and n >= 44 and i + 46 <= len(d):
                self.line(d[i + 4:i + 46].translate(REV), t)
            i += 2 + n
        for p in self.cur:                              # compleet of niet: laten zien wat er is
            self._out(p)

    def _out(self, p):
        if p is not None and p.dirty:
            p.dirty = False
            self.on_page(p)

    def line(self, b, t):
        lo, hi = HAM[b[0]], HAM[b[1]]
        if lo < 0 or hi < 0:
            return
        mag, row = (lo & 7) or 8, lo >> 3 | hi << 1
        if row == 0:
            h = [HAM[x] for x in b[2:10]]
            if min(h) < 0:
                return
            if h[7] & 1:                                # serieel: elke kop sluit elke pagina af
                for m in range(1, 9):
                    self._out(self.cur[m])
                    self.cur[m] = None
            self._out(self.cur[mag])
            num = mag << 8 | h[1] << 4 | h[0]
            if h[0] > 9 or h[1] > 9:                    # geen gewone pagina (tijdvulling, FF)
                self.cur[mag] = None
                return
            sub = h[2] | (h[3] & 7) << 4 | h[4] << 8 | (h[5] & 3) << 12
            nat = (h[7] >> 1 & 1) << 2 | (h[7] >> 2 & 1) << 1 | h[7] >> 3 & 1
            p = self.cur[mag] = Page(num, sub, nat, {"erase": bool(h[3] & 8), "news": bool(h[5] & 4), "sub": bool(h[5] & 8)}, t)
            old = self.old.get((num, sub))
            if old is not None and not p.flags["erase"]:
                p.rows.update(old.rows)                 # zonder 'wissen' blijven niet verstuurde regels staan
            self.old[(num, sub)] = p
            p.rows[0] = bytes(8 * [0x20]) + bytes(PAR[x] for x in b[10:42])
            return
        p = self.cur[mag]
        if p is None:
            return
        if row <= 24:
            p.rows[row] = bytes(PAR[x] for x in b[2:42])
            p.dirty = True
        elif row == 26:
            self._x26(p, b)
        elif row == 27 and HAM[b[2]] == 0:
            self._x27(p, b, mag)

    @staticmethod
    def _x26(p, b):
        r = getattr(p, "at_row", None)
        for k in range(13):
            adr, mode, data = _triplet(b[3 + 3 * k:6 + 3 * k])
            if adr >= 40:
                if mode == 4:
                    r = 24 if adr == 40 else adr - 40
                elif mode == 0x1F:
                    break
            elif r is not None:
                ch = None
                if mode == 0x0F and data >= 0x20:
                    ch = _G2[data - 0x20]
                elif mode >= 0x10 and data >= 0x20:
                    ch = unicodedata.normalize("NFC", ("@" if data == 0x2A else chr(data)) + _DIA[mode - 0x10])
                if ch and ch.strip():
                    p.extra[(r, adr)] = ch
                    p.dirty = True
        p.at_row = r

    @staticmethod
    def _x27(p, b, mag):
        out = []
        for k in range(6):
            h = [HAM[x] for x in b[3 + 6 * k:9 + 6 * k]]
            if min(h) < 0:
                return
            m = (mag & 7) ^ (h[3] >> 3 & 1 | (h[5] >> 2 & 3) << 1)
            out.append((m or 8) << 8 | h[1] << 4 | h[0] if h[0] < 10 and h[1] < 10 else 0)
        p.links = out


def grid(raw, nat, extra):
    """Teletekst-pagina -> 25 regels van 40 vakjes (teken, voor, achter, soort). Kleuren 0-7; soort: 0 tekst, 1 blokjes,
    2 losse blokjes; +4 = dubbele hoogte, +8 = verborgen. Teken bij blokjes = code 0x20-0x7F."""
    rows, skip = [], False
    for r in range(25):
        line, out = raw[r * 40:r * 40 + 40], []
        if skip:                                        # onderste helft van een regel met dubbele hoogte
            rows.append([(" ", 7, bg, 16) for _c, _f, bg, _k in rows[-1]])
            skip = False
            continue
        fg, bg, mos, sep, dbl, hold, held, hid, any_d = 7, 0, False, False, 0, False, (0x20, 1), 0, False
        for c in range(40):
            v = line[c]
            if v == 0x0C:
                dbl = 0
            elif v == 0x1C:
                bg = 0
            elif v == 0x1D:
                bg = fg
            elif v == 0x18:
                hid = 8
            elif v == 0x19:
                sep = False
            elif v == 0x1A:
                sep = True
            elif v == 0x1E:
                hold = True
            if v < 0x20:
                cell = (held[0], fg, bg, held[1] | dbl | hid) if hold and mos else (" ", fg, bg, dbl | hid)
                if v <= 7:
                    fg, mos, hid = v, False, 0
                elif 0x10 <= v <= 0x17:
                    fg, mos, hid = v - 0x10, True, 0
                elif v in (0x0D, 0x0F) and 0 < r < 23:
                    dbl, any_d = 4, True
                elif v == 0x1F:
                    hold = False
                if v <= 7 or v == 0x0C or v == 0x0D:
                    held = (0x20, 1)
            elif mos and (v & 0x20):
                held = (v, 2 if sep else 1)
                cell = (v, fg, bg, held[1] | dbl | hid)
            else:
                cell = (extra.get((r, c)) or g0(v, nat), fg, bg, dbl | hid)
            if (r, c) in extra and v >= 0x20:
                cell = (extra[(r, c)], fg, bg, dbl | hid)
            out.append(cell)
        rows.append(out)
        skip = any_d
    return rows


def subtitle(p):
    """Ondertitelpagina -> tekst zoals dssubs die tekent: regels, met \\x02<kleur> vooraan bij een andere kleur dan wit. '' = leeg."""
    out, tops = [], []
    raw = p.raw()
    boxed = 0x0B in raw[40:]
    skip = False
    for r in range(1, 24):
        line = raw[r * 40:r * 40 + 40]
        if skip:
            skip = False
            continue
        skip = 0x0D in line
        box, fg, first, text = not boxed, 7, None, ""
        for c, v in enumerate(line):
            if v == 0x0B:
                box = True
            elif v == 0x0A:
                box = False
            elif v <= 7:
                fg = v
            if not box or v < 0x20:
                text += " "
                continue
            ch = p.extra.get((r, c)) or g0(v, p.nat)
            if ch != " " and first is None:
                first = fg
            text += ch
        text = " ".join(text.split())
        if text:
            out.append((f"\x02{first}" if first not in (7, None, 0) else "") + text)
            tops.append(r)
    return "\n".join(out), bool(tops) and max(tops) < 12
