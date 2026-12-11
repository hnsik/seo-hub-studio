#ifndef StudioVersion
  #define StudioVersion "0.1.1"
#endif

[Setup]
AppId=SEOHubStudio
AppName=SEO Hub Studio
AppVersion={#StudioVersion}
DefaultDirName={localappdata}\Programs\SEOHubStudio
DefaultGroupName=SEO Hub Studio
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
OutputDir=installer
OutputBaseFilename=SEOHubStudio-Setup-x64
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"
[Files]
Source: "dist\SEOHubStudio\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion createallsubdirs
[Icons]
Name: "{group}\SEO Hub Studio"; Filename: "{app}\SEOHubStudio.exe"
Name: "{autodesktop}\SEO Hub Studio"; Filename: "{app}\SEOHubStudio.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\SEOHubStudio.exe"; Description: "Запустить SEO Hub Studio"; Flags: nowait postinstall skipifsilent
