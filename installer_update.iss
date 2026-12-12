; 增量更新包配置，由 build_portable.py --step update 自动生成，请勿手工编辑
[Setup]
AppId={{9E4C7A21-5B8D-4E36-A1F0-7D2C6B9E4F15}
AppName=YOLO 智能检测平台 · 增量更新
AppVersion=1.0.14
AppVerName=YOLO 智能检测平台 增量更新 1.0.14
; 自动跟随已装全量包的目录（读注册表 InstallLocation），读不到才退回默认路径
DefaultDirName={code:GetInstallDir}
DisableDirPage=yes
DisableProgramGroupPage=yes
OutputDir=D:\YOLO智能检测系统\build\dist
OutputBaseFilename=YOLO-Detection-Update
Compression=lzma2/fast
SolidCompression=no
DiskSpanning=no
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
; 增量包不注册卸载器、不进「程序和功能」，卸载入口仍归全量包所有
CreateUninstallRegKey=no
UpdateUninstallLogAppName=no
; 复用全量包品牌图标（母版里有）
SetupIconFile=D:\YOLO智能检测系统\build\dist\YOLO-Detection\setup.ico
WizardImageFile=D:\YOLO智能检测系统\build\dist\YOLO-Detection\wizard.bmp
VersionInfoVersion=1.0.14

[Languages]
Name: "default"; MessagesFile: "compiler:Default.isl"

; 完成页文案：不自动重启，改成明确提示用户手动启动。
; 覆盖语言包默认文案（Default.isl 是英文，这里统一成中文提示）。
[Messages]
FinishedHeadingLabel=增量更新已完成
FinishedLabel=更新已完成，请手动重启程序。请到桌面或开始菜单双击「YOLO 智能检测平台」启动。
ClickFinish=点击「完成」退出安装程序

[Files]
; 下面这段由 update_manifest 按「本次相对上次全量包改了哪些文件」动态生成，
; 可能是 0 行（没改动）、几行、或全部文件（首次无基线时全打）。
; 覆盖的文件取自母版的编译/混淆成品，形态与客户机上跑的一致。
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\index.html"; DestDir: "{app}\app"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\js\app.js"; DestDir: "{app}\app\js"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\js\data.js"; DestDir: "{app}\app\js"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\css\style.css"; DestDir: "{app}\app\css"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\assets\img\detect-preview.jpg"; DestDir: "{app}\app\assets\img"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\assets\lib\echarts.min.js"; DestDir: "{app}\app\assets\lib"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\console_ui.py"; DestDir: "{app}\app"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\app.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\config.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\db.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\detector.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\trainer.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\action_group.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\arm_controller.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\sorter.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\entry.pyc"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\db_export.pyc"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\db_reset.pyc"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\启动.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\停止.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\launcher_portable.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\version.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\bootstrap_defaults.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\uninstall_cleanup.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\navicat_setup.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\YOLO.ico"; DestDir: "{app}"; Flags: ignoreversion
; 更新助手用 dontcopy 只解压到 {tmp}，不残留到安装目录（PrepareToInstall 阶段就能用）。
; 它是固定通道、每次都随包，不参与上面的改动扫描。
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\update_helper.py"; Flags: dontcopy

[InstallDelete]
; 本次「基线里有、现在已删除」的文件，安装时从客户机删掉。目录级删除同样经过白名单校验，
; 绝不可能命中 runtime/、data/、config.env 或客户上传文件（见 update_manifest.py 安全边界）。


[Code]
// 全量包的 AppId（去掉外层花括号后的字面量），用于读它的安装目录
const
  FullAppId = '{B6F2A1D4-9C3E-4F81-A5D7-2E0C8B41F6A3}';

// 读已装全量包的真实安装目录：先从 HKLM 查（管理员安装），再查 HKCU 兜底。
// 查不到就退回默认 C:\YOLO-Detection——这种情形一般是没装过全量包，
// 后面的 PrepareToInstall 会因缺 runtime\python.exe 而拦下来。
function GetInstallDir(Param: String): String;
var
  S: String;
  Key: String;
begin
  Result := ExpandConstant('{sd}\YOLO-Detection');
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\' + FullAppId + '_is1';
  if RegQueryStringValue(HKLM, Key, 'InstallLocation', S) then
  begin
    if S <> '' then Result := S;
  end
  else if RegQueryStringValue(HKCU, Key, 'InstallLocation', S) then
  begin
    if S <> '' then Result := S;
  end;
end;

// 安装前拦截：忙则中止。退出码含义与 update_helper.py 一致：
// 10=忙 11=目录不合法 20=无法确认。返回非空字符串即让 Inno 中止并显示给用户。
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Py, Helper, Params: String;
  ResultCode: Integer;
begin
  Result := '';
  Py := ExpandConstant('{app}\runtime\python.exe');
  if not FileExists(Py) then
  begin
    Result := '未检测到已安装的完整版（缺少 runtime\python.exe）。' + #13#10 +
              '请先安装 YOLO 智能检测平台完整版，再运行本增量更新包。';
    Exit;
  end;
  ExtractTemporaryFile('update_helper.py');
  Helper := ExpandConstant('{tmp}\update_helper.py');
  Params := '"' + Helper + '" --check-busy --root "' + ExpandConstant('{app}') + '"';
  if Exec(Py, Params, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    if ResultCode = 10 then
      Result := '后端当前有任务正在运行，为避免更新中断任务，已取消更新。' + #13#10 +
                '请等任务结束后重新运行本更新包。具体任务见 data\update_check.json。'
    else if ResultCode = 11 then
      Result := '安装目录校验失败，请确认完整版已正确安装。'
    else if ResultCode = 20 then
      Result := '无法确认后端任务状态，出于安全已取消更新。' + #13#10 +
                '详情见 data\update_restart.log。';
  end
  else
    Result := '忙状态检测执行失败，已取消更新。';
end;

// 覆盖前停服务（ssInstall）：--stop-only 先记窗口 PID、写握手标记，再调官方 do_stop，
// 停后端+随包库+删实例记录；等几秒后仍开着的旧窗口直接关掉，彻底根治 pause 黑窗。
// 官方停法既腾出 .pyd 文件锁，又让下次手动启动一次到位（不再停库再启库）。
// 腾出 .pyd 文件锁，且下次手动启动一次到位（不再停库再启库）。
// 覆盖完成后【不再自动重启】——由完成页提示用户手动点快捷方式启动 启动.bat。
// 这样启动器在前台正常运行，日志控制台正常显示，不会出现空黑框。
procedure CurStepChanged(CurStep: TSetupStep);
var
  Py, Helper, Params: String;
  ResultCode: Integer;
begin
  Py := ExpandConstant('{app}\runtime\python.exe');
  Helper := ExpandConstant('{tmp}\update_helper.py');
  if CurStep = ssInstall then
  begin
    if FileExists(Py) and FileExists(Helper) then
    begin
      Params := '"' + Helper + '" --stop-only --root "' + ExpandConstant('{app}') + '"';
      Exec(Py, Params, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode);
    end;
  end;
end;

