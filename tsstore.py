"""Live-buffer op schijf voor ZoomTV DS: pauzeren en terugspoelen van live tv.

Store bewaart de stream in stukken van 64 MB in een tijdelijke map (oudste stuk gaat weg bij MAX). Index weet per
compleet beeld de tijd en de plek in de stream."""
import bisect
import os
import shutil
import tempfile
import threading

SEG = 64 * 1024 * 1024
MAX = (1 if os.environ.get("ZOOMTVDS_TWEEDE") else 4) * 1024 * 1024 * 1024      # 4 GB = ca. 1 uur bij 9 Mbit/s
KEEP_FREE = 5 * 1024 * 1024 * 1024      # zoveel schijfruimte altijd vrijlaten
ROOT = os.path.join(tempfile.gettempdir(), "ZoomTV DS buffer")


def cleanup():
    """Resten van een vorige keer (na een crash) weghalen; mappen van een andere draaiende ZoomTV DS laten staan."""
    try:
        for n in os.listdir(ROOT):
            shutil.rmtree(os.path.join(ROOT, n), ignore_errors=True)
    except OSError:
        pass


class Store:
    def __init__(self, limit=MAX, seg=SEG):
        self.limit, self.seg, self.lock = limit, seg, threading.Lock()
        os.makedirs(ROOT, exist_ok=True)
        self.dir = tempfile.mkdtemp(dir=ROOT)
        self.parts, self.start, self.end, self.closed, self.n = [], 0, 0, False, 0      # parts: [begin, lengte, bestand]
        free = shutil.disk_usage(self.dir).free
        self.limit = max(2 * seg, min(limit, free - KEEP_FREE))

    def append(self, data):
        with self.lock:
            if self.closed:
                return
            if not self.parts or self.parts[-1][1] >= self.seg:
                self.n += 1
                self.parts.append([self.end, 0, open(os.path.join(self.dir, f"{self.n}.ts"), "w+b")])
                while self.end - self.start > self.limit and len(self.parts) > 2:
                    b, ln, f = self.parts.pop(0)
                    self._drop(f)
                    self.start = b + ln
            p = self.parts[-1]
            p[2].seek(p[1])
            p[2].write(data)
            p[1] += len(data)
            self.end += len(data)

    @staticmethod
    def _drop(f):
        try:
            f.close()
            os.remove(f.name)
        except OSError:
            pass

    def read(self, off, n):
        with self.lock:
            if self.closed or off < self.start or off >= self.end:
                return b""
            i = bisect.bisect_right([p[0] for p in self.parts], off) - 1
            b, ln, f = self.parts[i]
            f.seek(off - b)
            return f.read(min(n, b + ln - off))

    def close(self):
        with self.lock:
            self.closed = True
            for p in self.parts:
                self._drop(p[2])
            self.parts = []
        shutil.rmtree(self.dir, ignore_errors=True)


class Index:
    """Krijgt de stream vanaf het eerste complete beeld; onthoudt (tijd, plek) van elk compleet beeld."""

    def __init__(self, kind, vpid, has_key):
        self.kind, self.vpid, self.has_key = kind, vpid, has_key
        self.apid, self.a_now = None, None      # geluidsspoor en tot welke tijd dat binnen is
        self.t, self.off, self.now, self.prev = [], [], 0.0, None
        self.rest, self.pos = b"", 0            # pos = plek in de stream van het begin van rest
        self.pes, self.pes_at, self.left = b"", 0, 0

    def feed(self, data):
        if self.vpid is None:
            return
        b = self.rest + data
        hi, lo, i, n = self.vpid >> 8, self.vpid & 0xFF, 0, len(b)
        while i + 188 <= n:
            if b[i] != 0x47:
                j = b.find(b"\x47", i + 1)
                while 0 <= j and j + 188 < n and b[j + 188] != 0x47:
                    j = b.find(b"\x47", j + 1)
                if j < 0:
                    i = n
                    break
                i = j
                continue
            if b[i + 2] == lo and b[i + 1] & 0x1F == hi:
                if b[i + 1] & 0x40:
                    self._start(b[i:i + 188], self.pos + i)
                elif self.left:
                    self._more(b[i:i + 188])
            elif self.apid is not None and b[i + 1] & 0x40 and (b[i + 1] & 0x1F) << 8 | b[i + 2] == self.apid:
                self._audio(b[i:i + 188])
            i += 188
        self.rest = b[i:]
        self.pos += i

    @staticmethod
    def _pay(p):
        if not p[3] & 0x10:
            return b""
        return p[5 + p[4]:] if p[3] & 0x20 else p[4:]

    def _start(self, p, at):
        d = self._pay(p)
        self.left = 0
        if d[:3] != b"\0\0\1" or len(d) < 14:
            return
        if d[7] & 0x80:
            pts = ((d[9] >> 1 & 7) << 30 | d[10] << 22 | d[11] >> 1 << 15 | d[12] << 7 | d[13] >> 1)
            if self.prev is not None:
                dt = (pts - self.prev) & 0x1FFFFFFFF
                if dt >= 1 << 32:
                    dt -= 1 << 33
                dt /= 90000
                if not -2 < dt < 5:
                    dt = 0.04                    # tijd in de stream versprongen (bv. na opnieuw verbinden)
                self.raw += dt
            else:
                self.raw = 0.0
            self.prev = pts
            self.now = max(self.now, self.raw)
        self.pes, self.pes_at, self.left = d[9 + d[8]:], at, 8
        self._look()

    def _audio(self, p):
        d = self._pay(p)
        if self.prev is None or len(d) < 14 or d[:3] != b"\0\0\1" or not d[7] & 0x80:
            return
        pts = ((d[9] >> 1 & 7) << 30 | d[10] << 22 | d[11] >> 1 << 15 | d[12] << 7 | d[13] >> 1)
        dt = (pts - self.prev) & 0x1FFFFFFFF
        dt = (dt - (1 << 33) if dt >= 1 << 32 else dt) / 90000
        if -5 < dt < 5:
            self.a_now = self.raw + dt

    def ready(self):
        """Tot welke tijd beeld én geluid binnen zijn. Geluid komt in een tv-stream vaak een halve tot hele seconde na het beeld."""
        if self.a_now is None or self.now - self.a_now > 4:
            return self.now
        return min(self.now, self.a_now)

    def _more(self, p):
        self.pes += self._pay(p)
        self.left -= 1
        self._look()

    def _look(self):
        if self.has_key(self.kind, self.pes):
            self.left = 0
            if not self.off or self.pes_at > self.off[-1]:
                self.t.append(max(self.raw, self.t[-1] if self.t else 0.0))
                self.off.append(self.pes_at)

    def trim(self, start):
        k = bisect.bisect_left(self.off, start)
        if k:
            del self.off[:k], self.t[:k]

    def find(self, t):
        """(tijd, plek) van het laatste complete beeld op of voor t."""
        if not self.t:
            return None
        i = max(0, bisect.bisect_right(self.t, t) - 1)
        return self.t[i], self.off[i]

    def find_off(self, off):
        """tijd van het laatste complete beeld op of voor plek off"""
        return self.t[max(0, bisect.bisect_right(self.off, off) - 1)] if self.t else 0.0
