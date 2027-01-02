; 설치 파일 스크립트 (Inno Setup 6). 직접 실행하지 말고 python packaging/build_exe.py --installer 사용
; 필요한 값: Version, SourceDir(만들어 둔 실행 파일 폴더)

#define AppName "Lyrics Overlay"
#define ExeName "LyricsOverlay.exe"

[Setup]
; AppId가 같아야 새 버전이 기존 설치를 덮어씀. 바꾸지 말 것
AppId=Sino0276.LyricsOverlay
AppName={#AppName}
AppVersion={#Version}
AppPublisher=Sino0276
AppPublisherURL=https://github.com/Sino0276/MusicLyrics
VersionInfoVersion={#Version}
; 관리자 권한 없이 현재 사용자에게만 설치 (%LOCALAPPDATA%\Programs)
PrivilegesRequired=lowest
DefaultDirName={autopf}\LyricsOverlay
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupIconFile=..\src\ui\icons\app.ico
UninstallDisplayIcon={app}\{#ExeName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
; 실행 중인 앱은 아래 PrepareToInstall에서 설정을 저장하고 끝내게 함
CloseApplications=no

[Languages]
Name: "ko"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"

[CustomMessages]
ko.CannotClose=실행 중인 Lyrics Overlay를 끝내지 못했습니다. 트레이 아이콘의 메뉴에서 종료한 뒤 다시 시도해 주세요.
en.CannotClose=Lyrics Overlay is still running. Please quit it from its tray icon menu and try again.
ja.CannotClose=実行中の Lyrics Overlay を終了できませんでした。トレイアイコンのメニューから終了して、もう一度お試しください。

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; 이전 버전에만 있던 라이브러리가 남지 않게 함
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\licenses"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#ExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#ExeName}"; Tasks: desktopicon

[Run]
; 다른 폴더의 앱이 실행 중이어도 방금 설치한 앱으로 바꿔 실행
Filename: "{app}\{#ExeName}"; Parameters: "--restart"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; 앱에서 업데이트했으면(src/updater.py) 끝난 뒤 새 버전을 바로 실행
Filename: "{app}\{#ExeName}"; Parameters: "--restart --updated"; Flags: nowait skipifnotsilent; Check: IsUpdate

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunValue = 'LyricsOverlay';   { src/config.py의 set_startup_registry와 같은 이름 }
  AppMutex = 'Local\LyricsOverlay';   { src/instance.py의 잠금 이름 }

var
  Installed: Boolean;

{ 앱에서 업데이트를 눌러 실행했는지 }
function IsUpdate(): Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

{ 실행 중인 앱이 설정을 저장하고 끝나게 함. 설치된 앱이 없으면 할 일이 없음.
  실행 중이 아닐 때 --quit을 요구하면, 파일이 빠져 켜지지 않는 앱을 다시 설치하거나 제거할 수 없음 }
function QuitApp(): Boolean;
var
  Exe: String;
  Code: Integer;
begin
  Exe := ExpandConstant('{app}\{#ExeName}');
  Result := not CheckForMutexes(AppMutex) or not FileExists(Exe)
    or (Exec(Exe, '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if not QuitApp() then
    Result := CustomMessage('CannotClose');
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    Installed := True;
end;

{ 업데이트하다가 그만두었으면 끝내 둔 앱을 다시 켬. 앱이 아직 실행 중이면 관리 창만 열림 }
procedure DeinitializeSetup();
var
  Exe: String;
  Code: Integer;
begin
  if Installed or not IsUpdate() then
    exit;
  Exe := ExpandConstant('{param:DIR|}') + '\{#ExeName}';
  if FileExists(Exe) then
    Exec(Exe, '', '', SW_SHOWNORMAL, ewNoWait, Code);
end;

{ 앱을 끝낸 뒤 제거를 시작하고, 자동 실행이 이 폴더의 앱을 가리킬 때만 함께 지움 }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Command: String;
begin
  if CurUninstallStep <> usUninstall then
    exit;
  if not QuitApp() then begin
    SuppressibleMsgBox(CustomMessage('CannotClose'), mbError, MB_OK, IDOK);
    Abort;
  end;
  if RegQueryStringValue(HKCU, RunKey, RunValue, Command)
      and (Pos(Lowercase(ExpandConstant('{app}\{#ExeName}')), Lowercase(Command)) > 0) then
    RegDeleteValue(HKCU, RunKey, RunValue);
end;
