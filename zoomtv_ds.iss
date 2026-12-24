; ZoomTV DS - installatiebestand (Inno Setup 6), gemaakt door bouw_installer.bat.
; Los van ZoomTV: eigen AppId, eigen map, eigen snelkoppelingen. Geen beheerdersrechten nodig.
; Instellingen (%APPDATA%\ZoomTV DS) en opnames worden nooit meegenomen of verwijderd.

#ifndef AppVer
  #define AppVer "0.0.0"
#endif

[Setup]
AppId={{C1F0A6D4-3E52-4B8E-9B77-2D5A61E94F08}
AppName=ZoomTV DS
AppVersion={#AppVer}
AppVerName=ZoomTV DS {#AppVer}
AppPublisher=ZoomTV
DefaultDirName={localappdata}\Programs\ZoomTV DS
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=installer
OutputBaseFilename=ZoomTV-DS-Setup-{#AppVer}
SetupIconFile=zoomtv.ico
UninstallDisplayIcon={app}\ZoomTV DS.exe
UninstallDisplayName=ZoomTV DS
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "nl"; MessagesFile: "compiler:Languages\Dutch.isl"

[Tasks]
Name: "desktopicon"; Description: "Snelkoppeling op het bureaublad"; GroupDescription: "Snelkoppelingen:"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\ZoomTV DS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\ZoomTV DS"; Filename: "{app}\ZoomTV DS.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\ZoomTV DS"; Filename: "{app}\ZoomTV DS.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\ZoomTV DS.exe"; Description: "ZoomTV DS nu starten"; Flags: nowait postinstall skipifsilent
; automatisch bijwerken (stille installatie vanuit ZoomTV DS): daarna de nieuwe versie weer starten
Filename: "{app}\ZoomTV DS.exe"; Flags: nowait runasoriginaluser; Check: WizardSilent

[Code]
{ madVR en LAV komen uit het K-Lite Codec Pack; zonder die filters is er geen beeld. Alleen waarschuwen. }
function InitializeSetup(): Boolean;
begin
  if not RegKeyExists(HKCR64, 'CLSID\{B98D13E7-55DB-4385-A33D-09FD1BA26338}') then
    SuppressibleMsgBox('LAV Filters zijn op deze pc niet gevonden. ZoomTV DS heeft het K-Lite Codec Pack nodig ' +
      '(met LAV Filters en madVR); zonder dat krijg je geen beeld.' + #13#10#13#10 +
      'Je kunt gewoon doorgaan en het codec pack later installeren.', mbInformation, MB_OK, IDOK);
  Result := True;
end;
