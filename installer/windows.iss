; Inno Setup script for the Windows installer (SPEC 9).
; Built by scripts/package.py, which passes the defines below:
;   iscc /DAppVersion=1.2.0 /DNumericVersion=1.2.0.0 /DSourceDir=dist\FlightWatch
;        /DOutputDir=. /DOutputBase=FlightWatch-v1.2.0-windows-setup installer\windows.iss
;
; Installs for the current user by default (no admin prompt), into
; %LOCALAPPDATA%\Programs\FlightWatch, with a Start menu entry and an uninstaller.
; User data (watches, prices, settings) lives elsewhere and is kept on uninstall.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef NumericVersion
  #define NumericVersion "0.0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\FlightWatch"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif
#ifndef OutputBase
  #define OutputBase "FlightWatch-setup"
#endif

#define AppName "FlightWatch"
#define AppExe "FlightWatch.exe"

[Setup]
; Never change the AppId: it is how a new version finds and replaces the old one.
AppId={{5FCF716C-F9AD-4780-8340-608E39FF14BD}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=FlightWatch contributors
AppPublisherURL=https://github.com/michi-121/flightwatch
AppSupportURL=https://github.com/michi-121/flightwatch/issues
VersionInfoVersion={#NumericVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBase}
SetupIconFile=..\src\flightwatch\resources\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
LicenseFile=..\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Libraries from an older version that this one no longer ships.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
// "Start with Windows" (Settings) writes this value; remove it with the app.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#AppName}');
end;
