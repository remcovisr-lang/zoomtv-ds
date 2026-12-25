"""ZoomTV - Mijn media: films en series van je eigen pc (mappen die je kiest).

De pagina's zijn gewone Films/Series-pagina's (vod.VodPage), alleen komen de titels uit een eigen
bibliotheek in plaats van het Xtream-account. Namen worden uit de bestandsnaam gehaald
('The.Matrix.1999.1080p.BluRay.mkv' -> 'The Matrix', 1999; 'Show.Name.S01E03.Titel.mkv' -> serie,
seizoen 1, aflevering 3). Met een (gratis) TMDB-sleutel komen er posters, jaartal, beoordeling,
genre, regisseur, cast en een Nederlandse samenvatting bij.
"""
import vangnet
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from iptv_core import VodItem

VIDEO_EXT = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".mts", ".wmv", ".mpg", ".mpeg",
             ".webm", ".flv", ".vob", ".ogv", ".3gp"}
SUB_EXT = {".srt", ".ass", ".ssa", ".sub", ".vtt"}

# alles vanaf het eerste 'technische' woord hoort niet meer bij de titel
_TECH = re.compile(r"(?i)\b(2160p|1080p|1080i|720p|576p|480p|4k|uhd|hdr10\+?|hdr|dv|dolby|atmos|bluray|blu-ray|"
                   r"bdrip|brrip|bdremux|remux|web-?dl|webrip|web|hdtv|dvdrip|dvd|x264|x265|h\.?264|h\.?265|hevc|"
                   r"avc|aac\d?|ac3|eac3|dts|ddp?5\.?1|5\.1|7\.1|truehd|proper|repack|extended|unrated|"
                   r"remastered|limited|internal|multi|nl\s?subs?|subs?|nlsub|amzn|atvp?|dsnp|hmax|nf|vostfr|"
                   r"truefrench|10bit|hybrid|dual)\b")
# reclame/sites vooraan: 'www.UIndex.org - ', '[DEVIL-TORRENTS.PL] '
_SITE = re.compile(r"(?i)^\s*(?:www\.\S+|\[[^\]]*\])\s*-?\s*")
_EP = re.compile(r"(?i)\bS(\d{1,2})\s*E(\d{1,3})\b|\b(\d{1,2})x(\d{2})\b")
_YEAR = re.compile(r"\b(19[2-9]\d|20[0-4]\d)\b")


def _clean(s):
    s = re.sub(r"[._]+", " ", s)
    s = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip(" -–()")


def parse_name(path):
    """{'kind': 'movie'|'series', 'title', 'year', 'season', 'episode', 'ep_title'} uit pad en bestandsnaam."""
    base = html.unescape(os.path.splitext(os.path.basename(path))[0])
    base = _SITE.sub("", base)
    # punten pas als scheiding zien als de naam geen spaties heeft ('The.Pitt.S02E10'); anders blijven
    # '7.00 A.M.' en 'Dr. Who' heel
    s = re.sub(r"[._]+", " ", base) if " " not in base.strip() else base.replace("_", " ")
    m = _EP.search(s)
    if m:
        season = int(m.group(1) or m.group(3))
        ep = int(m.group(2) or m.group(4))
        show = _clean(s[:m.start()])
        if not show:          # 'S01E03.mkv' in een map 'Serienaam/Seizoen 1'
            parent = os.path.basename(os.path.dirname(path))
            if re.match(r"(?i)^(season|seizoen|s)\s*\d+$", parent):
                parent = os.path.basename(os.path.dirname(os.path.dirname(path)))
            show = _clean(parent)
        ym = _YEAR.search(show)
        year = ""
        if ym and ym.start() > 0:
            year = ym.group(1)
            show = _clean(show[:ym.start()])
        rest = s[m.end():]
        t = _TECH.search(rest)
        ep_title = (rest[:t.start()] if t else rest).strip(" -–.()[]")
        ep_title = re.sub(r"\s{2,}", " ", ep_title).strip()
        # tijden als afleveringstitel ('7.00 A.M', '700 A M', '8 00 P M') -> '7:00 AM'
        tm = re.match(r"(?i)^(\d{1,2})[.:\s]?(\d{2})\s*([ap])\.?\s*m\.?$", ep_title)
        if tm:
            ep_title = f"{int(tm.group(1))}:{tm.group(2)} {tm.group(3).upper()}M"
        if show.islower():
            show = show.title()
        return dict(kind="series", title=show or base, year=year, season=season, episode=ep, ep_title=ep_title)
    t = _TECH.search(s)
    head = s[:t.start()] if t else s
    years = list(_YEAR.finditer(head))
    year = ""
    if years and years[-1].start() > 0:          # titel mag zelf een jaartal zijn ('1917', '2012')
        y = years[-1]
        year = y.group(1)
        head = head[:y.start()]
    title = _clean(head) or _clean(base)
    if title.islower():
        title = title.title()
    return dict(kind="movie", title=title, year=year)


def _norm(t):
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def series_folder(path, root):
    """Naam van de seriemap ('Star Trek - Strange New Worlds') als het bestand daarin staat, anders ''."""
    d = os.path.dirname(path)
    rel = os.path.relpath(d, root)
    if rel in (".", ""):
        return ""
    parts = rel.split(os.sep)
    return parts[0]


# ------------------------------------------------------------------ TMDB
class Tmdb:
    """Kleine TMDB-koppeling met eigen opslag (zoekresultaten en details), in het Nederlands."""
    IMG = "https://image.tmdb.org/t/p/w342"

    def __init__(self, key, cache_file):
        self.key = (key or "").strip()
        self.cache_file = cache_file
        self.lock = threading.Lock()
        try:
            with open(cache_file, encoding="utf-8") as f:
                self.cache = json.load(f)
        except (OSError, ValueError):
            self.cache = {}
        self._dirty = False
        self._genres = None

    def save(self):
        if not self._dirty:
            return
        try:
            os.makedirs(os.path.dirname(self.cache_file), exist_ok=True)
            with self.lock:
                data = json.dumps(self.cache, ensure_ascii=False)
            with open(self.cache_file + ".tmp", "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(self.cache_file + ".tmp", self.cache_file)
            self._dirty = False
        except OSError:
            vangnet.quiet()

    def _get(self, path, **params):
        if not self.key:
            return None
        params.setdefault("language", "nl-NL")
        headers = {"Accept": "application/json", "User-Agent": "ZoomTV"}
        if self.key.startswith("eyJ"):                   # 'API Read Access Token' (v4)
            headers["Authorization"] = "Bearer " + self.key
        else:                                           # 'API Key' (v3)
            params["api_key"] = self.key
        url = "https://api.themoviedb.org/3" + path + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.loads(r.read().decode("utf-8"))

    def genres(self):
        if self._genres is None:
            g = {}
            for kind in ("movie", "tv"):
                try:
                    for x in (self._get(f"/genre/{kind}/list") or {}).get("genres", []):
                        g[x["id"]] = x["name"]
                except Exception:
                    vangnet.quiet()
            self._genres = g
        return self._genres

    def search(self, kind, title, year=""):
        """Beste treffer (dict) of {} (ook onthouden als 'niets gevonden', zodat we niet blijven vragen)."""
        ck = f"s|{kind}|{title.lower()}|{year}"
        with self.lock:
            if ck in self.cache:
                return self.cache[ck]
        res = {}
        if self.key:
            try:
                p = {"query": title}
                if year:
                    p["year" if kind == "movie" else "first_air_date_year"] = year
                hits = (self._get("/search/movie" if kind == "movie" else "/search/tv", **p) or {}).get("results", [])
                if not hits and year:
                    hits = (self._get("/search/movie" if kind == "movie" else "/search/tv",
                                      query=title) or {}).get("results", [])
                if hits:
                    h = hits[0]
                    gn = self.genres()
                    res = dict(id=h.get("id"), title=h.get("title") or h.get("name") or title,
                               year=(h.get("release_date") or h.get("first_air_date") or "")[:4],
                               rating=float(h.get("vote_average") or 0),
                               plot=h.get("overview") or "",
                               poster=(self.IMG + h["poster_path"]) if h.get("poster_path") else "",
                               genre=", ".join(gn.get(g, "") for g in h.get("genre_ids", []) if gn.get(g)))
            except Exception:
                return {}                    # netwerkfout: niet onthouden, later opnieuw proberen
        with self.lock:
            self.cache[ck] = res
            self._dirty = True
        return res

    def season(self, tmdb_id, sn):
        """{afleveringsnummer: (titel, samenvatting)} van een seizoen (Nederlands, anders Engels)."""
        if not tmdb_id:
            return {}
        ck = f"z|{tmdb_id}|{sn}"
        with self.lock:
            if ck in self.cache:
                return {int(k): tuple(v) for k, v in self.cache[ck].items()}
        try:
            d = self._get(f"/tv/{tmdb_id}/season/{sn}") or {}
        except Exception:
            return {}
        out = {}
        for e in d.get("episodes", []):
            name = e.get("name") or ""
            if re.match(r"(?i)^aflevering \d+$", name):       # TMDB-standaardnaam: niets aan
                name = ""
            out[int(e.get("episode_number") or 0)] = (name, e.get("overview") or "")
        with self.lock:
            self.cache[ck] = {str(k): list(v) for k, v in out.items()}
            self._dirty = True
        return out

    def details(self, kind, tmdb_id):
        """Regisseur/makers, cast, duur en (bij een lege NL-samenvatting) de Engelse."""
        if not tmdb_id:
            return {}
        ck = f"d|{kind}|{tmdb_id}"
        with self.lock:
            if ck in self.cache:
                return self.cache[ck]
        try:
            d = self._get(f"/{'movie' if kind == 'movie' else 'tv'}/{tmdb_id}", append_to_response="credits") or {}
        except Exception:
            return {}
        out = {}
        cr = d.get("credits") or {}
        if kind == "movie":
            out["director"] = ", ".join(c["name"] for c in cr.get("crew", []) if c.get("job") == "Director")[:120]
            if d.get("runtime"):
                out["duration"] = f"{d['runtime'] // 60:02d}:{d['runtime'] % 60:02d}:00"
        else:
            out["director"] = ", ".join(c.get("name", "") for c in d.get("created_by", []))[:120]
        out["cast"] = ", ".join(c["name"] for c in cr.get("cast", [])[:6])
        if not d.get("overview"):
            try:
                en = self._get(f"/{'movie' if kind == 'movie' else 'tv'}/{tmdb_id}", language="en-US") or {}
                out["plot"] = en.get("overview") or ""
            except Exception:
                vangnet.quiet()
        else:
            out["plot"] = d["overview"]
        with self.lock:
            self.cache[ck] = out
            self._dirty = True
        return out


# ------------------------------------------------------------------ zonder sleutel: TVmaze + iTunes
class Keyless(Tmdb):
    """Zelfde aanroepen als Tmdb, maar zonder account of sleutel:
    series via TVmaze (Engels, met afleveringstitels), films via de Nederlandse iTunes-winkel."""

    def __init__(self, cache_file):
        super().__init__("", cache_file)
        self.key = ""

    @staticmethod
    def _json(url):
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "ZoomTV"})
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.loads(r.read().decode("utf-8"))

    @staticmethod
    def _text(htm):
        return html.unescape(re.sub(r"<[^>]+>", "", htm or "")).strip()

    def search(self, kind, title, year=""):
        ck = f"k2|{kind}|{title.lower()}|{year}"
        with self.lock:
            if ck in self.cache:
                return self.cache[ck]
        res = {}
        try:
            if kind == "movie":
                q = urllib.parse.urlencode({"term": title, "media": "movie", "entity": "movie",
                                            "country": "nl", "limit": 10})
                hits = (self._json("https://itunes.apple.com/search?" + q) or {}).get("results", [])
                if year:          # zelfde jaar (of 1 jaar ernaast); een film uit een heel ander jaar is een andere film
                    hits.sort(key=lambda h: abs(int((h.get("releaseDate") or "0")[:4] or 0) - int(year)))
                    hits = [h for h in hits if abs(int((h.get("releaseDate") or "0")[:4] or 0) - int(year)) <= 1]
                if hits:
                    h = hits[0]
                    art = h.get("artworkUrl100") or ""
                    res = dict(id=h.get("trackId"), title=h.get("trackName") or title,
                               year=(h.get("releaseDate") or "")[:4], rating=0.0,
                               plot=h.get("longDescription") or h.get("shortDescription") or "",
                               poster=art.replace("100x100bb", "600x900bb") if art else "",
                               genre=h.get("primaryGenreName") or "",
                               director=h.get("artistName") or "",
                               runtime=int(h.get("trackTimeMillis") or 0) // 60000)
                else:
                    res = self._wiki(title, year)        # niet bij Apple: Wikipedia (Engels) als reserve
            else:
                h = None
                # 'Star Trek - Strange New Worlds' heet bij TVmaze 'Star Trek: Strange New Worlds'
                for q in dict.fromkeys((title, title.replace(" - ", ": "), re.sub(r"\s*[-:]\s*", " ", title))):
                    try:
                        h = self._json("https://api.tvmaze.com/singlesearch/shows?" + urllib.parse.urlencode({"q": q}))
                    except urllib.error.HTTPError as e:
                        if e.code != 404:
                            raise
                        h = None
                    if h:
                        break
                if h:
                    img = h.get("image") or {}
                    res = dict(id=h.get("id"), title=h.get("name") or title, year=(h.get("premiered") or "")[:4],
                               rating=float((h.get("rating") or {}).get("average") or 0),
                               plot=self._text(h.get("summary")), poster=img.get("medium") or img.get("original") or "",
                               genre=", ".join(h.get("genres") or []))
        except urllib.error.HTTPError as e:
            if e.code != 404:                # 404 = niet gevonden: wel onthouden
                return {}
        except Exception:
            return {}                        # netwerkfout: later opnieuw proberen
        with self.lock:
            self.cache[ck] = res
            self._dirty = True
        return res

    def _wiki(self, title, year):
        """Filmsamenvatting en poster van Wikipedia: 'Titel (2026 film)', anders 'Titel (film)'."""
        for page in ([f"{title} ({year} film)"] if year else []) + [f"{title} (film)", title]:
            try:
                d = self._json("https://en.wikipedia.org/api/rest_v1/page/summary/"
                               + urllib.parse.quote(page.replace(" ", "_")))
            except Exception:
                continue
            desc = (d.get("description") or "").lower()
            if d.get("type") == "disambiguation" or "film" not in desc:
                continue
            img = (d.get("originalimage") or d.get("thumbnail") or {}).get("source") or ""
            return dict(id=f"wiki:{d.get('title')}", title=title, year=year or "", rating=0.0,
                        plot=d.get("extract") or "", poster=img, genre="", director="", runtime=0)
        return {}

    def details(self, kind, item_id):
        if not item_id:
            return {}
        ck = f"kd|{kind}|{item_id}"
        with self.lock:
            if ck in self.cache:
                return self.cache[ck]
        out = {}
        if kind == "movie":
            # alles zat al in het zoekresultaat
            hit = next((v for k, v in self.cache.items() if k.startswith("k2|movie|") and v and v.get("id") == item_id), {})
            out = dict(director=hit.get("director", ""), plot=hit.get("plot", ""))
            if hit.get("runtime"):
                out["duration"] = f"{hit['runtime'] // 60:02d}:{hit['runtime'] % 60:02d}:00"
        else:
            try:
                cast = self._json(f"https://api.tvmaze.com/shows/{item_id}/cast") or []
                out["cast"] = ", ".join(c.get("person", {}).get("name", "") for c in cast[:6])
            except Exception:
                return {}
        with self.lock:
            self.cache[ck] = out
            self._dirty = True
        return out

    def season(self, show_id, sn):
        if not show_id:
            return {}
        ck = f"kz|{show_id}"
        with self.lock:
            eps = self.cache.get(ck)
        if eps is None:
            try:
                eps = [[e.get("season"), e.get("number"), e.get("name") or "", self._text(e.get("summary"))]
                       for e in (self._json(f"https://api.tvmaze.com/shows/{show_id}/episodes") or [])]
            except Exception:
                return {}
            with self.lock:
                self.cache[ck] = eps
                self._dirty = True
        return {int(n or 0): (name, plot) for s_, n, name, plot in eps if s_ == sn}


# ------------------------------------------------------------------ bibliotheek
class LocalLibrary:
    """Doet zich voor als een Xtream-account (zelfde aanroepen), maar met bestanden van de pc."""

    def __init__(self, main):
        self.main = main
        self.files = {"movie": [], "series": {}}     # films: [(pad, info)], series: {serie-sleutel: [(pad, info)]}
        self.scanned = 0
        self._tmdb = None

    @property
    def tmdb(self):
        """Bron voor posters en info: TMDB met een eigen sleutel, anders TVmaze + iTunes (zonder sleutel)."""
        key = (self.main.s.get("tmdb_key") or "").strip()
        if self._tmdb is None or self._tmdb.key != key or (not key) != isinstance(self._tmdb, Keyless):
            from config import SETTINGS_DIR
            self._tmdb = (Tmdb(key, os.path.join(SETTINGS_DIR, "cache", "tmdb.json")) if key else
                          Keyless(os.path.join(SETTINGS_DIR, "cache", "mediainfo.json")))
        return self._tmdb

    def folders(self):
        return [d for d in (self.main.s.get("media_dirs") or []) if d and os.path.isdir(d)]

    def scan(self):
        movies, series = [], {}
        for root in self.folders():
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in ("sample", "samples", "extras")]
                for fn in filenames:
                    ext = os.path.splitext(fn)[1].lower()
                    if ext not in VIDEO_EXT or fn.lower().startswith("sample"):
                        continue
                    path = os.path.join(dirpath, fn)
                    info = parse_name(path)
                    info["root"] = root
                    info["folder"] = os.path.relpath(dirpath, root).split(os.sep)[0] if dirpath != root else ""
                    try:
                        info["added"] = int(os.path.getmtime(path))
                    except OSError:
                        info["added"] = 0
                    if info["kind"] == "series":
                        sf = series_folder(path, root)
                        if sf and _norm(sf).startswith(_norm(info["title"])) and len(_norm(info["title"])) >= 3:
                            info["title"] = _clean(sf) if "." in sf and " " not in sf else sf.strip()
                        try:
                            info["size"] = os.path.getsize(path)
                        except OSError:
                            info["size"] = 0
                        series.setdefault(_norm(info["title"]), []).append((path, info))
                    else:
                        movies.append((path, info))
        for key, eps in series.items():          # zelfde aflevering in meerdere bestanden: het grootste blijft
            best = {}
            for path, info in eps:
                k = (info["season"], info["episode"])
                if k not in best or info.get("size", 0) > best[k][1].get("size", 0):
                    best[k] = (path, info)
            series[key] = sorted(best.values(), key=lambda x: (x[1]["season"], x[1]["episode"]))
            # de mooiste naam voor de hele serie: die van de map, anders de vaakst voorkomende
            names = [i["title"] for _p, i in eps]
            series[key] = [(p, dict(i, title=max(set(names), key=lambda n: (names.count(n), not n.islower()))))
                           for p, i in series[key]]
        self.files = {"movie": movies, "series": series}
        self.scanned = time.time()

    # ---- dezelfde aanroepen als iptv_core.Xtream
    def vod_categories(self, kind):
        self.scan()
        cats, seen = [], set()
        if kind == "movie":
            src = [info for _p, info in self.files["movie"]]
        else:
            src = [eps[0][1] for eps in self.files["series"].values()]
        for info in src:
            cid = self._cat(info)
            if cid not in seen:
                seen.add(cid)
                cats.append((cid, cid))
        return sorted(cats, key=lambda c: c[1].lower())

    @staticmethod
    def _cat(info):
        # categorie = de map direct onder de gekozen map (bijv. 'Kinderfilms'), anders de naam van de map zelf
        return info.get("folder") or os.path.basename(info.get("root", "").rstrip("\\/")) or "Mijn media"

    def vod_items(self, kind):
        if not self.scanned:
            self.scan()
        tm = self.tmdb
        out = []
        if kind == "movie":
            for path, info in self.files["movie"]:
                hit = tm.search("movie", info["title"], info.get("year"))
                out.append(VodItem(kind="movie", id=path, name=hit.get("title") or info["title"],
                                   poster=hit.get("poster", ""), category_id=self._cat(info),
                                   rating=hit.get("rating", 0.0), year=hit.get("year") or info.get("year", ""),
                                   ext="", added=info.get("added", 0), plot=hit.get("plot", ""),
                                   genre=hit.get("genre", "")))
        else:
            for key, eps in self.files["series"].items():
                info = eps[0][1]
                hit = tm.search("tv", info["title"], info.get("year"))
                out.append(VodItem(kind="series", id=key, name=hit.get("title") or info["title"],
                                   poster=hit.get("poster", ""), category_id=self._cat(info),
                                   rating=hit.get("rating", 0.0), year=hit.get("year") or info.get("year", ""),
                                   ext="", added=max(e[1].get("added", 0) for e in eps), plot=hit.get("plot", ""),
                                   genre=hit.get("genre", "")))
        tm.save()
        return out

    def movie_info(self, item_id):
        if not self.scanned:
            self.scan()
        info = next((i for p, i in self.files["movie"] if p == item_id), None) or parse_name(item_id)
        hit = self.tmdb.search("movie", info["title"], info.get("year"))
        det = self.tmdb.details("movie", hit.get("id"))
        self.tmdb.save()
        return dict(plot=det.get("plot") or hit.get("plot", ""), year=hit.get("year") or info.get("year", ""),
                    rating=hit.get("rating", 0.0), genre=hit.get("genre", ""), poster=hit.get("poster", ""),
                    director=det.get("director", ""), cast=det.get("cast", ""), duration=det.get("duration", ""),
                    ext="", tmdb=hit.get("id") or "")

    def series_info(self, key):
        if not self.scanned:
            self.scan()
        eps = self.files["series"].get(key, [])
        info = eps[0][1] if eps else {"title": key}
        hit = self.tmdb.search("tv", info["title"], info.get("year"))
        det = self.tmdb.details("tv", hit.get("id"))
        self.tmdb.save()
        seasons, tm_seasons = {}, {}
        for path, e in sorted(eps, key=lambda x: (x[1]["season"], x[1]["episode"])):
            if hit.get("id") and e["season"] not in tm_seasons:
                tm_seasons[e["season"]] = self.tmdb.season(hit["id"], e["season"])
            tname, tplot = tm_seasons.get(e["season"], {}).get(e["episode"], ("", ""))
            seasons.setdefault(e["season"], []).append(dict(id=path, ext="", num=e["episode"],
                                                            title=tname or e.get("ep_title") or f"Aflevering {e['episode']}",
                                                            plot=tplot, duration=""))
        self.tmdb.save()
        return dict(plot=det.get("plot") or hit.get("plot", ""), year=hit.get("year") or info.get("year", ""),
                    rating=hit.get("rating", 0.0), genre=hit.get("genre", ""), poster=hit.get("poster", ""),
                    director=det.get("director", ""), cast=det.get("cast", ""), seasons=seasons,
                    tmdb=hit.get("id") or "")

    @staticmethod
    def movie_url(item_id, ext=""):
        return item_id

    @staticmethod
    def episode_url(ep_id, ext=""):
        return ep_id


def make_pages(main):
    """Twee pagina's (Mijn films, Mijn series) met dezelfde bediening als Films en Series."""
    from vod import VodPage

    class MediaPage(VodPage):
        NO_SOURCE = ("Nog geen mappen gekozen.\n\nKies je mappen met films en series via "
                     "Instellingen > Mijn media.")
        REFRESH_H = 0.25                        # mappen elk kwartier opnieuw bekijken
        GROUP_CATS = False                      # categorieën = je eigen mappen, zonder kopjes

        def __init__(self, main, kind, lib):
            self.lib = lib
            super().__init__(main, kind)

        @property
        def xt(self):
            return self.lib if self.lib.folders() else None

        def _cache_file(self):
            return self.main._cache_path(f"media_{self.kind}")

    lib = LocalLibrary(main)
    return lib, MediaPage(main, "movie", lib), MediaPage(main, "series", lib)


def make_hub(main, films, series):
    """Pagina 'Mijn media': bovenaan Films | Series, Mappen…, Opnieuw zoeken; daaronder de gekozen pagina."""
    from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QStackedWidget, QLabel
    from PySide6.QtCore import Qt
    import ui_theme as T

    hub = QWidget()
    v = QVBoxLayout(hub)
    v.setContentsMargins(12, 8, 12, 0)
    v.setSpacing(4)
    bar = QHBoxLayout()
    stack = QStackedWidget()
    stack.addWidget(films)
    stack.addWidget(series)
    btns = []
    for n, (label, icon) in enumerate((("  Films", "film"), ("  Series", "series"))):
        b = QPushButton(label)
        b.setIcon(T.ui_qicon(icon, 16))          # licht, en donker op de witte 'gekozen' knop
        b.setCheckable(True)
        b.setChecked(n == 0)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _=False, k=n: (stack.setCurrentIndex(k), [x.setChecked(i == k) for i, x in enumerate(btns)]))
        btns.append(b)
        bar.addWidget(b)
    hub.note = QLabel("")
    hub.note.setObjectName("Muted")
    bar.addSpacing(12)
    bar.addWidget(hub.note)
    bar.addStretch(1)

    def rescan():
        for pg in (films, series):
            pg.loaded, pg.loaded_at, pg.loading = False, 0, False
        try:
            os.remove(main._cache_path("media_movie"))
            os.remove(main._cache_path("media_series"))
        except OSError:
            vangnet.quiet()
        stack.currentWidget().ensure_loaded()
        main.osd("Mijn media is bijgewerkt", 1800)

    again = QPushButton("  Opnieuw zoeken")
    again.setIcon(T.micon("refresh", 16))
    again.setToolTip("Mappen opnieuw doorzoeken (nieuwe of verplaatste bestanden)")
    again.clicked.connect(rescan)
    dirs = QPushButton("  Mappen…")
    dirs.setIcon(T.micon("folder", 16))
    dirs.setToolTip("Mappen met films en series kiezen (Instellingen > Mijn media)")
    dirs.clicked.connect(lambda: main.open_settings(tab="Mijn media") if "tab" in main.open_settings.__code__.co_varnames
                         else main.open_settings())
    for b in (again, dirs):
        b.setCursor(Qt.PointingHandCursor)
        bar.addWidget(b)
    v.addLayout(bar)
    v.addWidget(stack, 1)
    hub.rescan = rescan
    hub.stack = stack

    def update_note():
        n = len(main.media_lib.folders())
        key = bool((main.s.get("tmdb_key") or "").strip())
        hub.note.setText(f"{n} map{'pen' if n != 1 else ''}  ·  info: " +
                         ("TMDB" if key else "TVmaze (series) en iTunes (films)"))
    hub.update_note = update_note
    hub.showEvent = lambda e: (update_note(), stack.currentWidget().ensure_loaded(), QWidget.showEvent(hub, e))
    return hub
