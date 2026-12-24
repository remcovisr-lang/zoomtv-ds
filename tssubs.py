"""Vist ondertitels en teletekst uit een live tv-stream (draait mee in tsrelay.Live, kost geen extra verbinding)."""
import dvbsub
import ttx


def streams(pmt):
    """PMT-sectie -> [(soort, pid, taal, type, extra)]; extra = teletekstpagina of (pagina, hulppagina)"""
    out, i = [], 12 + ((pmt[10] & 15) << 8 | pmt[11])
    while i + 5 <= len(pmt):
        typ, pid, n = pmt[i], (pmt[i + 1] & 31) << 8 | pmt[i + 2], (pmt[i + 3] & 15) << 8 | pmt[i + 4]
        d, i = pmt[i + 5:i + 5 + n], i + 5 + n
        k = 0
        while typ == 6 and k + 2 <= len(d):
            tag, ln = d[k], d[k + 1]
            e = d[k + 2:k + 2 + ln]
            k += 2 + ln
            if tag == 0x56:
                out.append(("ttx", pid, "", 0, 0))
                for q in range(0, len(e) - 4, 5):
                    num = ((e[q + 3] & 7) or 8) << 8 | e[q + 4]
                    out.append(("ttxpag", pid, e[q:q + 3].decode("latin-1"), e[q + 3] >> 3, num))
            elif tag == 0x59:
                for q in range(0, len(e) - 7, 8):
                    out.append(("dvb", pid, e[q:q + 3].decode("latin-1"), e[q + 3], (e[q + 4] << 8 | e[q + 5], e[q + 6] << 8 | e[q + 7])))
    return out


class TsSubs:
    """on_tracks([...]), on_live(nummer, tijd, inhoud), on_page(ttx.Page)"""

    def __init__(self, pmt, index, on_tracks, on_live, on_page, log):
        self.index, self.on_tracks, self.on_live, self.on_page = index, on_tracks, on_live, on_page
        self.rest, self.pes, self.dec, self.known, self.last = b"", {}, {}, {}, {}
        tracks, seen = [], []
        for kind, pid, lang, typ, x in streams(pmt):
            if kind == "ttx" and pid not in self.dec:
                self.dec[pid] = [ttx.Decoder(lambda p, pid=pid: self._page(pid, p))]
                seen.append("teletekst")
            elif kind == "ttxpag" and typ in (2, 5):
                tracks.append(self._ttx_track(pid, x, lang, typ == 5))
                seen.append(f"teletekst-ondertitels {x:x} ({lang})")
            elif kind == "dvb":
                num = 1 << 32 | pid << 16 | x[0]
                show = lambda *a, num=num: self.on_live(num, a[0], {"end": a[1], "size": a[2:4], "objs": a[4]})      # noqa: E731
                self.dec.setdefault(pid, []).append(dvbsub.Decoder(x[0], x[1], show))
                tracks.append({"num": num, "lang": lang, "title": "voor slechthorenden" if 0x20 <= typ <= 0x25 else "", "live": "img",
                               "hoh": 0x20 <= typ <= 0x25})
                seen.append(f"DVB-ondertitels ({lang}, type {typ:#x})")
        self.want = [(p, p & 255, p >> 8) for p in self.dec]
        self.pages = set()
        log("DS: in deze zender: " + (", ".join(seen) if seen else "geen ondertitels of teletekst"))
        if tracks:
            on_tracks(tracks)

    def _ttx_track(self, pid, num, lang, hoh):
        n = 2 << 32 | pid << 16 | num
        self.known[(pid, num)] = n
        return {"num": n, "lang": lang, "title": f"{num:x}" + (" voor slechthorenden" if hoh else ""), "live": "text", "hoh": True}

    def _page(self, pid, p):
        if p.flags["sub"] or (pid, p.num) in self.known:
            if (pid, p.num) not in self.known:           # niet aangekondigd, maar wel een ondertitelpagina
                self.on_tracks([self._ttx_track(pid, p.num, "", False)])
            text, top = ttx.subtitle(p)
            n = self.known[(pid, p.num)]
            if self.last.get(n) != (text, top):
                self.last[n] = (text, top)
                self.on_live(n, p.t, {"text": text, "top": top})
        else:
            self.on_page(p)

    def feed(self, data):
        """Zelfde stukken als Index.feed, en direct daarna (de tijd komt daarvandaan)."""
        if not self.dec:
            return
        b = self.rest + data
        i, n = 0, len(b) // 188
        while n and b[i:i + n * 188:188].count(0x47) != n:   # spoor kwijt: opnieuw zoeken
            i = b.find(b"\x47", i + 1)
            if i < 0 or i > 4000:
                self.rest = b""
                return
            n = (len(b) - i) // 188
        self.rest = b[i + n * 188:]
        lows, highs, hits = b[i + 2:i + n * 188:188], b[i + 1:i + n * 188:188], []
        for pid, lo, hi in self.want:
            k = lows.find(lo)
            while k >= 0:
                if highs[k] & 31 == hi:
                    hits.append((k, pid))
                k = lows.find(lo, k + 1)
        for k, pid in sorted(hits):
            p = b[i + k * 188:i + k * 188 + 188]
            if not p[3] & 0x10:
                continue
            pay = p[5 + p[4]:] if p[3] & 0x20 else p[4:]
            if p[1] & 0x40:
                self._flush(pid)
                self.pes[pid] = bytearray(pay)
            elif pid in self.pes:
                self.pes[pid] += pay
            q = self.pes.get(pid)
            if q is not None and len(q) >= 6 and (q[4] << 8 | q[5]) and len(q) >= 6 + (q[4] << 8 | q[5]):
                self._flush(pid)

    def _flush(self, pid):
        q = self.pes.pop(pid, None)
        if not q or len(q) < 10 or q[:3] != b"\0\0\1":
            return
        t = self.index.now
        if q[7] & 0x80 and len(q) >= 14 and self.index.prev is not None:
            pts = (q[9] >> 1 & 7) << 30 | q[10] << 22 | q[11] >> 1 << 15 | q[12] << 7 | q[13] >> 1
            dt = (pts - self.index.prev) & 0x1FFFFFFFF
            dt = (dt - (1 << 33) if dt >= 1 << 32 else dt) / 90000
            if -60 < dt < 60:
                t = self.index.raw + dt
        body = bytes(q[9 + q[8]:])
        for d in self.dec[pid]:
            try:
                d.feed(body, round(t, 3))
            except (IndexError, KeyError, ValueError):
                pass
