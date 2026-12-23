; Video Organize - Inno Setup script
; Build dist\VideoOrganize.exe first (packaging/win/build-win.sh does both), then:
;   ISCC /DMyAppVersion=<version> packaging\win\video_organize.iss
; Requires Inno Setup 6+

#define MyAppName "Video Organize"
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"      ; normally passed in: ISCC /DMyAppVersion=<__version__>
#endif
#define MyAppPublisher "mythicalkingdom"
#define MyAppURL "https://github.com/mythicalkingdom/video-organize"
#define MyAppExeName "VideoOrganize.exe"

[Setup]
AppId={{3E8B5A72-1C4D-4F0E-B6A9-7D2F9C1E4B85}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
SourceDir=..\..
OutputDir=dist\installer
OutputBaseFilename=VideoOrganize_setup
SetupIconFile=icons\video_organize.ico
UninstallDisplayIcon={app}\video_organize.ico
LicenseFile=LICENSE
Compression=lzma
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64os
ArchitecturesAllowed=x64os
PrivilegesRequired=admin
UsePreviousAppDir=no
DisableDirPage=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "icons\video_organize.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; DestName: "LICENSE-GPL-3.0.txt"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\video_organize.ico"
Name: "{commondesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\video_organize.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
