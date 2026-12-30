; 曉妤日記的安裝檔。由 build.py 呼叫，不用自己執行。
#ifndef AppVersion
  #error 請執行 build.py
#endif
#ifndef AppName
  #define AppName "曉妤日記"
#endif
#ifndef AppGuid
  #define AppGuid "5D0B7C52-3E1F-4B7A-9A55-7E0C1B6F2A17"
#endif
; 沿用舊名，要和 petapp 裡存放設定與大腦的資料夾一致
#ifndef DataName
  #define DataName "AI_Desktop_Pet"
#endif
#ifndef Level
  #define Level "lzma2/max"
#endif
#define ExeName "曉妤日記.exe"

[Setup]
AppId={{{#AppGuid}}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=cant117
AppPublisherURL=https://github.com/cant117/Xiaoyu_Diary
VersionInfoVersion={#AppVersion}
; 只裝給目前的使用者，不需要系統管理員
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
DisableReadyPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; 和 petapp/system.py 的 MUTEX_NAME 相同，執行中會先請使用者關掉
AppMutex=XiaoyuDiary_Running
RestartApplications=no
WizardStyle=modern
WizardImageFile=side.png
WizardSmallImageFile=small.png
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#ExeName}
UninstallDisplayName={#AppName}
Compression={#Level}
SolidCompression=yes
OutputBaseFilename=Xiaoyu_Diary_Setup

[Languages]
Name: "zh"; MessagesFile: "compiler:Default.isl,zh_TW.isl"

[Tasks]
Name: "brain"; Description: "裝好後自動下載內建大腦（免費，約 3 GB，下載完就能聊天）"; GroupDescription: "聊天："; Check: IsNewUser
Name: "desktopicon"; Description: "建立桌面捷徑"; GroupDescription: "捷徑："

[InstallDelete]
; 更新時先清掉舊版的程式檔，設定和記憶不在這裡
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#ExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#ExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#ExeName}"; Description: "現在就打開{#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
function DataDir: String;
begin
  Result := ExpandConstant('{localappdata}\{#DataName}');
end;

{ 已經用過的人早就選好聊天方式，更新時不用再問 }
function IsNewUser: Boolean;
begin
  Result := not FileExists(ExpandConstant('{userappdata}\{#DataName}\config.json'));
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  { 只留下記號，由程式自己下載：可以看進度、暫停、中斷後接著下載 }
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('brain') then
  begin
    ForceDirectories(DataDir);
    SaveStringToFile(DataDir + '\download_brain', '', False);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Command: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  { 開機自動啟動如果指向這一份，就一起關掉 }
  if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#DataName}', Command)
    and (Pos(Lowercase(ExpandConstant('{app}\')), Lowercase(Command)) > 0) then
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#DataName}');
  DeleteFile(DataDir + '\download_brain');
  if DirExists(DataDir + '\brain') or DirExists(DataDir + '\voice') or DirExists(DataDir + '\hearing') then
    if SuppressibleMsgBox('要一起刪除下載的內建大腦、本機配音和語音輸入嗎？可以空出硬碟空間，之後要用得重新下載。' + #13#10#13#10
      + '設定、記憶、日記和你的音色會保留。', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
    begin
      DelTree(DataDir + '\brain', True, True, True);
      DelTree(DataDir + '\voice', True, True, True);
      DelTree(DataDir + '\hearing', True, True, True);
    end;
end;
