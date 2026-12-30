; Inno Setup 6 script for FrameK (per-user install, no admin required)
; Build:  ISCC.exe installer\FrameK.iss
; Output: dist\FrameK-Setup-1.0.0.exe

#define MyAppName "FrameK"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "HowieRuan"
#define MyAppURL "https://github.com/HowieRuan/FrameK"
#define MyAppExeName "FrameK.exe"

[Setup]
AppId={{D3B2F7C4-2A61-4E5F-9B8D-6C1A9E4F0A27}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
VersionInfoVersion=1.0.0.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=FrameK - In-Situ Optical Metrology Workstation
VersionInfoProductName={#MyAppName}
DefaultDirName={localappdata}\Programs\FrameK
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=FrameK-Setup-1.0.0
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\FrameK.exe
UninstallDisplayName={#MyAppName} {#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "chs"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
; Program files only: user data (config\, sessions\) already present in the
; target folder is never overwritten or removed by the installer.
Source: "..\dist\FrameK\*"; DestDir: "{app}"; Excludes: "config\*,sessions\*,config,sessions"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\FrameK"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Comment: "FrameK 原位观测工作站"
Name: "{autodesktop}\FrameK"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Comment: "FrameK 原位观测工作站"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 FrameK"; Flags: nowait postinstall skipifsilent
