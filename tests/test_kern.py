"""Snelle automatische tests voor de kernlogica van ZoomTV (zonder beeld, zonder internet).

Draaien:  py -m unittest discover -s tests -p "test_*.py"
bouw_exe.ps1 doet dit vóór elke build: faalt er een test, dan wordt er niets gebouwd.
"""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import iptv_core as core          # noqa: E402
import config                     # noqa: E402


class ZenderNamen(unittest.TestCase):
    def test_landcode_en_superschrift(self):
        self.assertEqual(core.tidy_name("NL: NPO 1 ¹⁰⁸⁰ᵖ"), ("NPO 1", "1080p"))
        self.assertEqual(core.tidy_name("NL: ESPN 1 ¹⁰⁸⁰ᵖ ʰᵉᵛᶜ"), ("ESPN 1", "1080p HEVC"))
        self.assertEqual(core.tidy_name("|NL| RTL 4"), ("RTL 4", ""))
        self.assertEqual(core.tidy_name("[UK] BBC One HD"), ("BBC One HD", ""))
        self.assertEqual(core.tidy_name("DE: Das Erste ᴿᴬᵂ"), ("Das Erste", "RAW"))

    def test_merknamen_blijven_staan(self):
        self.assertEqual(core.tidy_name("BBC: News")[0], "BBC: News")
        self.assertEqual(core.tidy_name("NPO RADIO 1")[0], "NPO RADIO 1")

    def test_niets_over_dan_origineel(self):
        self.assertEqual(core.tidy_name("UK: ")[0], "UK:")

    def test_gidskoppeling_blijft_op_oude_naam(self):
        c = core.Channel(name="NL: NPO 1 ¹⁰⁸⁰ᵖ", url="u")
        core.tidy_names([c])
        self.assertEqual((c.name, c.tag, c.raw_name, c.tvg_name), ("NPO 1", "1080p", "NL: NPO 1 ¹⁰⁸⁰ᵖ", "NL: NPO 1 ¹⁰⁸⁰ᵖ"))
        core.tidy_names([c], on=False)                 # terugzetten
        self.assertEqual((c.name, c.tag), ("NL: NPO 1 ¹⁰⁸⁰ᵖ", ""))
        core.tidy_names([c])                           # en weer aan: zelfde uitkomst
        self.assertEqual(c.name, "NPO 1")


class EventZenders(unittest.TestCase):
    def test_vormen(self):
        nu = dt.datetime(2026, 12, 13, 12, 0)
        t, ts = core.parse_event("Nr.: 2 - 13:25: PDC Darts WK Darts (Ronde 1)", now=nu)
        self.assertEqual(t, "PDC Darts WK Darts (Ronde 1)")
        self.assertEqual(dt.datetime.fromtimestamp(ts), dt.datetime(2026, 12, 13, 13, 25))
        t, ts = core.parse_event("NHL 1: 2026-12-14 00:00 - Bruins vs. Hurricanes")
        self.assertEqual(t, "NHL 1 · Bruins vs. Hurricanes")
        self.assertEqual(dt.datetime.fromtimestamp(ts), dt.datetime(2026, 12, 14, 0, 0))
        self.assertEqual(core.parse_event("2026-12-13 15:00: Extra Event: 03: Bournemouth at Arsenal")[0],
                         "Bournemouth at Arsenal")
        self.assertEqual(core.parse_event("ESPN Plus 2: 13-12-2026 14:00 PDC Darts")[0], "ESPN Plus 2 · PDC Darts")

    def test_geen_event(self):
        for n in ("NPO 1", "RTL 7", "Film 1: 1917", "Amazon Premier League (Elke Zaterdag 13:30)"):
            self.assertEqual(core.parse_event(n), (n, 0.0))

    def test_label(self):
        nu = dt.datetime(2026, 12, 13, 12, 0)
        self.assertEqual(core.event_label(dt.datetime(2026, 12, 13, 19, 0).timestamp(), nu), "begint om 19:00")
        self.assertEqual(core.event_label(dt.datetime(2026, 12, 14, 0, 30).timestamp(), nu), "begint morgen 00:30")
        self.assertEqual(core.event_label(dt.datetime(2026, 12, 13, 10, 0).timestamp(), nu), "begonnen om 10:00")
        self.assertEqual(core.event_label(dt.datetime(2026, 12, 1, 10, 0).timestamp(), nu), "afgelopen")


class MijnMedia(unittest.TestCase):
    def test_namen(self):
        import media
        self.assertEqual(media.parse_name("D:/Films/The.Matrix.1999.1080p.BluRay.x264.mkv"),
                         dict(kind="movie", title="The Matrix", year="1999"))
        self.assertEqual(media.parse_name("D:/Films/1917 (2019) [2160p].mkv")["title"], "1917")
        e = media.parse_name("D:/Series/Breaking.Bad.S01E03.And.the.Bags.in.the.River.720p.mkv")
        self.assertEqual((e["kind"], e["title"], e["season"], e["episode"], e["ep_title"]),
                         ("series", "Breaking Bad", 1, 3, "And the Bags in the River"))
        self.assertEqual(media.parse_name("D:/Series/Lost 4x05 The Constant.avi")["episode"], 5)


class GroepNamen(unittest.TestCase):
    def test_hoofdletters(self):
        self.assertEqual(config.tidy_group("NL KANALEN Terugkijken + Overig"), "NL Kanalen Terugkijken + Overig")
        self.assertEqual(config.tidy_group("INTERNATIONAL NEWS CHANNELS"), "International News Channels")
        self.assertEqual(config.tidy_group("GAMEPASS NHL/NFL/MLB/NBA (LIVE)"), "Gamepass NHL/NFL/MLB/NBA (Live)")
        self.assertEqual(config.tidy_group("ESPN+ en HBO Events"), "ESPN+ en HBO Events")
        self.assertEqual(config.tidy_group("Amerika / USA ABC Regionals"), "Amerika / USA ABC Regionals")
        self.assertEqual(config.tidy_group(""), "")


class Playlist(unittest.TestCase):
    M3U = ('#EXTM3U url-tvg="http://gids.example/epg.xml"\n'
           '#EXTINF:-1 tvg-id="npo1.nl" tvg-name="NPO 1" tvg-logo="http://l/1.png" group-title="NL",NL: NPO 1\n'
           'http://s/1.ts\n'
           '#EXTINF:-1 group-title="UK",BBC One\n'
           'http://s/2.ts\n')

    def test_m3u(self):
        chans, header = core.parse_m3u(self.M3U)
        self.assertEqual(len(chans), 2)
        self.assertEqual((chans[0].name, chans[0].tvg_id, chans[0].group, chans[0].url),
                         ("NL: NPO 1", "npo1.nl", "NL", "http://s/1.ts"))
        self.assertEqual(header.get("url-tvg"), "http://gids.example/epg.xml")


class Gids(unittest.TestCase):
    def test_xmltv_en_nu_straks(self):
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        f = lambda t: t.strftime("%Y%m%d%H%M%S +0000")
        xml = ('<?xml version="1.0"?><tv><channel id="npo1.nl"><display-name>NPO 1</display-name></channel>'
               f'<programme start="{f(now - dt.timedelta(minutes=10))}" stop="{f(now + dt.timedelta(minutes=20))}" '
               'channel="npo1.nl"><title>Journaal &amp; Weer</title></programme>'
               f'<programme start="{f(now + dt.timedelta(minutes=20))}" stop="{f(now + dt.timedelta(minutes=60))}" '
               'channel="npo1.nl"><title>Studio Sport</title></programme></tv>')
        epg = core.Epg.from_bytes(xml.encode("utf-8"))
        c = core.Channel(name="NPO 1", url="u", tvg_id="npo1.nl")
        cur, nxt = epg.now_next(c)
        self.assertEqual(cur[2], "Journaal & Weer")
        self.assertEqual(nxt[2], "Studio Sport")

    def _gids(self, cid, name, title):
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        f = lambda t: t.strftime("%Y%m%d%H%M%S +0000")
        return core.Epg.from_bytes((f'<tv><channel id="{cid}"><display-name>{name}</display-name></channel>'
                                    f'<programme start="{f(now - dt.timedelta(minutes=5))}" '
                                    f'stop="{f(now + dt.timedelta(minutes=30))}" channel="{cid}"><title>{title}</title>'
                                    '</programme></tv>').encode("utf-8"))

    def test_tweede_gids_vult_alleen_aan(self):
        eigen = self._gids("npo1.nl", "NPO 1", "Eigen")
        extra = self._gids("x.npo1", "NPO 1", "Extra")
        extra._merge(self._gids("tlc.uk", "TLC", "Uit extra"))
        self.assertEqual(eigen.merge_extra(extra), 2)
        npo = core.Channel(name="NPO 1", url="a")
        tlc = core.Channel(name="TLC", url="b")
        self.assertEqual(eigen.now_next(npo)[0][2], "Eigen")        # eigen gids gaat voor
        self.assertEqual(eigen.now_next(tlc)[0][2], "Uit extra")    # ontbrekende zender aangevuld

    def test_zelf_koppelen(self):
        g = self._gids("npo1.nl", "NPO 1", "Journaal")
        c = core.Channel(name="Iets heel anders", url="http://s/9.ts")
        self.assertIsNone(g.now_next(c)[0])
        g.manual = {"http://s/9.ts": "npo1.nl"}
        self.assertEqual(g.now_next(c)[0][2], "Journaal")
        self.assertEqual(g.channel_choices(), [("NPO 1", "npo1.nl")])

    def test_tijd(self):
        t = core.parse_xmltv_time("20261203193000 +0100")
        self.assertEqual(t.astimezone(dt.timezone.utc).hour, 18)


class Xtream(unittest.TestCase):
    def test_link_herkennen(self):
        r = core.parse_xtream_url("http://srv.example:8080/get.php?username=jan&password=geheim&type=m3u_plus")
        self.assertEqual(r, ("http://srv.example:8080", "jan", "geheim"))


class Bijwerken(unittest.TestCase):
    def test_versies(self):
        try:
            import updater
        except ImportError:            # zonder PySide6 (bv. op een server) overslaan
            self.skipTest("PySide6 niet geïnstalleerd")
        self.assertTrue(updater.is_newer("v7.5.6", "7.5.5"))
        self.assertTrue(updater.is_newer("7.10.0", "7.9.9"))
        self.assertFalse(updater.is_newer("v7.5.5", "7.5.5"))
        self.assertFalse(updater.is_newer("", "7.5.5"))


class FilmTeksten(unittest.TestCase):
    def setUp(self):
        try:
            import vod
        except ImportError:
            self.skipTest("PySide6 niet geïnstalleerd")
        self.vod = vod

    def test_duur(self):
        self.assertEqual(self.vod.fmt_duration("01:42:52"), "1 u 43 min")
        self.assertEqual(self.vod.fmt_duration("00:57:06"), "57 min")
        self.assertEqual(self.vod.fmt_duration("abc"), "abc")

    def test_afleveringstitel(self):
        self.assertEqual(self.vod.clean_ep_title("Blue Planet II 4K HDR",
                                                 "Blue Planet II 4K HDR - S01E03 - Coral Reefs"), "Coral Reefs")
        self.assertEqual(self.vod.clean_ep_title("X", "S02E05 Pilot"), "Pilot")


if __name__ == "__main__":
    unittest.main()
