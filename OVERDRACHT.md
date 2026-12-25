# ZoomTV DS – overdracht

Lees dit eerst aan het begin van elke sessie over ZoomTV DS.

## Wat is het
Zijproject naast ZoomTV (zelfde maker): de volledige ZoomTV-app (bediening, zenders, gids, films/series, lijsten,
opnames plannen, ...) maar met **DirectShow** als speler in plaats van mpv: LAV Splitter Source -> LAV Video ->
**madVR**, LAV Audio -> Windows-geluid (DirectSound). Zoals MPC-HC. De gebruiker vindt madVR + LAV mooi.
ZoomTV zelf blijft gewoon bestaan en wordt los onderhouden (repo `remcovisr-lang/zoomtv`).

## Waar staat wat
- Broncode: `C:\Users\snelk\Downloads\zoomtv-ds` = git-clone van `https://github.com/remcovisr-lang/zoomtv-ds` (privé).
  Op de pc staat git niet in PATH: bijwerken ging via een git-bundle + de Linux-VM van device_bash.
- Instellingen/logboeken: `%APPDATA%\ZoomTV DS` (bij de eerste start overgenomen uit `%APPDATA%\ZoomTV`).
  `directshow.log` = wat de speler doet (filters, openen, fouten).
- Starten: `start.bat` (installeert zo nodig `comtypes`), `start_debug.bat` (met venster voor foutmeldingen).
- Filters: uit het K-Lite Codec Pack van de gebruiker (`C:\Program Files (x86)\K-Lite Codec Pack`), via CoCreateInstance.
  madVR gebruikt zijn eigen instellingen (dezelfde als in MPC-HC).
- `proef\dsproef.py`: de eerste losse proef (24-12-2026, geslaagd).

## Opbouw
- Alle ZoomTV-bestanden zijn één op één gekopieerd van ZoomTV 7.9.1 (commit ebed5d7 + bouw_installer). Verschillen:
  `config.py` (APP_NAME = "ZoomTV DS"), nieuw `dsengine.py`, nieuw `zoomtv_ds.py`, eigen start.bat/start_debug.bat,
  geen bouw/installatie-scripts (die zouden ZoomTV zelf overschrijven!).
- `zoomtv_ds.py` = startpunt: vervangt `MainWindow.init_player` (DSPlayer i.p.v. mpv) en zet mpv-only functies uit
  (VSR, flip, AI-shaders, HDR-automatiek van ZoomTV, Hz-wissel, Superzoom (nog), beeld-in-beeld).
  Zo blijft zoomtv.py gelijk aan ZoomTV en kunnen latere ZoomTV-verbeteringen makkelijk mee.
- `dsengine.DSPlayer` gedraagt zich als CachedPlayer: play(), command()/command_async() (stop, seek, set, cycle,
  loadfile), player["x"], cached(), hold(). Alles DirectShow-werk in één STA-thread met eigen berichtenpomp
  (madVR-venster hoort bij die thread). Eerst de bron openen, daarna pas madVR aan het venster hangen.
  SINDS 24-12 (eerste pc-test): de DirectShow-kant draait in een APART PROCES (`dshost.py`, gestart door DSPlayer,
  JSON-regels via stdin/stdout). In één proces liep de app vast bij zappen en volledig beeld (geen beeld, wel geluid):
  het Qt-venster wachtte met de GIL op het madVR-kindvenster, en de Python-thread van dat venster had de GIL nodig.
  Het host-proces pompt berichten met GetMessage (zonder GIL); opdrachten wekken het met PostThreadMessage(WM_APP).
  'paused-for-cache' = tijd staat > 1,5 s stil tijdens spelen (dan herstart ZoomTV's _buffer_watchdog de zender).
- Sporen via IAMStreamSelect van LAV Splitter (namen "V:", "A:", "S:"). Volume via IBasicAudio (honderdsten dB).

## Stand (24-12-2026, 16:30): gebruiker vindt het "voor nu goed genoeg"
Werkt op de pc: zenders, zappen (0,3-0,9 s), films/series, madVR / MPC Video Renderer / EVR, zoomstanden, Superzoom,
ondertitels (mkv-tekst, losse bestanden, OpenSubtitles).

## Live zenders openen: opgelost op 24-12-2026 (avond)
- Alleen geluid: streams beginnen midden in een beeldreeks; LAV liet dan het beeldspoor weg. `tsrelay.py` (lokaal
  doorgeefluik in het speler-proces) haalt de stream zelf op en geeft door vanaf PAT/PMT + eerste beeld met SPS.
  Films gaan er ook door (Range, nooit 2 verbindingen tegelijk). Op de pc gemeten: 18 van 18 starts met beeld.
- Na zappen soms niets: WM_APP-wekberichten raakten zoek in de berichtenlus van madVR/COM. Nu kijkt de lus altijd.
- Wachten van 2/6/11 s: DNS-opzoeking op de pc van de gebruiker (VPN PrivadoVPN draait; oorzaak niet bewezen).
  `tsrelay.Dns` onthoudt adressen. Bevestigd 24-12 15:52: opzoeken duurde op de achtergrond 11,1 s, openen intussen 0,3-0,9 s. Speelt waarschijnlijk ook in de gewone ZoomTV (mpv).
- LAV-registerwaarde van eerder wordt bij de start weer verwijderd (`_undo_lav_setting`).
- Beeldweergave (rechtsklik > Beeldweergave, `ds_renderer`): madVR, MPC Video Renderer, EVR; alle drie op de pc met beeld.
  EVR+ (custom presenter) is alleen ingebouwd in MPC-HC/ProgDVB en niet los te laden.
- Zelftest: `tests\dstest.bat` -> `dstest.log` (kijkt in het venster of er echt beeld is). Eerst die draaien, dan pas de
  gebruiker laten testen.
- Afspraak met de gebruiker: na deze stap madVR vergelijken met ZoomTV. Ziet hij geen duidelijk verschil, dan stoppen
  en in ZoomTV een knop "Openen in MPC-HC" voor films maken.

- Gebruiker (24-12 15:54): beeld en geluid 'lijkt wel ok'. Nog geen uitspraak of madVR echt mooier is dan ZoomTV.

- madVR-gegevens (Ctrl+J): toets doorsturen naar het speler-proces werkt niet. madVR onthoudt de keuze voor alle
  programma's; `madvr_info.bat` (madVR in hetzelfde proces, proef/dsproef.py) zet het aan/uit.

- 24-12 16:00: gebruiker vindt madVR duidelijk mooier -> doorgaan met ZoomTV DS.

## Superzoom en zoomstanden (24-12-2026, klaar)
- Speler-proces rekent zelf: `zoom_rect` (plaats van het beeld) en `sz_params`. Superzoom = beeld over het hele venster
  plus een HLSL-shader na het schalen: madVR via IMadVRExternalPixelShaders (ps_3_0), MPC Video Renderer via
  IExFilterConfig cmd_addPostScaleShader. EVR kent geen shaders: normaal beeld.
- `tests\meettest.bat` -> `zoomtest.log`: meet witte lijnen na. 18 van 18 goed (venster met verhouding van de 34", op de ASUS).
- madVR's exclusieve modus en zoekbalk staan uit (IMadVRCommand), zodat onze balken zichtbaar blijven.
- Ctrl+J: ook IMadVRCommand keyPress heeft geen effect; `madvr_info.bat` blijft de manier.
- Nog niet: 'Zwarte balken weg (auto)'.

## Ondertitels (24-12-2026)
- `dssubs.py`. Tekstsporen uit mkv: MkvSubs kijkt in tsrelay.Film mee met de bytes die naar LAV gaan (geen extra verbinding),
  en stuurt sporen/regels naar het venster-proces (SubStore). Lokale mkv's gaan daarom ook door het doorgeefluik.
- Getekend door een eigen Qt-laag (make_layer) met ZoomTV's `sub_options()`; los van Superzoom en weergave.
- Losse bestanden (.srt/.vtt/.ass) en OpenSubtitles via dezelfde "sub-add"; timing en taalkeuze zoals in ZoomTV.
- Niet: tekstsporen in mp4. (VobSub vanaf 1.2.3, PGS vanaf 1.1.0, DVB en teletekst bij live tv vanaf 1.2.0.)
- `tests\ondertiteltest.bat` -> `subtest.log`.

## Live pauzeren/terugspoelen en HDR (24-12-2026)
- `tsstore.py`: live-stream doorlopend op schijf (%TEMP%\ZoomTV DS buffer, max 4 GB = ca. 1 uur, 5 GB schijf blijft vrij) + index
  (tijd, plek) per compleet beeld. `tsrelay.Live` schrijft; spelen gebeurt vanaf een gekozen plek. Spoelen = graaf opnieuw
  openen (`_Engine.reopen`), de provider merkt er niets van. ZoomTV's bediening leest `demuxer-cache-state`.
- Verbreekt de provider tijdens pauze, dan verbindt Live zelf opnieuw en gaat verder in dezelfde buffer.
- Windows-HDR automatisch: ZoomTV's eigen `_win_hdr_auto`, beeldtype via `_Graph.gamma()` (mediatype van LAV Video).
  `winhdr.set_hdr` is ingepakt: madVR eerst loslaten (suspend), omzetten, dan verder (resume). Reden: madVR schakelt het
  scherm anders zelf via NVIDIA naar HDR, buiten Windows om.
- Test: `tests\livetest.bat` -> `livetest.log` (nagemaakte provider, beeld toont de tijd).

## Nog te doen (volgorde voorgesteld aan de gebruiker, nog niet gestart)
2. Opnemen (rec-engine 'speler' gebruikt mpv's stream-record; kan ook vanuit tsrelay.Live).
3. Zwarte balken automatisch weg, beeld-in-beeld, ondertitels als plaatje (PGS), DVB/teletekst, tekst in mp4.
4. Installer/exe met eigen AppId en map (nooit die van ZoomTV overschrijven).
- Idee voor de gewone ZoomTV: DNS-geheugen/doorgeefluik uit tsrelay.py overnemen; de trage DNS speelt daar vermoedelijk ook.
  Eerst laten uitproberen of PrivadoVPN uitzetten helpt.
- Superzoom-standaard bij Resetten (R) is 50%/8%; de gebruiker gebruikte 30%/5%.

## Werkafspraken
- Alles in het Nederlands. De gebruiker wil zo min mogelijk zelf doen.
- Bij aanpassingen aan gedeelde code: liever in zoomtv_ds.py/dsengine.py oplossen dan in zoomtv.py.
- Eerst zelf testen (tests\\*.bat op de pc, vooraf vragen: er komt een venster naar voren), dan pas de gebruiker.
- Geen extra start*.bat in de hoofdmap: dat maakte start.bat onvindbaar voor de gebruiker.

## Opnemen en zwarte balken (24-12-2026, 17:00; opnemen op de pc getest 16:52: goed; tests\opnametest.bat, tests\balkentest.bat)
- Opnemen: `tsrelay.Writer` schrijft uit de live-buffer naar het .ts-bestand (geen extra verbinding), met PAT/PMT + compleet
  beeld vooraan. `DSPlayer.record(path, ago)`: ago None = vanaf het beeld dat je ziet (toets O), 0 = vanaf live (geplande
  opname), anders zoveel s terug (lopend programma: begin zit erbij zolang het in de buffer zit).
- Opnieuw verbonden (retry): plakt achter hetzelfde bestand, geen '(deel 2)' zoals in ZoomTV. `_next_record_part` doet niets.
  Andere zender gestart = opname stopt met melding (`ds-rec-error`, gelezen in `_scheduler_tick`).
- Zappen/afsluiten: de Writer maakt eerst af wat al binnen was; daarna pas gaat de buffer weg.
- Achtergrondopnames (HttpRecorder) zijn ongewijzigd uit ZoomTV.
- Zwarte balken (zoomstand 5): `_Engine._check_bars` vraagt elke 3 s het beeld op (madVR: IMadVRFrameGrabber 50%, want
  GetCurrentImage geeft daar het venster; MPCVR: IBasicVideo::GetCurrentImage; EVR: IMFVideoDisplayControl, na uitsnijden niet meer meten), `find_bars` zoekt de randen, `zoom_rect` maakt het beeld zonder balken passend.
  Groter beeld (reclame) = meteen terug, balken = pas na 3 keer hetzelfde.

## HDR van Windows sneller (24-12-2026, 17:00)
Eerst: film starten -> HDR zien -> madVR los -> Windows om -> film opnieuw openen = ca. 11 s. Nu:
- `dssubs.parse_tracks` leest de HDR-soort uit de kop van de mkv -> host stuurt {"hdr": [seq, soort]} -> `zoomtv_ds._on_hdr` zet
  Windows om terwijl LAV nog opent -> "hdr-done" -> `_Engine._hdr_wait` (max 4 s) -> pas dan madVR maken. Live h264 = zeker SDR.
- Beeldtype niet in de kop (mp4, live hevc): oude weg (suspend/resume), maar resume na 0,7 s en `tsrelay.Film._again` geeft de
  al opgehaalde stukjes uit het geheugen (geen 5-6 vragen van 0,4 s).
- Terug naar gewoon beeld: na 3 s (was 15), na stoppen 5 s (was 60; ZoomTV zelf doet het na stoppen eigenlijk nooit).
- Beeldgrijper werkt ook bij HDR (17:32 bevestigd; eerste poging vlak na openen mislukt soms, onschuldig).

## Superzoom schuiven en korte meldingen (24-12-2026, 17:10; op de pc gemeten)
- madVR flitste bij elke stap (shader weghalen + 35-90 ms vertalen + terugzetten): 26 sprongen van ca. 60 px in 5 s. Nu zit de
  stand in de MAAT van het beeld (`SetDestinationPosition` een paar pixels groter dan het venster); de shader leest die
  uit c0 (`_SZ_VAR`, sleutel "maat"). Schuiven = geen shaderwissel meer: 0 sprongen (tests\schuiftest.py), zoommeting 18/18.
  Alleen bij een andere venstermaat komt er een nieuwe shader (na 0,12 s rust).
- MPC Video Renderer flitste niet; krijgt tijdens het schuiven een lichte shader en na 0,5 s de scherpe (`settle`).
- Superzoom sterkte 0% = gelijkmatig uitrekken (sprong eerst terug naar Normaal met zwarte randen).
- `dsosd.MessageOsd`: korte meldingen linksboven. ZoomTV's osd() gaat via mpv 'show-text' en was in DS dus onzichtbaar.
- Tests: tests\superzoomtest.bat (HDR-kop, schuiven, zoommeting), tests\balkentest.bat.

## HDR schakelde steeds aan en uit (24-12-2026, 17:14; opgelost 17:25, bevestigd 17:29: omschakelen 0,3 s, vooraf, 1x)
- Oorzaak: wat LAV aan madVR meldt (`_Graph.gamma`) verandert mee met de HDR-stand van Windows: HDR aan -> "gewoon beeld" ->
  HDR uit -> "HDR" -> ... Viel op doordat de wachttijd van 15 naar 3 s ging.
- Nu: `hevcinfo.py` leest HDR10/HLG uit de SPS van de video zelf (mkv: CodecPrivate; live: begin van de stream). `_Engine.hdr_kind`
  geldt dan voor de hele film/zender; ook zonder dat gegeven geldt "eenmaal HDR = HDR". Noodrem in `zoomtv_ds._win_hdr_auto`:
  binnen dezelfde film nooit van HDR terug naar gewoon.
- Blue Planet II (testfilm van de gebruiker) heeft geen Colour-gegevens in de mkv-kop, vandaar dat 'vooraf' daar niet werkte.

## Eerstvolgende punten
- Zwarte balken: 17:33 werden donkere beelden/logo's voor balken aangezien (20% weggesneden). Nu `find_bars` + `BarWatch`:
  alleen symmetrisch, direct ernaast breed beeld, twee keer gezien, max 14%/19%; alle drie de kleuren tellen. 12 nagemaakte
  gevallen goed op Linux; 17:46-17:50 bij 4 films geen onterechte uitsnede (die films hebben zelf geen balken: 3840x1600).
- Beeld-in-beeld; installer met eigen AppId en map (nooit die van ZoomTV overschrijven).
- Beeld-ondertitels (PGS/DVB), teletekst. DNS duurt soms 11 s (PrivadoVPN? niet bewezen).

## Installer (24-12-2026, 18:05)
- `config.DS_VERSION` = versie van ZoomTV DS (los van ZoomTV's APP_VERSION). Bij elke uitgave ophogen.
- `bouw_installer.bat` -> `bouw_installer.ps1`: onderdelen, tests, PyInstaller (`ZoomTV_DS.spec`), startcontrole van beide programma's,
  Inno Setup (`zoomtv_ds.iss`) -> `installer\ZoomTV-DS-Setup-<versie>.exe`, start die daarna. Verslag in `bouw.log`.
- Eigen AppId en map (`%LOCALAPPDATA%\Programs\ZoomTV DS`), raakt ZoomTV niet. Speler = `ZoomTV DS speler.exe` (console, zonder venster).
- Geïnstalleerd staan directshow.log en dshost.err in `%APPDATA%\ZoomTV DS`; "Diagnose kopiëren" bevat ze.
- start.bat blijft bruikbaar (zelfde instellingen), handig om nieuwe dingen te proberen vóór een uitgave.
- Automatisch bijwerken: zie hieronder (vanaf 1.0.2).
- 1.0.1 (24-12, 18:55): schermbeveiliging sprong aan tijdens kijken (madVR/LAV houden het scherm niet wakker, mpv wel). `_keep_awake` in
  zoomtv_ds.py: SetThreadExecutionState; spelen = scherm aan, opname/geminimaliseerd = pc wakker, pauze/gestopt = vrij.
- 1.0.2 (24-12, 19:00): volledig scherm bij het starten kwam bij de gebruiker gemaximaliseerd op; `_show_initial` opent nu direct
  volledig scherm en kijkt 6 s lang na via Windows zelf (`_real_fullscreen`). Logboek: "venster bij het starten: ...".

## Uitgeven en automatisch bijwerken (vanaf 1.0.2)
- Eigen `updater.py`: kijkt 1x per dag (en via het menu) naar `latest-ds.json` in de openbare repo `remcovisr-lang/zoomtv-releases`.
- Uitgeven: DS_VERSION ophogen, bouw_installer.bat op de pc, exe ophalen (device_stage_files), in zoomtv-releases zetten met
  `latest-ds.json` (version, notes, url, size, sha256), orphan-commit + force push. ALTIJD de nieuwste ZoomTV-installer en `latest.json` laten staan,
  en omgekeerd bij een ZoomTV-uitgave de DS-bestanden laten staan. Alleen de nieuwste installer van elk bewaren.
- Dat doet `tools/uitgeven.py` (in de cloud), inclusief controle van beide downloads.
- Bijwerken stopt eerst het speler-programma, start dan de installer stil; die start ZoomTV DS weer.
- 1.0.3 (24-12, 19:10): 'volledig scherm bij het starten' deed niets doordat start_mode standaard "window" is (en dan gemaximaliseerd
  terugkomt). `_show_initial` zet hem eenmalig op "fullscreen" (`ds_fs_default`). bouw_installer.bat opent de installer niet meer zelf.

## Stand 24-12-2026, 19:08
- 1.0.3 staat openbaar; gebruiker meldt "lijkt oki" (volledig scherm bij starten / bijwerken). Screensaver-oplossing nog niet apart bevestigd.
- Volgende punten: beeld-in-beeld (alleen bij 2 verbindingen), beeld-ondertitels (PGS/DVB) en teletekst, trage DNS (11 s, PrivadoVPN?).

## 1.1.0 (24-12-2026, 19:25)
- Tweede beeld (`tweedebeeld.py`, in zoomtv_ds.py `_open_second`): eigen venster, eigen speler-proces (`DSPlayer(second=True)`, omgeving
  ZOOMTVDS_TWEEDE=1: eigen buffer van 1 GB, ruimt die van het eerste niet op) en eigen account. Klein zwevend of heel scherm op een ander scherm. Zenderlijst
  per account uit de opslag van ZoomTV (`_cache_load`) en daarna vers. Zelfde account met max 1 verbinding: wordt geweigerd / tweede stopt.
  Geluid: één van beide. Het venster wordt nooit opnieuw gemaakt (vlaggen niet wijzigen), anders is madVR zijn venster kwijt.
  Windows-HDR wordt alleen voor het grote beeld geregeld.
- Beeld-ondertitels (`dspgs.py`): PGS uit mkv via dssubs.MkvSubs.on_image -> SubStore.pgs -> SubLayer.layout_image. Vergeleken met ffmpeg: gelijk.
  Nog niet: VobSub, DVB-ondertitels en teletekst op tv-zenders.
- Trage DNS: adressen waarvan het opzoeken > 1 s duurde staan in `%APPDATA%\\ZoomTV DS\\cache\\adressen.json` (14 dagen, ververst op de achtergrond).
  tsrelay.py mag geen config.py importeren (die laadt Qt, zit niet in het speler-programma).
- Test: tests\\tweedetest.bat.
- Getest op de pc 19:28 en 19:30: twee madVR-spelers tegelijk op beide schermen goed (geluid wisselen, zappen, groot/klein, sluiten 1,6 s). De
  'FOUT groot' in die logs kwam door de nep-provider van de test (begon opnieuw bij een tweede kijker); hersteld, bewezen met een losse proef.
- Sluiten: altijd eerst het speler-proces, dan pas het venster (anders 20 s vast: venster en madVR wachten op elkaar).
- 1.1.1 (24-12, 19:55): uitklaplijsten in het tweede beeld waren wit met onleesbare tekst (stijl `QListView transparent` + licht palet). Eigen stijl voor
  de uitklapvensters en `_dark_palette(app)`: donkere basiskleuren voor alles zonder eigen stijl. Gebruiker: twee providers tegelijk werkt.
- 1.1.2 (24-12, 20:05): tweede beeld begint bewust stil (keuze gebruiker) met grote, aanklikbare melding "Geluid uit, druk op M". Gebruiker meldde
  "geen geluid op 2de scherm"; geluid na M is bevestigd (hoorbaar).

## 1.2.0 (24-12-2026, 20:30): ondertitels van tv-zenders en teletekst
- Speler-proces: `tsrelay.Live` geeft elke brok na de index aan `tssubs.TsSubs` (leest de PMT: DVB 0x59, teletekst 0x56). `dvbsub.py` = DVB-plaatjes,
  `ttx.py` = teletekst (kleuren, accenten X/26, links X/27, dubbele hoogte). Een fout daarin stopt alleen de ondertitels, nooit de zender.
- Naar het venster: `live` (ondertitel) en `ttx` (pagina) -> `dssubs.LiveTrack` / `teletekst.Pages`. Tijden zijn die van de index, dus ook goed bij terugspoelen.
- Vanzelf aan: alleen gewone Nederlandse DVB-ondertitels. 888 / slechthorenden pas als je ze kiest; die keuze geldt daarna ook op volgende zenders
  (tot "Uit" of herstart).
- Teletekst-lezer `teletekst.py`: toets X of menu. Pagina's van de zender; geeft die niets door, dan NOS Teletekst via internet
  (`teletekst-data.nos.nl/json/<pagina>`, ververst om de 45 s zolang de lezer open is).
- Tests: `tests/test_tvsubs.py` (coders in `tests/tvmaker.py` staan los van de decoders; ffmpeg toont die testzender ook goed), op de pc
  `tests\teleteksttest.bat` -> ttxtest.log.
- Nog onbekend: of de providers van de gebruiker DVB-ondertitels/teletekst doorgeven. Het logboek meldt per zender "in deze zender: ...".
- Op de pc getest 20:38: 9/9 goed (DVB, 888 in kleur, lezer, NOS via internet). 1.2.0 uitgegeven 24-12, 20:45. Nog niet bevestigd met echte zenders.

## 1.2.1 (24-12-2026, 22:15): haperen op live tv
- Melding gebruiker 21:51 (1.1.1, 1 u 41 op dezelfde zender, met opname): beeld ging haperen. Diagnose: voorraad 1,3 s, kort na opnieuw openen op
  minstens 4 s; de stream kwam dus trager binnen dan nodig. De app vulde nooit bij: na een hik blijft DirectShow dan voorgoed te laat.
- `dsengine.Refill`: bijna leeg (beeld én geluid, `Index.ready`) -> graaf even op pauze tot er 3 s (gauw weer leeg: 5, 7, 8 s) binnen is, hooguit 9 s.
  Logboek: "buffer leeg", "bijgevuld", en elke 10 min "voorraad" (loopt die langzaam af = klokverschil met de geluidskaart).
- Test: `tests/test_buffer.py`, op de pc `tests\hapertest.bat` (eerst oud gedrag, dan met bijvullen) -> hapertest.log.
- Bijwerken: speler stopt nu in een eigen thread (hing 24-12 19:52 in `updater._on_downloaded`).
- Op de pc nagemeten 21:59 (hapertest: provider levert in stoten van 1 s, één hik van 4 s): oud gedrag daarna 10x haperen in 10 s bij 1,4 s
  voorraad, met bijvullen 0x (één onderbreking van 5,3 s). 1.2.1 uitgegeven 24-12, 22:05. Nog niet bevestigd door de gebruiker.

## 1.2.2 (24-12-2026, 22:20)
- Gebruiker bevestigt: teletekst werkt. Gemeld: in het kleine beeld verdween teletekst meteen (de lezer sloot buiten volledig beeld), en in volledig
  beeld zaten balk en bovenmenu in de weg. Nu blijft de lezer ook klein open (`Reader.eventFilter` haalt de toetsen vóór de zenderlijst weg) en komen
  balk, bovenmenu, zenderlijst, mini-gids en zenderbalk niet in beeld zolang teletekst open is (`_quiet`, `_check_edge` in zoomtv_ds.py).
- Toetsen kwamen in een ander programma terecht na werken met de muis daarin: klikken op een laagje maakte ZoomTV niet actief
  (WindowDoesNotAcceptFocus). `KeyboardBack` lost dat op; de eerste klik op het beeld is dan alleen 'terug', geen pauze.
- 1.2.2 uitgegeven 24-12, 22:20. In Linux getest; op de pc nog te bevestigen door de gebruiker.
- Diagnose gebruiker 22:26: alle 10 keer dat een zender openging (22:04-22:26) "geen ondertitels of teletekst" in de PMT: de provider haalt het eruit, dus
  alleen NOS Teletekst. Voorraad op live 19-27 s, geen "buffer leeg" meer. Bijwerken 1.2.1 -> 1.2.2 zonder vastlopen (1.1.1 hing nog, 22:03).

## 1.2.3 (24-12-2026, 22:40)
- VobSub (dvd-ondertitels in mkv): `dvdspu.py`, zelfde route als PGS (spoor krijgt `idx` = de .idx-tekst met formaat en kleuren). Beeldpunten van 720x576/480
  zijn niet vierkant: `dvdspu.shape` rekent met 16:9 of 4:3. Vergeleken met ffmpeg: gelijk. Test: tests/test_vobsub.py.
- Teletekst: knop "Zender" alleen als er pagina's van de zender zijn; na zappen naar een zender zonder teletekst na 6 s vanzelf NOS.
- Tweede beeld (wens gebruiker 22:33: "meer controls en thema support"): `Bar` in tweedebeeld.py gebruikt de knoppen en stijl van `ControlBar`, dus altijd het
  gekozen kleurthema. Erbij: pauze, 10 s terug/vooruit, tijdbalk met programma, LIVE, zoomstand (eigen, onthouden in s["tweede"]["zoom"]), audiospoor, logo,
  vorige zender (Backspace). Pijltjes links/rechts = spoelen (was volume; volume = muiswiel of + en -). Zelfde bediening in het menu van het grote beeld.
  `behind()` telt de gewone voorraad (tot 27 s bij deze provider) niet mee: `base` = achterstand bij het eerste pauzeren/spoelen.
- Tweede scherm = complete tweede ZoomTV (idee gebruiker 22:40), `scherm2.py`. Eigen proces met `ZOOMTVDS_SCHERM2` (naam lokale verbinding) en eigen map
  `%APPDATA%\ZoomTV DS\Scherm 2`; instellingen worden bij elke start vers van de eerste gemaakt (`make_settings`, eigen: OWN), liefst met het andere
  account. Zenderlijst/gids/logo's gedeeld (`config.MAIN_DIR`). Contact: geluid bij één van beide, account met 1 verbinding maar op één scherm (hoofd
  gaat voor), favorieten/geschiedenis terug (`merge_state`), samen dicht, geen eigen updater/systeemvak/afstandsbediening. Eigen directshow.log.
  Het kleine venster (tweedebeeld.py) blijft voor beeld-in-beeld. Tests: tests/test_scherm2.py, op de pc tests\scherm2test.bat.
- 1.2.3 uitgegeven 24-12, 22:55. scherm2test op de pc 22:50: 11/11 goed. De nieuwe balk van het kleine venster is alleen in Linux getest.

## 1.3.0 (25-12-2026, 01:15): opruimen, en geluid dat echt werkt
- Vraag gebruiker 01:06: welke opties zijn nutteloos? 27 instellingen van de mpv-versie deden in ZoomTV DS niets en zijn weg (buffer, decoder, kleurbereik,
  deinterlacing, kwaliteit, interpolatie, RTX VSR, AI, HDR-stand/helderheid/tone mapping, MSI volgen, aansluiting, exclusief, mpv-opties, zelftest), met
  de menu's, de toetsen D en H, en selftest.py, msi_gi.py, beeldinbeeld.py, shaders/ en de oude LEESMIJ. HDR is nu één schakelaar (`hdr_mode` auto/uit).
  Verversingssnelheid: "automatisch per zender" deed niets en is weg; een vaste Hz werkt en gaat bij afsluiten nu ook terug (`_restore_hz`).
  In zoomtv.py zit nog mpv-code die niet meer aangeroepen wordt of via `_nothing` uit staat; bewust laten staan (risico zonder winst voor de gebruiker).
- Nieuw in de speler: `dsaudio.py`. Geluidsapparaat (DirectSound-namen, instelling "ds/<naam>"), gelijk volume en nachtmodus (`Loud`, via de Windows
  SampleGrabber tussen LAV Audio en de uitgang, stapjes van 5 ms, module audioop: zit alleen t/m Python 3.12, dat vastligt), en geluid eerder/later
  (tijdstempels). De SampleGrabber zit er alleen tussen als het nodig is; mislukt dat, dan speelt alles door zonder.
  Opdracht `["sound", {...}]`; apparaat of vertraging wijzigen = opnieuw openen op dezelfde plek, de rest gaat zonder onderbreking.
- Tests: tests/test_geluid.py, op de pc tests\geluidtest.bat -> geluidtest.log.
- Op de pc (01:26): gelijk volume 20 -> 2 dB verschil, nachtmodus, apparaat kiezen en terugvallen goed; de -0,32 bij "geluid eerder" was een meetfout.
- Op de pc (01:31, geluidtest_kort.bat, geluid vergeleken met het beeld): 0,00 / +0,40 / -0,40 s. Alles goed.
- Gevonden met die test: zappen na een stilgevallen provider duurde 13 s (tot 20): `_kill` wachtte in resp.close() op de leesthread. Nu in een eigen thread. Op de pc: 0,4 s.
- 1.3.0 uitgegeven 25-12, 01:35. Startcontrole gebouwd programma goed, ook "geluid aanpassen".
- Nog niet door de gebruiker bevestigd: VobSub, balk van het kleine venster, een hele avond zonder haperen, geluidsopties in dagelijks gebruik.

## Professioneler maken voor de Microsoft Store (gestart 25-12-2026, 01:45)
- Plan: 1 teksten en menu's, 2 Nederlands + Engels, 3 uiterlijk (welkomstscherm, Over met licenties, nieuw icoon, nieuwe naam: "ZoomTV" ligt te dicht op Zoom),
  4 Storepakket (MSIX, zonder eigen updater), 5 Storepagina (privacyverklaring, demo-account, nooit het account van de gebruiker).
- Stap 1: voorstel oud -> nieuw staat in docs/teksten_voorstel.txt (`oud => nieuw`, `-` = vervalt) en als Claude-sheet "ZoomTV teksten: oud en nieuw"
  (https://claude.ai/artifact/4nGJRnfD24bQE6sYxWVcny), waar de gebruiker opmerkingen zet. Akkoord 01:47 ("alles goed"), verwerkt in 1.4.0.
  Controle of elke oude tekst nog in de code staat: `python3 tools/teksten_controle.py`.
- Voor de Store is de mpv-versie (zoomtv) het handigst: die heeft geen K-Lite nodig. Teksten eerst hier, daarna daar.
- 1.4.0: alle teksten uit het voorstel verwerkt, plus een tweede ronde (tips, sneltoetsen, instellingen, opnamevenster). Uitzondering: "Groepen sorteren:" is
  gebleven, want dat veld kiest een sortering. Technische foutdetails gaan via `_log_err` naar fouten.log (adressen worden weggelaten). De Ctrl+J-afvanger is weg.
  Nieuwe teksten: volg het tabblad Schrijfwijze (verwijderen, herstellen, geluid, beeld-in-beeld, tv-gids, geen emoji, geen techniek in beeld).
- 1.4.0 uitgegeven 25-12, 02:00. Startcontrole goed. Nog niet door de gebruiker bekeken op zijn pc. Volgende stap: 2 (Engels, met taalkeuze).

## 1.4.1 (25-12-2026, 02:25): vangnet (stabiliteit)
- `vangnet.py`: instellingen met fsync opslaan, vorige stand + 7 dagkopieën in `reservekopie\`; een beschadigde settings.json wordt vanzelf hersteld
  (het kapotte bestand blijft als `settings.json.beschadigd`). Verder schijfruimte (waarschuwen onder 2 GB, stoppen onder 500 MB), `WakeTimer` en `quiet()`.
- Vastgelopen speler: `Pulse` (in het speler-proces, elke seconde) en `HangGuard` (ZoomTV): 8 s niets gehoord, 15 s hoofdlus stil, of 45 s bij openen e.d.
  -> speler afbreken, daarna start hij opnieuw. Een film gaat verder waar hij was (`_on_lost`); voorheen zag ZoomTV een crash als "film afgelopen".
- Opnames: pc wekken 2 min vooraf (instelling `rec_wake`, standaard aan) en wakker houden tot de opname begint. ZoomTV moet draaien.
- `vangnet.quiet()` in 66 voorheen stille excepts: één regel per plek in fouten.log, begint met "stil:", zonder adressen.
- Tests: tests/test_vangnet.py. `dshost --controle` (bij het bouwen) kijkt nu ook naar "pc wekken" en "levensteken".
- Nog niet op de pc bewezen: echt wekken uit slaap, en een echte vastloper van madVR.
- 1.4.1 uitgegeven 25-12, 02:30. Startcontrole goed, ook "pc wekken" en "levensteken".

## 1.4.2 (25-12-2026): speciale tekens in ondertitels
- Melding gebruiker 13:03: speciale tekens niet goed. `dssubs.decode()` raadt nu de codering (UTF-8, UTF-16, Windows-tekst naar taal van het spoor, mengsels),
  `repair()` herstelt dubbel omgezette tekst, `clean()` zet HTML-codes om en voegt losse accenten samen. Voorheen: films met Windows-tekst gaven een blokje,
  en één fout teken in een los bestand verpestte alles. Tekenen met WindingFill (gaatjes in ç, ş, Å). Cursief stopt nu bij </i>.
- Tests: tests/test_tekens.py. Gezien bij de serie Blue Planet, ingebouwde ondertitel; nog te bevestigen dat het daar nu goed is.
- 1.4.2 uitgegeven 25-12, 13:10. Startcontrole goed.

## 1.4.3 (25-12-2026): HDR op twee schermen tegelijk
- Melding 13:21: HDR-film op de 27 inch terwijl op de 34 inch ook een HDR-film speelt: tweede scherm slaat vast. Nagespeeld met tests/hdr2test.bat:
  bij het omschakelen hingen beide vensters 4-5 s. DisplayConfigSetDeviceInfo stond op de hoofdthread, madVR op het andere scherm tekende door, en
  HDR in een mp4 werd pas tijdens het afspelen ontdekt.
- Nu: `_change_hdr` (hulpthread, max. 12 s), de andere ZoomTV laat madVR los (berichten hdr=los/vrij/klaar in scherm2.py), mp4-kop vooraf gelezen
  (`hevcinfo.from_mp4`), speler die niet loslaat wordt herstart, en na stoppen blijft HDR aan zolang het andere scherm nog speelt.
- Stilstaand beeld (IQualProp, `ds-drawn`): 6 s geen nieuw beeld terwijl de tijd loopt -> speler opnieuw; tweede keer -> MPC Video Renderer tot de volgende start.
- De schermen van de gebruiker hebben verschillende HDR-mogelijkheden (zijn opmerking 13:33). ZoomTV schakelt en controleert HDR per scherm; de keuze
  "HDR automatisch" is per scherm (scherm2.OWN). De helderheid (nits) staat in madVR zelf, daar ook per scherm.
- Op de pc (13:36, hdr2test met HDR expres laat ontdekt): beide films spelen na elke omschakeling door. Tijdens het omschakelen reageert het venster
  op de 27 inch nog 4-5 s niet; dat is Windows (de aanroep is dan al klaar). Nog niet op de pc getest: het gewone geval, HDR vooraf bekend uit de mp4-kop.
- 1.4.3 uitgegeven 25-12, 13:43. Startcontrole goed.

## 1.4.4 (25-12-2026): tweede scherm hing weer, geluid op beide schermen
- Diagnose 15:26: 27 inch hing om 15:22:24 toen de 34 inch naar HDR ging ("suspend" kwam nooit klaar), en bij afsluiten 15:25 weer. Het venster
  zelf hing mee, dus `_guard_step` (QTimer in dat venster) kon niets doen. Nu: `DSPlayer._rescue` (eigen thread) + `must_rescue`: "suspend" 3 s
  vast = speler afbreken; film gaat verder via `_on_lost` (wacht op `hdr_hold`). Nagespeeld in de cloud: los na 3,5-4 s.
- Oorzaak in madVR zelf onbekend. Vermoeden "beeld verborgen" gemeten met tests/verborgentest.bat (15:34): niet waar, altijd 0,3 s los. Bij een
  volgende keer staat in directshow.log bij welke stap (`STEP`: stoppen/verbergen/losmaken/opruimen).
- "Beeld staat stil" telt niet meer als het beeld verborgen is (menu). Afsluiten: eerst speler weg, dan pas HDR terug.
- `_tell_hdr`: HDR-stand van Windows vóór het openen naar de speler; hevcinfo: 8 bit = nooit HDR. Zo gaat HDR vooraf uit i.p.v. na 13 s.
- DNS: alle adressen (laatste 30) worden bewaard, niet alleen trage; film startte na herstart pas na 12 s.
- Geluid op beide schermen (wens 15:34): rechtermuismenu, `sound_both`, via `Partner.set_both`. Elk scherm eigen volume en M.
- madVR-instellingen van de gebruiker zijn 25-12 15:14 op hoge kwaliteit gezet (NGU high, SSIM, Error Diffusion 2, HDR via pixel shaders;
  34 inch 500 nits, 27 inch 800 nits). Terug: `restore default settings.bat` in de madVR-map.
- Gebouwd en uitgegeven 25-12-2026 15:45. Nog te bevestigen door de gebruiker: geluid op beide schermen, geen vastloper meer bij HDR op het andere scherm.

## 1.4.5 (25-12-2026)
- updater: versie-info eerst via de GitHub-API (gewone adres liep in Amsterdam ruim 5 min achter), en geen "bijgewerkt" meer als er niets te lezen viel.
- HDR die in Windows al aan stond blijft aan, ook bij gewoon beeld (`_hdr_users`; melding 15:52 "hdr op 2de scherm viel ook weer af"). ZoomTV zet alleen
  uit wat het zelf aanzette. `hdr_zelf` onthoudt het scherm waar ZoomTV HDR aanzette, zodat het na een harde stop toch weer uitgaat.
- Film zonder opgave van beeldtype (10 bit HEVC): hint "sdr?" = Windows vooraf goed; blijkt het toch HDR dan kan dat nog.
- Alle 3 vastlopers bij "suspend" waren met verborgen beeld (15:22, 15:25, 15:30), 6x zichtbaar ging goed; los nagemeten lukt het niet na te spelen
  (verborgentest speelt zonder tweede ZoomTV). Daarom bij verborgen beeld al na 1,5 s ingrijpen (`_let_go`), niet tijdens een opname.
- Diagnose 1.4.4 (15:51): geen vastloper.
- Gebouwd en uitgegeven 25-12-2026 16:03. Afspraak (gebruiker, 15:59): bouwen en uitgeven van ZoomTV DS mag voortaan zonder vooraf te vragen.

## 1.4.6 (25-12-2026): nieuwe film vanuit een menu op het ene scherm terwijl het andere speelt
- Melding 16:09: 27 inch sloeg weer vast bij een HDR-film terwijl er op de 34 inch al een draaide (ook 15:53 en 16:07/16:08). Geen crash: de speler hing
  in "load", bij het sluiten van de vorige, verborgen film. ZoomTV wachtte bij "load" 45 s; de gebruiker sloot eerder zelf af.
- Nu: (1) `DSPlayer.play` neemt meteen een schone speler (`_fresh_host`) als het beeld verborgen is/was en het andere scherm ook speelt (`duo`);
  (2) `must_rescue` breekt af als een sluitstap (`STEP`) 4 s vastzit, bij elke opdracht. Beide niet tijdens een opname.
- Nagespeeld in de cloud met een namaakspeler (nieuwe film binnen 1 s; zonder voorzorg na ca. 7 s). Op de pc nog te bevestigen.
- Het hoofdscherm noteert de afsluitcode van de tweede (`Partner._ended`). tests/foutencheck.bat leest zo nodig het Windows-logboek (alleen lezen).
- Gebouwd en uitgegeven 25-12-2026 16:18.
- Bevestigd op de pc (diagnose 16:21): nieuwe film op de 27 inch terwijl de 34 inch HDR speelt start in 1,2 s ("nieuwe speler"), geen vastloper.

## 1.4.7 (25-12-2026): HDR herkennen als het bestand er niets over zegt
- Melding 16:21: HDR ging op de 27 inch niet vanzelf aan bij een HDR-film (1080p, "niet opgegeven"); met HDR handmatig aan in Windows liep het goed.
- Nu ook HDR bij: brede kleuren BT.2020 met 10 bit, HDR-gegevens of Dolby Vision in de mkv-kop, HDR-gegevens in het eerste beeld (`from_sei`).
  Bewust NIET op titel: de film uit de melding bleek toch geen HDR (gebruiker 16:26), ZoomTV had het dus goed. In het logboek staat "beeldspoor ..." met wat het bestand opgeeft.
- Zet de gebruiker HDR zelf aan in Windows terwijl ZoomTV loopt, dan blijft dat vanaf de volgende film staan (`_tell_hdr`).
- Let op: krijgt madVR van LAV te horen dat het gewoon beeld is, dan rekent madVR het ook zo om. Dat staat dan als "let op" in het logboek.
- Gebouwd en uitgegeven 25-12-2026 16:33.
- Zelf op de pc nagekeken via schermbesturing (25-12-2026 16:32-16:37): 4K HDR op de 34 inch + op de 27 inch gewoon -> HDR (The Dog Stars, Mijn media) -> gewoon,
  steeds vanuit het menu. Alles startte binnen ca. 7-10 s, HDR ging op de 27 inch vanzelf aan en uit, 0 overgeslagen beelden, geen vastloper.
