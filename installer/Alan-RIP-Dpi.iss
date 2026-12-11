; ==============================================================================
; Alan-RIP-Dpi Windows Updatable Installer (Inno Setup 6 - LZMA2 Ultra64 Solid)
; Supports seamless in-place upgrades while preserving user configs/
; ==============================================================================

#ifndef MyAppVersion
  #define MyAppVersion "1.8.0"
#endif

#define MyAppName "Alan-RIP-Dpi"
#define MyAppPublisher "DrAlanK"
#define MyAppURL "https://github.com/DrAlanK/Alan-RIP-Dpi-Windows"
#define MyAppExeName "Alan-RIP-Dpi.exe"

[Setup]
; Fixed GUID enables seamless in-place updates (never creates duplicate Programs entries)
AppId={{7A9E4C2B-6F1D-4E8A-9B3C-2D5F8A1E4C70}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
AllowNoIcons=yes
LicenseFile=..\LICENSE
OutputDir=output
OutputBaseFilename=Alan-RIP-Dpi-Setup-v{#MyAppVersion}-win64
SetupIconFile=..\assets\logo.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

; Per-user default avoids UAC write issues on configs/, with optional system-wide override
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

; Clean in-place upgrade behavior (auto-close running app & relaunch)
CloseApplications=force
CloseApplicationsFilter=Alan-RIP-Dpi.exe,xray.exe
RestartApplications=yes
UsePreviousAppDir=yes
UsePreviousTasks=yes

; Maximum size reduction (Solid LZMA2 Ultra64)
Compression=lzma2/ultra64
LZMAUseSeparateProcess=yes
LZMADictionarySize=65536
LZMANumFastBytes=273
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Dirs]
; Keep user configs writable and intact across all future upgrades
Name: "{app}\configs"; Permissions: users-modify

[Files]
Source: "..\dist\Alan-RIP-Dpi\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\logo.ico"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\logo.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
