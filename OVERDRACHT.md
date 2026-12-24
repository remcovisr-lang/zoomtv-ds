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

## Stand
- 24-12-2026: eerste versie van de echte app (stap 1). Op Linux getest met een nagebootste speler (zappen, pauze,
  menu, film, zoeken, stoppen: geen fouten). Nog NIET op de pc getest met echte DirectShow.

## Openstaand probleem (24-12-2026, eind van de middag): live zenders openen onbetrouwbaar
- Werkt: beeld + geluid, zappen, geen vastlopers meer (sinds het aparte speler-proces), films starten.
- Probleem: LAV Splitter Source vindt bij live zenders vaak ALLEEN het audiospoor (log: `uitgangen: Audio=ja`),
  ook na opnieuw openen. Dezelfde zender gaat de ene keer goed, de andere keer niet. Openen duurt vaak precies
  ~11,5 s (een time-out ergens?) of 0,2-0,5 s. Met mpv (ZoomTV) hebben deze zenders dit probleem niet.
- Geprobeerd zonder effect: registerwaarde HKCU\Software\LAV\Splitter\NetworkStreamAnalysisDuration = 5000
  (open blijft 0,4 s: de naam klopt waarschijnlijk niet, of LAV gebruikt hem hier niet). Opnieuw openen (1x).
- Ideeën voor de volgende sessie: (1) LAV Splitter via zijn eigen interface (ILAVFSettings) instellen i.p.v. het
  register; (2) de stream zelf openen (een klein lokaal doorgeefluik in Python dat vanaf de eerste PAT/PMT +
  keyframe doorgeeft, of ffmpeg-remux naar een lokale pipe) en LAV vanaf localhost laten lezen; (3) testen of
  MPC-HC (interne LAV) dezelfde zender wel betrouwbaar opent; (4) de 11,5 s uitzoeken (HTTP-redirect? keep-alive?).
- Ctrl+J (madVR-gegevens) gaat nu via focus + keybd_event naar madVR; door de gebruiker nog niet bevestigd.
- Diagnose in directshow.log: 'na openen' / '3 s na start' geeft positie/grootte van het madVR-venster (die klopte).

## Plan
1. Basis (nu): zenders, zappen, gids, films/series, pauze, volume, sporen, volledig beeld met OSD over madVR.
   Let op: madVR's exclusieve modus uitzetten als de OSD verdwijnt in volledig beeld.
2. Superzoom als madVR-shader (IMadVRExternalPixelShaders, zoals MPC-HC) + zoomstanden (venster van madVR schalen).
3. Later: live pauzeren/terugspoelen, opnemen (rec-engine 'speler' gebruikt mpv's stream-record), ondertitels
   (sub-add), HDR, installer/exe.

## Werkafspraken
- Alles in het Nederlands. De gebruiker wil zo min mogelijk zelf doen.
- Bij aanpassingen aan gedeelde code: liever in zoomtv_ds.py/dsengine.py oplossen dan in zoomtv.py.
