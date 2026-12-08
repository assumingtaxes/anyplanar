; Inno Setup script: a per-user installer (no admin rights needed) with a Start-menu entry.
; Built by .github/workflows/build-app.yml after PyInstaller:  ISCC /DAppVersion=<version> anyplanar.iss (the version comes from src/anyplanar/__init__.py)
#ifndef AppVersion
  #define AppVersion "0.1.14"
#endif

[Setup]
AppId={{6C7D1E52-3B0F-4E55-9E43-5F0D8B9E2A11}
AppName=anyplanar
AppVersion={#AppVersion}
AppPublisher=anyplanar
DefaultDirName={autopf}\anyplanar
DefaultGroupName=anyplanar
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\dist
OutputBaseFilename=anyplanar-setup-windows
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\anyplanar.exe
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\..\dist\anyplanar\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\anyplanar"; Filename: "{app}\anyplanar.exe"
Name: "{autodesktop}\anyplanar"; Filename: "{app}\anyplanar.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\anyplanar.exe"; Description: "Open anyplanar now"; Flags: nowait postinstall skipifsilent
