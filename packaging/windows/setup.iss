#ifndef AppVersion
  #error AppVersion must be supplied by the release build
#endif

[Setup]
AppId=TimeLifeFlow.Desktop
AppName=Time Life Flow
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Time Life Flow
DefaultGroupName=Time Life Flow
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist
OutputBaseFilename=TimeLifeFlow-Setup-x64
SetupIconFile=..\..\src\time_life_flow\time-life-flow.ico
UninstallDisplayIcon={app}\TimeLifeFlow.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\..\build\frozen\TimeLifeFlow\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Time Life Flow"; Filename: "{app}\TimeLifeFlow.exe"
Name: "{autodesktop}\Time Life Flow"; Filename: "{app}\TimeLifeFlow.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\TimeLifeFlow.exe"; Description: "Launch Time Life Flow"; Flags: nowait postinstall skipifsilent
