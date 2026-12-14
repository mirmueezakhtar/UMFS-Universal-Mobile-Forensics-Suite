; Inno Setup script for UMFS. Build dist\UMFS first (scripts\build.ps1), then compile this with ISCC.exe.
#define AppName "UMFS - Universal Mobile Forensics Suite"
#define AppVersion "0.6.0"
#define AppExe "UMFS.exe"

[Setup]
AppId={{6B1E4C3A-2F7B-4A8E-9C1D-3F5A7B9C0D21}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=UMFS
DefaultDirName={autopf}\UMFS
DefaultGroupName=UMFS
OutputDir=..\dist\installer
OutputBaseFilename=UMFS-Setup-{#AppVersion}
SetupIconFile=..\desktop\assets\umfs.ico
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppExe}

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "..\dist\UMFS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\UMFS"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall UMFS"; Filename: "{uninstallexe}"
Name: "{autodesktop}\UMFS"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch UMFS"; Flags: nowait postinstall skipifsilent

; Case data and evidence live in %LOCALAPPDATA%\UMFS and are intentionally NOT removed on uninstall.
