"""Beeld-ondertitels (PGS, van Blu-ray) voor ZoomTV DS. De speler vist de blokken uit de mkv (dssubs.MkvSubs); hier worden ze
pas uitgepakt als ze in beeld komen. Een blok = 'display set': PCS (wat staat waar), PDS (kleuren), ODS (plaatjes)."""
import bisect
import re


def parse(data):
    """-> dict met w, h, state, pal_id, objs [(id, x, y, uitsnede)], pals {id: {kleur: (Y, Cr, Cb, A)}}, imgs {id: (w, h, rle)}"""
    out, i, part = {"w": 0, "h": 0, "state": 0, "pal_id": 0, "objs": [], "pals": {}, "imgs": {}}, 0, {}
    while i + 3 <= len(data):
        t, n = data[i], int.from_bytes(data[i + 1:i + 3], "big")
        d = data[i + 3:i + 3 + n]
        i += 3 + n
        if t == 0x16 and len(d) >= 11:
            out["w"], out["h"] = int.from_bytes(d[:2], "big"), int.from_bytes(d[2:4], "big")
            out["state"], out["pal_id"] = d[7], d[9]
            k = 11
            for _ in range(d[10]):
                if k + 8 > len(d):
                    break
                x, y = int.from_bytes(d[k + 4:k + 6], "big"), int.from_bytes(d[k + 6:k + 8], "big")
                crop = None
                if d[k + 3] & 0x80 and k + 16 <= len(d):
                    crop = tuple(int.from_bytes(d[k + 8 + 2 * c:k + 10 + 2 * c], "big") for c in range(4))
                out["objs"].append((int.from_bytes(d[k:k + 2], "big"), x, y, crop))
                k += 16 if crop else 8
        elif t == 0x14 and len(d) >= 2:
            out["pals"].setdefault(d[0], {}).update({d[k]: tuple(d[k + 1:k + 5]) for k in range(2, len(d) - 4, 5)})
        elif t == 0x15 and len(d) >= 4:
            oid = int.from_bytes(d[:2], "big")
            if d[3] & 0x80 and len(d) >= 11:
                part[oid] = [int.from_bytes(d[7:9], "big"), int.from_bytes(d[9:11], "big"), bytearray(d[11:])]
            elif oid in part:
                part[oid][2] += d[4:]
            if oid in part:
                w, h, rle = part[oid]
                out["imgs"][oid] = (w, h, bytes(rle))
        elif t == 0x80:
            break
    return out


def unpack(rle, w, h):
    """RLE -> w*h bytes met kleurnummers"""
    out, i, n = bytearray(), 0, len(rle)
    end = w
    size = w * h
    while i < n and len(out) < size:
        b = rle[i]
        i += 1
        if b:
            out.append(b)
            continue
        if i >= n:
            break
        f = rle[i]
        i += 1
        if f == 0:                                      # einde regel
            if len(out) < end:
                out += b"\0" * (end - len(out))
            else:
                del out[end:]
            end += w
            continue
        ln = f & 0x3F
        if f & 0x40 and i < n:
            ln = ln << 8 | rle[i]
            i += 1
        c = 0
        if f & 0x80 and i < n:
            c = rle[i]
            i += 1
        out += bytes((c,)) * ln
    return bytes(out[:size]).ljust(size, b"\0")


def argb(pal, hd):
    """256 kleuren als ARGB (Y, Cr, Cb met beperkt bereik; HD = BT.709, SD = BT.601)"""
    kr, kb = (0.2126, 0.0722) if hd else (0.299, 0.114)
    out = [0] * 256
    for k, (y, cr, cb, a) in pal.items():
        yy, r_, b_ = (y - 16) / 219, (cr - 128) / 224, (cb - 128) / 224
        r, b = yy + 2 * (1 - kr) * r_, yy + 2 * (1 - kb) * b_
        g = (yy - kr * r - kb * b) / (1 - kr - kb)
        r, g, b = (max(0, min(255, round(v * 255))) for v in (r, g, b))
        out[k] = a << 24 | r << 16 | g << 8 | b
    return out


class Track:
    """Alle blokken van één spoor op tijd; at() geeft wat er op een moment in beeld hoort."""

    def __init__(self):
        self.t, self.raw, self.cache = [], [], (None, None)

    def add(self, t, data):
        i = bisect.bisect_left(self.t, t)
        if i < len(self.t) and self.t[i] == t and self.raw[i] == data:
            return
        self.t.insert(i, t)
        self.raw.insert(i, data)
        self.cache = (None, None)

    def at(self, pos):
        """-> (sleutel, breedte, hoogte, [(x, y, w, h, kleurnummers, kleuren)]) of None"""
        i = bisect.bisect_right(self.t, pos) - 1
        if i < 0 or pos - self.t[i] > 30:               # niet eindeloos blijven staan als het 'weg'-blok ontbreekt
            return None
        if self.cache[0] != i:
            self.cache = (i, self._build(i))
        return self.cache[1]

    def _build(self, i):
        last = parse(self.raw[i])
        if not last["objs"]:
            return None
        pals, imgs, k = dict(last["pals"]), dict(last["imgs"]), i
        while not last["state"] & 0xC0 and k > 0 and i - k < 30:       # vervolg: plaatjes en kleuren van eerdere blokken
            k -= 1
            p = parse(self.raw[k])
            for num, pal in p["pals"].items():
                pals[num] = {**pal, **pals.get(num, {})}
            for num, im in p["imgs"].items():
                imgs.setdefault(num, im)
            if p["state"] & 0xC0:
                break
        col = argb(pals.get(last["pal_id"], {}), last["h"] >= 720)
        out = []
        for oid, x, y, crop in last["objs"]:
            if oid not in imgs:
                continue
            w, h, rle = imgs[oid]
            if not (0 < w <= 4096 and 0 < h <= 2304):
                continue
            px = unpack(rle, w, h)
            if crop and crop[2] and crop[3]:
                cx, cy, cw, ch = crop
                cw, ch = min(cw, w - cx), min(ch, h - cy)
                if cw <= 0 or ch <= 0:
                    continue
                px = b"".join(px[(cy + r) * w + cx:(cy + r) * w + cx + cw] for r in range(ch))
                w, h = cw, ch
            out.append((x, y, w, h, px, col))
        return (i, last["w"], last["h"], out) if out else None


FORCED = re.compile(r"forced|geforceerd", re.I)


def place(objs, cw, ch, rect, win, bar, size=1.0):
    """Waar de plaatjes komen: rect = beeld (x, y, b, h) in het venster, win = (b, h), bar = hoogte van de balk onderin.
    De film kan bijgesneden zijn (3840x1600) terwijl de ondertitel voor 1920x1080 gemaakt is: dan telt het midden."""
    W, H = win
    vw = min(rect[2], W)
    s = min(vw / cw, (H * 1.02) / ch if ch * vw / cw > H * 1.4 else 9) * size
    mx, my = W / 2, rect[1] + rect[3] / 2
    out = []
    for x, y, w, h, *_ in objs:
        px = mx + (x + w / 2 - cw / 2) * s / size - w * s / 2
        cy = my + (y + h / 2 - ch / 2) * s / size
        py = cy - h * s / 2
        out.append([px, py, w * s, h * s])
    low = H - bar - H * 0.02
    over = max((o[1] + o[3] for o in out), default=0) - low
    if over > 0:                                        # alles samen omhoog, zodat regels bij elkaar blijven
        for o in out:
            o[1] -= over
    under = min((o[1] for o in out), default=0) - H * 0.01
    if under < 0:
        for o in out:
            o[1] -= under
    return out
