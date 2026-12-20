; Inputs are staged by installer.mjs in a new temporary directory.
[Setup]
AppId=local.mathbank.desktop-p10.{#Version}.{#Revision}
AppName=MathBank
AppVersion={#Version}
AppVerName=MathBank {#Version} ({#Revision})
VersionInfoVersion={#Version}.0
VersionInfoProductName=MathBank
VersionInfoDescription=MathBank 桌面安装程序
DefaultDirName={localappdata}\Programs\MathBank\{#Version}-{#Revision}
DefaultGroupName=MathBank {#Version} ({#Revision})
UninstallDisplayIcon={app}\MathBank.exe
SetupIconFile=MathBank.ico
OutputDir=.
OutputBaseFilename=MathBank-{#Version}-Windows-x64-Setup
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
PrivilegesRequired=lowest
UsePreviousAppDir=no
UsePreviousGroup=no
UsePreviousTasks=no
DisableDirPage=no
DisableProgramGroupPage=yes
DisableWelcomePage=no
DirExistsWarning=no
AllowUNCPath=no
AllowRootDirectory=no
CloseApplications=no
RestartApplications=no
WizardStyle=modern
Compression=lzma2
SolidCompression=yes

[Tasks]
Name: "desktopicon"; Description: "在桌面创建快捷方式"; Flags: unchecked

[Files]
Source: "MathBank.exe"; DestDir: "{app}"; Flags: onlyifdoesntexist

[Icons]
Name: "{group}\MathBank"; Filename: "{app}\MathBank.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\MathBank {#Version} ({#Revision})"; Filename: "{app}\MathBank.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Code]
function InitializeSetup(): Boolean;
begin
  Result := True;
  if (ParamCount > 0) and (CompareText(ParamStr(1), '/VerifyMathBank') = 0) then
  begin
    Result := False;
    ExtractTemporaryFile('MathBank.exe');
    if CompareText(GetSHA256OfFile(ExpandConstant('{tmp}\MathBank.exe')), '{#Digest}') = 0 then
      Log('MathBank payload verified {#Digest}');
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if RegKeyExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\local.mathbank.desktop-p10.{#Version}.{#Revision}_is1') then
    Result := '此构建已安装。请保留已有题库，并先通过系统设置卸载同一构建。'
  else if DirExists(ExpandConstant('{app}')) or FileExists(ExpandConstant('{app}')) then
    Result := '请选择尚不存在的新目录。安装程序不会覆盖旧目录或接管原有题库。'
  else if FileExists(ExpandConstant('{group}\MathBank.lnk')) or
    (WizardIsTaskSelected('desktopicon') and FileExists(ExpandConstant('{userdesktop}\MathBank {#Version} ({#Revision}).lnk'))) then
    Result := '同名快捷方式已存在。请先核对并保留原快捷方式。';
end;

[Messages]
SetupAppTitle=安装
SetupWindowTitle=%1 安装向导
WelcomeLabel1=欢迎安装 [name]
WelcomeLabel2=将为当前用户安装 [name/ver]。%n%n运行需要 Microsoft Edge WebView2。安装程序不会下载运行库或迁移旧题库。%n%n首次启动会在程序旁创建 MathBank-data 目录。卸载程序会保留题库，请另行备份。
ClickNext=点击“下一步”继续，或点击“取消”退出。
ButtonBack=上一步(&B)
ButtonNext=下一步(&N)
ButtonInstall=安装(&I)
ButtonFinish=完成(&F)
ButtonCancel=取消
ButtonOK=确定
ButtonYes=是(&Y)
ButtonNo=否(&N)
ButtonWizardBrowse=浏览(&R)...
ButtonBrowse=浏览(&B)...
ButtonNewFolder=新建文件夹
BrowseDialogTitle=选择文件夹
BrowseDialogLabel=选择上级目录，并为程序指定一个新文件夹。
NewFolderName=新建文件夹
WizardSelectDir=选择安装位置
SelectDirDesc=要将 [name] 安装到哪里？
SelectDirLabel3=请选择一个当前用户可写的新目录。
SelectDirBrowseLabel=使用下方路径或点击“浏览”选择位置。请勿选择已有题库或旧程序目录。
DiskSpaceMBLabel=至少需要 [mb] MB 可用磁盘空间。
DiskSpaceGBLabel=至少需要 [gb] GB 可用磁盘空间。
WizardSelectTasks=快捷方式
SelectTasksDesc=选择安装时创建的快捷方式
SelectTasksLabel2=安装程序会添加开始菜单入口。你也可以选择创建桌面快捷方式。
WizardReady=准备安装
ReadyLabel1=即将安装 [name]。
ReadyLabel2a=点击“安装”开始，或点击“上一步”更改设置。
ReadyLabel2b=点击“安装”开始。
ReadyMemoDir=安装位置
ReadyMemoGroup=开始菜单
ReadyMemoTasks=附加任务
WizardPreparing=准备安装
PreparingDesc=正在检查 [name] 的安装条件。
WizardInstalling=正在安装
InstallingLabel=正在安装 [name]，请稍候。
StatusCreateDirs=正在创建目录…
StatusExtractFiles=正在提取程序文件…
StatusCreateIcons=正在创建快捷方式…
StatusSavingUninstall=正在保存卸载信息…
StatusRunProgram=即将完成安装…
StatusRollback=正在撤销更改…
FinishedHeadingLabel=[name] 安装完成
FinishedLabel=可以从开始菜单启动 [name]。
FinishedLabelNoIcons=[name] 已安装。
ClickFinish=点击“完成”退出安装向导。
ExitSetupTitle=退出安装
ExitSetupMessage=安装尚未完成。确定退出吗？
UninstallAppTitle=卸载
UninstallAppFullTitle=卸载 %1
ConfirmUninstall=确定卸载 %1 吗？已创建的 MathBank-data 题库将保留。
WizardUninstalling=正在卸载
UninstallStatusLabel=正在卸载 %1，请稍候。
StatusUninstalling=正在卸载 %1…
UninstalledAll=已卸载 %1。请妥善保管已有题库。
UninstalledMost=已卸载 %1。部分文件已保留，请核对题库位置。
