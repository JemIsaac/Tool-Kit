; Toolkit installer (Inno Setup 6) - made by setup\install.ps1 ("Install Toolkit") and by the Release GitHub Action.
; Per-user install: no admin rights needed. Both pass /DAppVersion=x.y.z /DDistDir=... /DOutDir=... /DIconFile=...

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef DistDir
  #define DistDir "dist\Toolkit"
#endif
#ifndef OutDir
  #define OutDir "releases"
#endif
#ifndef IconFile
  #define IconFile "..\assets\icon.ico"
#endif

[Setup]
AppId={{9F06DF32-7E05-443B-AE90-9988E4680DEE}
AppName=Toolkit
AppVersion={#AppVersion}
AppVerName=Toolkit {#AppVersion}
AppPublisher=Toolkit
AppPublisherURL=https://github.com/JemIsaac/Tool-Kit
DefaultDirName={localappdata}\Programs\Toolkit
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
OutputDir={#OutDir}
OutputBaseFilename=Toolkit-Setup-{#AppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\Toolkit.exe
UninstallDisplayName=Toolkit
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Add a Desktop shortcut"; GroupDescription: "Shortcuts:"

[InstallDelete]
; old program files (so nothing stale is left behind after an update)
Type: filesandordirs; Name: "{app}\_internal"
; earlier names of this app
Type: filesandordirs; Name: "{localappdata}\Programs\AV Toolkit"
Type: filesandordirs; Name: "{localappdata}\Programs\Media Downloader"
Type: files; Name: "{userdesktop}\AV Toolkit.lnk"
Type: files; Name: "{userprograms}\AV Toolkit.lnk"
Type: files; Name: "{userdesktop}\Media Downloader.lnk"
Type: files; Name: "{userprograms}\Media Downloader.lnk"

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Toolkit"; Filename: "{app}\Toolkit.exe"
Name: "{autodesktop}\Toolkit"; Filename: "{app}\Toolkit.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Toolkit.exe"; Description: "Open Toolkit now"; Flags: nowait postinstall skipifsilent
; after a quiet update from inside the app, start it again
Filename: "{app}\Toolkit.exe"; Flags: nowait; Check: Relaunch

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
function Relaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var Code: Integer;
begin
  { make sure the app is closed before files are replaced }
  if CurStep = ssInstall then
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/im Toolkit.exe /f', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;
