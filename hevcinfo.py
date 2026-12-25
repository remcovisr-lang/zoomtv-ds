"""Beeldtype (HDR10 / HLG / gewoon) uit de HEVC-stream zelf: de SPS (Rec. ITU-T H.265, 7.3.2.2) met de kleurgegevens (VUI)."""


class _Bits:
    def __init__(self, nal):
        out, z = bytearray(), 0                 # 00 00 03 -> 00 00
        for b in nal:
            if z >= 2 and b == 3:
                z = 0
                continue
            out.append(b)
            z = z + 1 if b == 0 else 0
        self.v, self.n, self.p = int.from_bytes(out, "big"), len(out) * 8, 0

    def u(self, k):
        self.p += k
        if self.p > self.n:
            raise ValueError("SPS te kort")
        return self.v >> (self.n - self.p) & ((1 << k) - 1)

    def ue(self):
        k = 0
        while not self.u(1):
            k += 1
            if k > 32:
                raise ValueError("SPS onleesbaar")
        return (1 << k) - 1 + self.u(k)


def _sps(nal):
    """(helderheidscurve, kleuren, matrix, extra bits boven 8) uit een SPS; 2 = niet opgegeven"""
    r = _Bits(nal[2:])
    r.u(4)
    sub = r.u(3)
    r.u(1)
    r.u(88 + 8)                                 # profile_tier_level
    pres = [(r.u(1), r.u(1)) for _ in range(sub)]
    if sub:
        r.u(2 * (8 - sub))
    for a, b in pres:
        r.u(88 * a + 8 * b)
    r.ue()
    chroma = r.ue()
    if chroma == 3:
        r.u(1)
    r.ue(), r.ue()
    if r.u(1):
        r.ue(), r.ue(), r.ue(), r.ue()
    deep = r.ue() + r.ue()                      # 0 = 8 bit
    poc = r.ue() + 4
    for _ in range(1 if r.u(1) == 0 else sub + 1):
        r.ue(), r.ue(), r.ue()
    for _ in range(6):
        r.ue()
    if r.u(1) and r.u(1):                       # scaling_list_data
        for size in range(4):
            for _ in range(0, 6, 3 if size == 3 else 1):
                if not r.u(1):
                    r.ue()
                else:
                    if size > 1:
                        r.ue()
                    for _ in range(min(64, 1 << (4 + (size << 1)))):
                        r.ue()
    r.u(2)
    if r.u(1):                                  # pcm
        r.u(8)
        r.ue(), r.ue()
        r.u(1)
    sets, num = r.ue(), []
    if sets > 64:
        raise ValueError("SPS onleesbaar")
    for i in range(sets):                       # st_ref_pic_set
        if i and r.u(1):
            r.u(1)
            r.ue()
            n = 0
            for _ in range(num[i - 1] + 1):
                used = r.u(1)
                n += 1 if used else r.u(1)
            num.append(n)
        else:
            neg, pos = r.ue(), r.ue()
            for _ in range(neg + pos):
                r.ue()
                r.u(1)
            num.append(neg + pos)
    if r.u(1):                                  # lange-termijnverwijzingen
        for _ in range(r.ue()):
            r.u(poc)
            r.u(1)
    r.u(2)
    if not r.u(1):                              # geen VUI
        return 2, 2, 2, deep
    if r.u(1) and r.u(8) == 255:
        r.u(32)
    if r.u(1):
        r.u(1)
    if r.u(1):
        r.u(4)
        if r.u(1):
            p = r.u(8)
            t = r.u(8)
            return t, p, r.u(8), deep
    return 2, 2, 2, deep


def judge(t, prim, matrix, deep):
    """'pq', 'hlg', 'sdr' of None. Zegt de film niets over de curve, maar is het 10 bit met de brede kleuren van HDR (BT.2020): dan is het HDR."""
    if t in (16, 18):
        return "pq" if t == 16 else "hlg"
    if not deep:
        return "sdr"                            # 8 bit is nooit HDR
    if t in (0, 2, 3) or t > 18:
        return "pq" if prim == 9 or matrix in (9, 10) else None        # None: dan zegt het beeld zelf het straks
    return "sdr"


def kind_of(nal):
    """'pq', 'hlg', 'sdr' of None (niet te lezen)"""
    try:
        return judge(*_sps(nal))
    except (ValueError, IndexError):
        return None


def about(cp):
    """Korte omschrijving van hvcC voor het logboek"""
    try:
        i = 23
        for _ in range(cp[22]):
            typ, cnt = cp[i] & 63, int.from_bytes(cp[i + 1:i + 3], "big")
            i += 3
            for _ in range(cnt):
                ln = int.from_bytes(cp[i:i + 2], "big")
                if typ == 33:
                    t, p, m, deep = _sps(cp[i + 2:i + 2 + ln])
                    return f"{8 + deep // 2} bit, curve {t}, kleuren {p}, matrix {m}"
                i += 2 + ln
    except (ValueError, IndexError):
        pass
    return "kop niet te lezen"


def from_sei(b):
    """HDR-gegevens die los in het eerste beeld staan (x265 zet er mastering/lichtgegevens in) -> 'pq', 'hlg' of None"""
    if b.find(b"\x4e\x01\x93\x01\x12") >= 0:
        return "hlg"
    return "pq" if b.find(b"\x4e\x01\x89\x18") >= 0 or b.find(b"\x4e\x01\x90\x04") >= 0 else None


def from_hvcc(cp):
    """CodecPrivate van mkv/mp4 (hvcC)"""
    try:
        i = 23
        for _ in range(cp[22]):
            typ, cnt = cp[i] & 63, int.from_bytes(cp[i + 1:i + 3], "big")
            i += 3
            for _ in range(cnt):
                ln = int.from_bytes(cp[i:i + 2], "big")
                if typ == 33:
                    return kind_of(cp[i + 2:i + 2 + ln])
                i += 2 + ln
    except IndexError:
        pass
    return None


def from_annexb(es):
    """losse stream (tv-zender): eerste SPS na een 00 00 01"""
    i = es.find(b"\0\0\1")
    while 0 <= i < len(es) - 5:
        j = es.find(b"\0\0\1", i + 3)
        if es[i + 3] >> 1 & 63 == 33 and j > 0:
            return kind_of(es[i + 3:j].rstrip(b"\0"))
        i = j
    return None


def from_mp4(b, whole=False):
    """Kop van een mp4 (het begin van het bestand, of een stuk dat met 'moov' begint).
    -> 'pq', 'hlg', 'sdr', None (niet te zeggen) of False (nog te weinig gelezen)."""
    i = 0
    while True:                                      # naar 'moov'; staat de film zelf er eerst, dan staat de kop achteraan
        if i + 16 > len(b):
            return None if whole else False
        size, typ = int.from_bytes(b[i:i + 4], "big"), bytes(b[i + 4:i + 8])
        if typ == b"moov":
            break
        if typ not in (b"ftyp", b"free", b"skip", b"wide", b"uuid", b"pdin", b"styp") or size < 8:
            return None
        i += size
    end = i + size if size >= 8 else 1 << 62
    while True:
        i = b.find(b"stsd", i)
        if i < 0 or i + 20 > len(b):
            return None if whole or len(b) >= end else False
        i += 4
        n, typ = int.from_bytes(b[i + 8:i + 12], "big"), bytes(b[i + 12:i + 16])
        if typ in (b"avc1", b"avc3", b"mp4v"):
            return "sdr"
        if typ in (b"hvc1", b"hev1", b"dvh1", b"dvhe", b"av01", b"vp09"):
            if i + 8 + n > len(b) and not whole:
                return False
            e = bytes(b[i + 8:i + 8 + n])
            c = e.find(b"colrnclx")
            t = int.from_bytes(e[c + 10:c + 12], "big") if c >= 0 else 0
            if t in (16, 18):
                return "pq" if t == 16 else "hlg"
            h = e.find(b"hvcC")
            return (from_hvcc(e[h + 4:]) if h >= 0 else None) or ("sdr" if t in (1, 6, 14, 15) else None)
