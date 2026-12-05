; PoE Companion installer (Inno Setup 6). Built by build_installer.sh from the folder build_zip.sh stages.
; Per-user install (no admin): %LOCALAPPDATA%\Programs\PoE Companion. Data stays in %LOCALAPPDATA%\PoE Companion.
; Updates after install come from launcher.py (GitHub Releases), not from re-running this.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SrcDir
  #define SrcDir "build\zip\PoE Companion"
#endif

[Setup]
; never change AppId: it is how Windows knows a new installer upgrades the same app
AppId={{2B33A9B5-7958-4B80-BBE5-B579997E6D25}
AppName=PoE Companion
AppVersion={#AppVersion}
AppVerName=PoE Companion {#AppVersion}
AppPublisher=jasonkutsch87
AppPublisherURL=https://github.com/jasonkutsch87/poe-companion
AppSupportURL=https://github.com/jasonkutsch87/poe-companion/issues
AppUpdatesURL=https://github.com/jasonkutsch87/poe-companion/releases
DefaultDirName={localappdata}\Programs\PoE Companion
DefaultGroupName=PoE Companion
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=PoE-Companion-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\icon.ico
UninstallDisplayName=PoE Companion
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "{#SrcDir}\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SrcDir}\app\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SrcDir}\launcher.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SrcDir}\README.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\PoE Companion"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"""; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"; Comment: "Item prices, loot runs and loot filter for Path of Exile"
Name: "{autodesktop}\PoE Companion"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"""; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"; Comment: "Item prices, loot runs and loot filter for Path of Exile"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"""; WorkingDir: "{app}"; Description: "Start PoE Companion now"; Flags: nowait postinstall skipifsilent

[InstallDelete]
; an update may have left these behind; a fresh install starts clean
Type: filesandordirs; Name: "{app}\app.old"
Type: filesandordirs; Name: "{app}\app.new"

[UninstallDelete]
; files the self-updater and Python created after install (her data in %LOCALAPPDATA%\PoE Companion is kept)
Type: filesandordirs; Name: "{app}"
