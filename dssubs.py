"""Ondertitels voor ZoomTV DS.

- MkvSubs (speler-proces): vist tekst-ondertitels uit een mkv terwijl de film door het doorgeefluik naar LAV gaat.
  Geen extra verbinding met de provider nodig. Beeld-ondertitels (PGS/VobSub) worden (nog) niet getoond.
- parse_file: losse .srt/.vtt/.ass-bestanden (o.a. van OpenSubtitles).
- SubStore / make_layer (venster-proces): sporen, keuze, timing, en het tekenen over het beeld."""
import bisect
import html
import os
import re
import threading
import unicodedata
import zlib

import vangnet

NL = ("nl", "nld", "dut")


# ---------------------------------------------------------------- tekens (codering)
# Ondertitels horen UTF-8 te zijn, maar zijn vaak oude Windows-tekst, een mengsel, of dubbel omgezet ("Ã©" voor "é").
_CP = {k: cp for cp, ks in {
    "cp1250": "pol pl cze ces cs slo slk sk hun hu rum ron ro hrv hr slv sl bos bs", "cp1251": "rus ru ukr uk bul bg srp sr mac mk bel be",
    "cp1253": "gre ell el", "cp1254": "tur tr", "cp1255": "heb he", "cp1256": "ara ar per fas fa", "cp1257": "est et lav lv lit lt"}.items()
       for k in ks.split()}


def _one(raw, cp):
    """Eén byte per teken; plekken die in de codetabel leeg zijn als latin-1."""
    try:
        return raw.decode(cp)
    except UnicodeDecodeError:
        return "".join(bytes([b]).decode(cp, "ignore") or chr(b) for b in raw)


def decode(raw, lang=""):
    """Ondertiteltekst van onbekende codering -> str, zonder vraagtekenblokjes."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    if len(raw) > 20 and raw[:200].count(0) > len(raw[:200]) // 4:         # UTF-16 zonder kenmerk vooraan
        return raw.decode("utf-16-le" if raw[1:200:2].count(0) > raw[:200:2].count(0) else "utf-16-be", "replace")
    if raw[:3] == b"\xef\xbb\xbf":
        raw = raw[3:]
    cp = _CP.get((lang or "").lower(), "cp1252")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        loose = raw.decode("utf-8", "surrogateescape")                     # foute bytes worden \udc80-\udcff
        bad = len(re.findall("[\udc80-\udcff]", loose))
        good = sum(ord(c) > 127 for c in loose) - bad
        if bad > good:
            text = _one(raw, cp)
        else:                                                              # vooral UTF-8 met een paar foute bytes: alleen die omzetten
            text = re.sub("[\udc80-\udcff]", lambda m: _one(bytes([ord(m[0]) - 0xDC00]), cp), loose)
    return repair(text)


def _back(s):
    """Tekst terug naar de bytes van Windows-1252 (lege plekken als latin-1)."""
    return b"".join(c.encode("cp1252", "ignore") or bytes([ord(c)]) for c in s)


_C = "[\x80-\xbf" + "".join(bytes([b]).decode("cp1252", "ignore") for b in range(0x80, 0xA0)) + "]"
_TWICE = re.compile(f"[ÂÃ]{_C}|â{_C}{_C}|ð{_C}{_C}{_C}")


def repair(text):
    """Dubbel omgezette tekst herstellen: 'Ã©' -> 'é', 'â€™' -> '’'. Echte tekst zoals 'NÃO' blijft staan."""
    def one(m):
        try:
            return _back(m[0]).decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return m[0]
    if "Ã" in text or "â" in text or "Â" in text or "ð" in text:
        text = _TWICE.sub(one, text)
        text = re.sub(r"(?<=[a-z])Ã(?: (?=[ .,!?])|(?=[ .,!?\n]|$))", "à", text)            # 'voilÃ ': het tweede teken was een spatie geworden
    return text


# ---------------------------------------------------------------- tekst opschonen
def clean(text, ass=False):
    """-> (tekst, bovenaan?). Opmaakcodes eruit; <i> aan het begin van een regel blijft staan als \\x01."""
    if ass:
        text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    top = bool(re.search(r"\{[^}]*\\an[789]", text))
    text = re.sub(r"\{\\i1[^}]*\}", "\x01", text)
    text = re.sub(r"\{\\i0?\}|<\s*/\s*i\s*>", "\x03", text, flags=re.I)       # einde cursief
    text = re.sub(r"\{[^}]*\\[^}]*\}", "", text)
    text = re.sub(r"<\s*i\s*>", "\x01", text, flags=re.I)
    text = re.sub(r"</?\s*(i|b|u|s|c|v|font|ruby|rt)\b[^>]*>", "", text, flags=re.I)
    text = re.sub(r"&(#\d+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);", lambda m: html.unescape(m[0]), text)      # &eacute; &#39;
    text = unicodedata.normalize("NFC", text).replace("\xa0", " ")         # e + los accent -> é
    text = re.sub("[\x00\x02\x04-\x08\x0b-\x1f\x7f-\x9f\xad\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff]", lambda m: "\r" if m[0] == "\r" else "", text)
    lines, it = [], False
    for ln in text.replace("\r", "").split("\n"):
        it = it or "\x01" in ln
        still = it and ln.rfind("\x03") <= ln.rfind("\x01") if "\x03" in ln else it
        ln = ln.replace("\x01", "").replace("\x03", "").strip()
        if ln:
            lines.append(("\x01" if it else "") + ln)
        it = still
    return "\n".join(lines), top


# ---------------------------------------------------------------- mkv
def _vint(b, i, keep=False):
    """-> (waarde, volgende positie); None als er te weinig bytes zijn; waarde -1 = onbekende lengte."""
    if i >= len(b):
        return None
    f = b[i]
    n = 1
    while n <= 8 and not f & (0x100 >> n):
        n += 1
    if n > 8:
        return -2, i + 1
    if i + n > len(b):
        return None
    v = int.from_bytes(b[i:i + n], "big")
    if not keep:
        v &= (1 << 7 * n) - 1
        if v == (1 << 7 * n) - 1:
            v = -1
    return v, i + n


def _kids(b):
    i = 0
    while i < len(b):
        a = _vint(b, i, True)
        s = a and _vint(b, a[1])
        if not s or s[0] < 0:
            return
        yield a[0], b[s[1]:s[1] + s[0]]
        i = s[1] + s[0]


def _uint(b):
    return int.from_bytes(b, "big")


EBML, SEGMENT, INFO, TRACKS, CLUSTER = 0x1A45DFA3, 0x18538067, 0x1549A966, 0x1654AE6B, 0x1F43B675
SKIP = {0x114D9B74, 0x1C53BB6B, 0x1941A469, 0x1043A770, 0x1254C367, 0xEC, 0xBF}        # inhoud, index, bijlagen, ...
IN_CLUSTER = {0xE7, 0xA3, 0xA0, 0xA7, 0xAB, 0xEC, 0xBF, 0x5854}
TEXT = {"S_TEXT/UTF8": 0, "S_TEXT/ASCII": 0, "S_TEXT/WEBVTT": 0, "S_TEXT/ASS": 1, "S_TEXT/SSA": 1, "S_ASS": 1, "S_SSA": 1}
PGS = "S_HDMV/PGS"
VOBSUB = "S_VOBSUB"


class MkvSubs:
    """Gegevens per film; reader() geeft per verzoek (= doorlopend stuk van het bestand) een lezer."""

    def __init__(self, on_tracks, on_cues, log):
        self.on_tracks, self.on_cues, self.log = on_tracks, on_cues, log
        self.on_hdr = self.on_image = None      # on_image(spoor, tijd, blok): beeld-ondertitel (dspgs.py)
        self.is_mkv, self.scale, self.tracks, self.seen, self.told = None, 1000000, {}, set(), False
        self.sei = 0                            # zoveel bytes nog doorzoeken op HDR-gegevens (_look)
        self.langs = {}                         # spoor -> taal, voor tekst die geen UTF-8 is

    def reader(self, start):
        return _MkvReader(self, start)

    def parse_tracks(self, data):
        if self.told:
            return
        self.told = True
        out, img = [], 0
        for cid, e in _kids(data):
            if cid != 0xAE:
                continue
            f = {}
            for k, v in _kids(e):
                f.setdefault(k, v)
            if _uint(f.get(0x83, b"")) == 1 and self.on_hdr:            # beeldspoor: HDR? (Colour > TransferCharacteristics)
                import hevcinfo
                col = dict(_kids(dict(_kids(f.get(0xE0, b""))).get(0x55B0, b"")))
                tr, prim, mat = (_uint(col.get(k, b"\2")) for k in (0x55BA, 0x55BB, 0x55B1))
                name = f.get(0x86, b"").rstrip(b"\0").decode("ascii", "replace")
                dv = any(k == 0x41E4 and _uint(dict(_kids(v)).get(0x41E7, b"\0")) in (0x64766343, 0x64767643) for k, v in _kids(e))
                kind = "pq" if tr == 16 else "hlg" if tr == 18 else "sdr" if name.startswith("V_MPEG4/ISO/AVC") or tr not in (0, 2) else None
                if kind is None and name.startswith("V_MPEGH/ISO/HEVC"):    # niet in de kop: uit het beeld zelf
                    kind = hevcinfo.from_hvcc(f.get(0x63A2, b""))
                if kind is None and (0x55D0 in col or 0x55BC in col or dv or prim == 9 or mat in (9, 10)):
                    kind = "pq"                                             # HDR-gegevens in de kop, of Dolby Vision
                if kind != "sdr":
                    self.log(f"DS: beeldspoor {name}: curve {tr}, kleuren {prim}, matrix {mat}{', Dolby Vision' if dv else ''}"
                             f"{' · ' + hevcinfo.about(f.get(0x63A2, b'')) if 'HEVC' in name else ''}")
                if kind is None:
                    self.sei = 400_000                                      # nog in het eerste beeld kijken (feed), dan pas beslissen
                else:
                    self.on_hdr(kind)
            if _uint(f.get(0x83, b"")) != 0x11:
                continue
            codec = f.get(0x86, b"").rstrip(b"\0").decode("ascii", "replace")
            if codec not in TEXT and not (codec in (PGS, VOBSUB) and self.on_image):
                img += 1
                continue
            comp = None
            for k, v in _kids(f.get(0x6D80, b"")):
                for k2, v2 in _kids(v):
                    if k2 == 0x5034:
                        c = dict(_kids(v2))
                        comp = (_uint(c.get(0x4254, b"\0")), c.get(0x4255, b""))
            lang = f.get(0x22B59D, b"").decode("ascii", "replace").split("-")[0] or \
                f.get(0x22B59C, b"eng").rstrip(b"\0").decode("ascii", "replace")
            num = _uint(f.get(0xD7, b"\0"))
            self.tracks[num] = (TEXT.get(codec, 2), comp)
            self.langs[num] = lang
            idx = None
            if codec == VOBSUB:
                idx = f.get(0x63A2, b"")
                if comp and comp[0] == 0 and idx[:1] == b"x":
                    try:
                        idx = zlib.decompress(idx)
                    except zlib.error:
                        vangnet.quiet()
                idx = idx.decode("latin-1")
            out.append({"num": num, "idx": idx, "lang": lang, "title": decode(f.get(0x536E, b"").rstrip(b"\0"), lang),
                        "pgs": codec in (PGS, VOBSUB), "forced": bool(_uint(f.get(0x55AA, b"\0")))})
        self.log(f"DS: ondertitels in de film: {sum(not t['pgs'] for t in out)} met tekst, "
                 f"{sum(t['pgs'] for t in out)} als plaatje, {img} andere (niet ondersteund)")
        self.on_tracks(out)

    def block(self, data, ctime, dur, cues):
        t = _vint(data, 0)
        if not t or t[0] not in self.tracks or len(data) < t[1] + 3:
            return
        kind, comp = self.tracks[t[0]]
        rel = int.from_bytes(data[t[1]:t[1] + 2], "big", signed=True)
        body = bytes(data[t[1] + 3:])
        if comp:
            body = zlib.decompress(body) if comp[0] == 0 else comp[1] + body if comp[0] == 3 else body
        start = (ctime + rel) * self.scale / 1e9
        if (t[0], round(start, 3), body) in self.seen:
            return
        self.seen.add((t[0], round(start, 3), body))
        if kind == 2:
            self.on_image(t[0], round(start, 3), body)
            return
        text = decode(body.rstrip(b"\0"), self.langs.get(t[0], ""))
        if kind:
            parts = text.split(",", 8)
            text = parts[8] if len(parts) == 9 else ""
        text, top = clean(text, bool(kind))
        if text:
            cues.append([t[0], round(start, 3), round(start + (dur * self.scale / 1e9 if dur else 4.0), 3), text, top])


class _MkvReader:
    def __init__(self, ctx, start):
        self.c, self.buf, self.skip, self.ctime = ctx, bytearray(), 0, 0
        self.sync = start == 0                       # vanaf het begin weten we waar we zijn, anders cluster zoeken
        self.first, self.dead, self.tail = start == 0, False, b""
        self.head = None if start == 0 else bytearray()     # begin van dit stuk, om in een mp4 naar HDR te zoeken

    def feed(self, data):
        if self.dead:
            return
        if self.c.is_mkv is False:
            return self._mp4(data)
        try:
            self._feed(data)
            if self.c.sei:
                self._look(data)
        except Exception as e:
            self.dead = True
            self.c.log(f"DS: ondertitels uitlezen gestopt ({e!r})")

    def _look(self, data):
        """De kop zegt niets: staan er HDR-gegevens in het eerste beeld? Zo niet, dan 'sdr?' (waarschijnlijk gewoon)."""
        import hevcinfo
        kind = hevcinfo.from_sei(self.tail + data)
        self.tail = bytes(data[-8:])
        self.c.sei = 0 if kind else max(0, self.c.sei - len(data))
        if not self.c.sei and self.c.on_hdr:
            self.c.on_hdr(kind or "sdr?")

    def _mp4(self, data):
        """Geen mkv: staat er in de kop van de mp4 dat het HDR is? Dan kan Windows om vóórdat het beeld er is."""
        if self.head is None or self.c.told or not self.c.on_hdr:
            return
        import hevcinfo
        self.head += data
        try:
            kind = hevcinfo.from_mp4(self.head)
        except Exception as e:
            self.c.log(f"DS: kop van de mp4 niet te lezen ({e!r})")
            kind = None
        if kind is False and len(self.head) < 6_000_000:
            return                                   # nog te weinig
        self.head = None
        if kind:                                     # None: kop staat achteraan, komt straks nog
            self.c.told = True
            self.c.on_hdr(kind)

    def _feed(self, data):
        c = self.c
        if self.skip >= len(data) and not self.buf:
            self.skip -= len(data)
            return
        b = self.buf
        b += data
        if self.first and len(b) >= 4:
            self.first = False
            c.is_mkv = b[:4] == b"\x1a\x45\xdf\xa3"
            if not c.is_mkv:
                self.head = bytearray()
                return self._mp4(bytes(b))
        cues, i = [], min(self.skip, len(b))
        self.skip -= i
        while self.skip == 0 and i < len(b):
            if not self.sync:
                j = b.find(b"\x1f\x43\xb6\x75", i)
                if j < 0:
                    i = max(i, len(b) - 3)
                    break
                i, self.sync = j, True
            a = _vint(b, i, True)
            s = a and _vint(b, a[1])
            if not s:
                break
            eid, (size, p) = a[0], s
            if eid in (SEGMENT, CLUSTER):
                i = p                                 # naar binnen
                continue
            known = eid in (EBML, INFO, TRACKS) or eid in SKIP or eid in IN_CLUSTER
            if not known or size < 0:
                self.sync = False                     # spoor kwijt: volgende cluster zoeken
                i += 1
                continue
            want = eid in (INFO, TRACKS, 0xE7) or eid in (0xA0, 0xA3) and size < 65536 and c.tracks
            if not want and eid in (0xA0, 0xA3) and size < 4_000_000 and c.tracks:     # groot blok: ondertitel of beeld?
                if p + 24 > len(b):
                    break
                q = p if eid == 0xA3 else (_vint(b, p + 1) or (0, p))[1] if b[p] == 0xA1 else None
                num = q is not None and _vint(b, q)
                want = bool(num) and num[0] in c.tracks and c.tracks[num[0]][0] == 2
            if want:
                if p + size > len(b):
                    break                             # wachten op de rest
                e = bytes(b[p:p + size])
                if eid == 0xE7:
                    self.ctime = _uint(e)
                elif eid == INFO:
                    c.scale = _uint(dict(_kids(e)).get(0x2AD7B1, b"")) or 1000000
                elif eid == TRACKS:
                    c.parse_tracks(e)
                elif eid == 0xA3:
                    c.block(e, self.ctime, 0, cues)
                else:
                    g = dict(_kids(e))
                    if 0xA1 in g:
                        c.block(g[0xA1], self.ctime, _uint(g.get(0x9B, b"")), cues)
                i = p + size
            else:
                i = p + size
                if i > len(b):
                    self.skip, i = i - len(b), len(b)
        del b[:i]
        if cues:
            c.on_cues(cues)


# ---------------------------------------------------------------- losse bestanden
def _t(s):
    p = s.strip().replace(",", ".").split(":")
    return sum(float(x) * 60 ** n for n, x in enumerate(reversed(p)))


def parse_file(path):
    with open(path, "rb") as f:
        raw = f.read()
    lang = re.search(r"[._-]([a-zA-Z]{2,3})\.\w+$", os.path.basename(path))     # film.nl.srt
    text = decode(raw, lang[1] if lang else "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out = []
    if "[Events]" in text:
        for ln in text.split("[Events]", 1)[1].split("\n"):
            if ln.startswith("Dialogue:"):
                f = ln[9:].split(",", 9)
                if len(f) == 10:
                    t, top = clean(f[9], True)
                    if t:
                        out.append((_t(f[1]), _t(f[2]), t, top))
    else:
        tm = r"((?:\d+:)?\d+:\d+[.,]\d+)"
        marks = list(re.finditer(r"^[ \t]*" + tm + r"[ \t]*-->[ \t]*" + tm + r".*$", text, re.M))
        for n, m in enumerate(marks):
            body = text[m.end():marks[n + 1].start() if n + 1 < len(marks) else len(text)]
            if n + 1 < len(marks):                       # volgnummer (srt) of naam (vtt) van de volgende regel eraf
                body = re.sub(r"\n[ \t]*\n[^\n]*\n?\Z", "", body)
            t, top = clean(body)
            if t:
                out.append((_t(m[1]), _t(m[2]), t, top))
    return sorted(out)


# ---------------------------------------------------------------- sporen en keuze (venster-proces)
class LiveTrack:
    """Ondertitels van een tv-zender: elke melding geldt tot de volgende (of tot 'end', hooguit 20 s)."""

    def __init__(self):
        self.t, self.x = [], []

    def add(self, t, x):
        i = bisect.bisect_left(self.t, t)
        if i < len(self.t) and self.t[i] == t:           # zelfde moment: pagina is intussen completer
            self.x[i] = x
            return
        self.t.insert(i, t)
        self.x.insert(i, x)
        if len(self.t) > (600 if "objs" in x else 3000):       # plaatjes zijn groter
            del self.t[:200], self.x[:200]

    def at(self, pos):
        i = bisect.bisect_right(self.t, pos) - 1
        if i < 0 or pos > min(self.x[i].get("end", 1e12), self.t[i] + 20):
            return None
        return self.t[i], self.x[i]


class SubStore:
    def __init__(self, auto_nl=lambda: True):
        self.lock, self.auto_nl = threading.Lock(), auto_nl
        self.wish = None                    # laatst zelf gekozen soort bij een tv-zender: geldt ook na zappen
        self.reset(0)

    def reset(self, seq):
        with self.lock:
            self.pgs, self.live = {}, {}
            self.seq, self.tracks, self.cues, self.sid, self.manual, self.delay = seq, [], {}, None, False, 0.0

    def add_tracks(self, seq, tl):
        with self.lock:
            if seq != self.seq:
                return
            for t in tl:
                title = (t["title"] + " · " if t["title"] else "") + "als plaatje" if t.get("pgs") else t["title"]
                tid = self._add(t["lang"], title, t["num"], False)
                if t.get("pgs"):
                    import dspgs
                    if t.get("idx") is not None:
                        import dvdspu
                    self.pgs[tid] = dspgs.Track() if t.get("idx") is None else dvdspu.Track(t["idx"])
                if t.get("live"):
                    self.live[tid] = LiveTrack()
                    self.tracks[-1].update(codec="teletext" if t["live"] == "text" else "dvb_subtitle", kind=t["live"], hoh=t.get("hoh"))
                    if self.sid is None and not self.manual and self.wish == (t["live"], t["lang"].lower() in NL):
                        self.sid = tid
            if self.sid is None and not self.manual and self.auto_nl():
                # tv: vertaling (DVB) vanzelf aan, maar 888/slechthorenden alleen als je er zelf om vraagt
                nl = [t for t in self.tracks if t["lang"].lower() in NL and not t.get("hoh")]
                full = [t for t in nl if not re.search(r"forced|geforceerd|sdh", t["title"] or "", re.I)]
                if nl:                                   # liever tekst dan plaatjes: scherper en zelf op te maken
                    self.sid = sorted(full or nl, key=lambda t: t["id"] in self.pgs)[0]["id"]

    def _add(self, lang, title, num, ext):
        tid = len(self.tracks) + 1
        self.tracks.append({"id": tid, "type": "sub", "lang": lang, "title": title, "codec": "", "external": ext,
                            "num": num})
        self.cues[tid] = []
        return tid

    def add_cues(self, seq, cues):
        with self.lock:
            if seq != self.seq:
                return
            ids = {t["num"]: t["id"] for t in self.tracks if not t["external"]}
            for num, a, b, text, top in cues:
                if num in ids:
                    bisect.insort(self.cues[ids[num]], (a, b, text, top))

    def add_image(self, seq, num, t, data):
        with self.lock:
            tid = next((x["id"] for x in self.tracks if x["num"] == num and not x["external"]), None)
            if seq == self.seq and tid in self.pgs:
                self.pgs[tid].add(t, data)

    def add_live(self, seq, num, t, x):
        with self.lock:
            tid = next((k["id"] for k in self.tracks if k["num"] == num and not k["external"]), None)
            if seq == self.seq and tid in self.live:
                self.live[tid].add(t, x)

    def image(self, pos):
        """Beeld-ondertitel op dit moment (zie dspgs.Track.at) of None"""
        with self.lock:
            lv = self.live.get(self.sid)
            if lv is not None and pos is not None:
                hit = lv.at(pos - self.delay)
                if hit is None or not hit[1].get("objs"):
                    return None
                return (hit[0], *hit[1]["size"], hit[1]["objs"], True)      # True: beeldverhouding van de zender aanhouden
            tr = self.pgs.get(self.sid)
            return tr.at(pos - self.delay) if tr is not None and pos is not None else None

    def add_file(self, path, title, select=True):
        cues = parse_file(path)
        if not cues:
            raise ValueError("geen ondertitels gevonden in dit bestand")
        m = re.search(r"\.([a-z]{2,3})\.[a-z]+$", path, re.I)
        with self.lock:
            tid = self._add(m[1] if m else "", title or os.path.basename(path), None, True)
            self.cues[tid] = cues
            if select:
                self.sid, self.manual = tid, True

    def choose(self, v):
        with self.lock:
            self.manual = True
            try:
                v = int(v)
            except (TypeError, ValueError):
                v = None
            t = next((t for t in self.tracks if t["id"] == v), None)
            self.sid = v if t else None
            if self.live:
                self.wish = (t["kind"], t["lang"].lower() in NL) if t and t.get("kind") else None

    def cycle(self):
        ids = [t["id"] for t in self.tracks] + [None]
        self.choose(ids[(ids.index(self.sid) + 1) % len(ids)])

    def track_list(self):
        return [{**t, "selected": t["id"] == self.sid} for t in self.tracks]

    def at(self, pos):
        """-> [(tekst, bovenaan)] op dit moment"""
        with self.lock:
            lv = self.live.get(self.sid)
            if lv is not None and pos is not None:
                hit = lv.at(pos - self.delay)
                return [(hit[1]["text"], hit[1].get("top", False))] if hit and hit[1].get("text") else []
            c = self.cues.get(self.sid)
            if not c or pos is None:
                return []
            pos -= self.delay
            i = bisect.bisect_right(c, (pos, float("inf"), "", False))
            out = []
            for a, b, t, top in c[max(0, i - 12):i]:
                if a <= pos < b and (t, top) not in out:
                    out.append((t, top))
            return out


# ---------------------------------------------------------------- tekenen
TTX = ("#000000", "#ff5050", "#50ff50", "#ffff50", "#7090ff", "#ff60ff", "#50ffff", "#ffffff")       # teletekstkleuren, goed leesbaar


def make_layer(main):
    from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPen
    from osd import OsdWindow

    class SubLayer(OsdWindow):
        USE_OSD_OPACITY = False

        def __init__(self, main):
            super().__init__(main)
            self._opaque = False
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.cur, self.key, self.draw = [], None, []
            self.t = QTimer(self)
            self.t.setInterval(50)
            self.t.timeout.connect(self.tick)
            self.t.start()

        def tick(self):
            m = self.main
            p = m.player
            if not p or getattr(p, "subs", None) is None:
                return
            tx = getattr(m, "_ttx", None)                # teletekst open: geen ondertitels eronder of ertussen
            on = p.subs.sid is not None and not m.video.idle and self.can_show() and not (tx is not None and tx.active())
            pos = p.position() if on else None
            cur = p.subs.at(pos) if on else []
            img = p.subs.image(pos) if on else None
            if not on:
                if self.isVisible():
                    self.hide()
                self.key = None
                return
            if not cur and not img and not self.isVisible():
                return                                   # pas een venster maken als er echt iets te tonen is
            vr = self.vrect()
            bar = 0
            ctl = getattr(m, "ctl", None)
            if (cur or img) and ctl is not None and ctl.isVisible() and not getattr(ctl, "_hiding", False):
                g = ctl.geometry()
                if g.top() > vr.center().y() and g.top() < vr.bottom():
                    bar = vr.bottom() - g.top()          # balk in beeld: ondertitel erboven
            o = m.sub_options()
            key = (repr(cur), vr.getRect(), bar, repr(o), img and img[0], p.subs.sid, repr(p._zoom) if img else "")
            if key == self.key:
                return
            self.key = key
            self.pics = []
            self.layout_text(cur, vr, bar, o)
            if img:
                self.layout_image(img, vr, bar, o)
            if not self.isVisible():
                self.setWindowOpacity(1.0)
                self.show()
                for n in ("ctl", "topnav", "overlay", "mini"):     # bediening hoort bovenop te blijven
                    w = getattr(m, n, None)
                    if w is not None and w.isVisible():
                        w.raise_()
            self.update()

        def layout_text(self, cur, vr, bar, o):
            """Zelfde maten als mpv: grootte en rand in punten bij een beeldhoogte van 720."""
            W, H = vr.width(), vr.height()
            k = H / 720.0
            f = QFont(o["sub-font"])
            f.setPixelSize(max(8, round(float(o["sub-font-size"]) * k)))
            f.setBold(o["sub-bold"] == "yes")
            fi = QFont(f)
            fi.setItalic(True)
            fm = QFontMetricsF(f)
            lh = fm.height()
            self.o, self.k, self.draw = o, k, []
            y = {False: H * float(o["sub-pos"]) / 100 - 22 * k, True: 22 * k}
            if bar:
                y[False] = min(y[False], H - bar - 8 * k)
            for text, top in cur if cur and cur[0][1] else cur[::-1]:
                rows = []
                for ln in text.split("\n"):
                    col = None
                    if ln.startswith("\x02"):            # teletekst: kleur per spreker
                        col, ln = TTX[int(ln[1])], ln[2:]
                    font = fi if ln.startswith("\x01") else f
                    row = ""
                    for w in ln.lstrip("\x01").split(" "):
                        if row and QFontMetricsF(font).horizontalAdvance(row + " " + w) > W * 0.9:
                            rows.append((row, font, col))
                            row = w
                        else:
                            row = (row + " " + w) if row else w
                    rows.append((row, font, col))
                y0 = y[top] if top else y[top] - lh * len(rows)
                for n, (row, font, col) in enumerate(rows):
                    w = QFontMetricsF(font).horizontalAdvance(row)
                    self.draw.append((row, font, (W - w) / 2, y0 + n * lh, w, lh, fm.ascent(), col))
                y[top] = y0 + lh * len(rows) + 4 * k if top else y0 - 4 * k
            if self.draw:
                pad = 14 * k
                t0 = max(0, int(min(d[3] for d in self.draw) - pad))
                t1 = min(H, int(max(d[3] + d[5] for d in self.draw) + pad))
                self.y0 = t0
                self.setGeometry(vr.x(), vr.y() + t0, W, max(1, t1 - t0))

        def layout_image(self, img, vr, bar, o):
            import dsengine
            import dspgs
            from PySide6.QtGui import QImage
            _i, cw, ch, objs = img[:4]
            W, H, pl = vr.width(), vr.height(), self.main.player
            vp = pl.cached("video-params")[1] or {}
            va = vp.get("aspect") or 16 / 9
            if len(img) > 4:                             # tv: 720x576 is uitgerekt naar 16:9
                import dvdspu
                k = dvdspu.shape(cw, ch, va) if img[4] == "dvd" else cw / va / ch
                objs, ch = [(x, y * k, w, h * k, *o) for x, y, w, h, *o in objs], ch * k
            rect = dsengine.zoom_rect(W, H, va, {**pl._zoom, "video-zoom": 0.0})
            size = max(0.6, min(1.7, float(o["sub-font-size"]) / 38))
            for (x, y, w, h), (_x, _y, iw, ih, px, col) in zip(dspgs.place(objs, cw, ch, rect, (W, H), bar, size), img[3]):
                im = QImage(px, iw, ih, iw, QImage.Format_Indexed8)
                im.setColorTable(col)
                self.pics.append((QRectF(x, y, w, h), im.convertToFormat(QImage.Format_ARGB32_Premultiplied)))
            t0 = max(0, int(min(r.top() for r, _ in self.pics)) - 2)
            t1 = min(H, int(max(r.bottom() for r, _ in self.pics)) + 3)
            self.y0 = t0
            self.setGeometry(vr.x(), vr.y() + t0, W, max(1, t1 - t0))

        def _paint(self, p):
            if getattr(self, "pics", None):
                p.setRenderHint(p.RenderHint.SmoothPixmapTransform)
                p.translate(0, -self.y0)
                for r, im in self.pics:
                    p.drawImage(r, im)
                return
            if not self.draw:
                return
            o, k = self.o, self.k
            p.translate(0, -self.y0)
            box = o["sub-border-style"] == "opaque-box"
            size, sh = float(o["sub-border-size"]) * k, float(o["sub-shadow-offset"]) * k
            if box:
                for row, font, x, y, w, h, asc, col in self.draw:
                    if row:
                        p.fillRect(QRectF(x - 8 * k, y, w + 16 * k, h + 0.5), QColor(o["sub-back-color"]))
            for row, font, x, y, w, h, asc, col in self.draw:
                path = QPainterPath()
                path.setFillRule(Qt.WindingFill)         # anders gaatjes waar delen van een letter overlappen (ç, ş, Å)
                path.addText(QPointF(x, y + asc), font, row)
                if sh and not box:
                    p.fillPath(path.translated(sh, sh), QColor(0, 0, 0, 200))
                if size and not box:
                    p.strokePath(path, QPen(QColor(o["sub-border-color"]), 2 * size, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.fillPath(path, QColor(col or o["sub-color"]))
    return SubLayer(main)
