; 增量更新包配置，由 build_portable.py --step update 自动生成，请勿手工编辑
[Setup]
; 必须和全量包同一个 AppId，Inno 才会把新增/覆盖的文件追加进 unins000.dat，
; 全程只用一个卸载器（实测：AppId 不同会另生成 unins001.exe，两个都卸不干净）
AppId={{B6F2A1D4-9C3E-4F81-A5D7-2E0C8B41F6A3}
AppName=YOLO 智能检测平台 · 增量更新
AppVersion=1.0.18
AppVerName=YOLO 智能检测平台 增量更新 1.0.18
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
; 显式声明追加模式（默认值也是 append，写出来防止以后被改默认值坑到）：
; 同 AppId + 同目录时 Inno 把本次文件追加进 unins000.dat，不再另造卸载器。
UninstallLogMode=append
; 复用全量包品牌图标（母版里有）
SetupIconFile=D:\YOLO智能检测系统\build\dist\YOLO-Detection\setup.ico
WizardImageFile=D:\YOLO智能检测系统\build\dist\YOLO-Detection\wizard.bmp
VersionInfoVersion=1.0.18

[Languages]
Name: "default"; MessagesFile: "D:\YOLO智能检测系统\build\assets\ChineseSimplified.isl"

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
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\app.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\config.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\db.cp312-win_amd64.pyd"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\backend\entry.pyc"; DestDir: "{app}\app\backend"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\launcher_portable.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\version.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion
; 更新助手用 dontcopy 只解压到 {tmp}，不残留到安装目录（PrepareToInstall 阶段就能用）。
; 它是固定通道、每次都随包，不参与上面的改动扫描。
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\update_helper.py"; Flags: dontcopy

[InstallDelete]
; 清掉旧版增量包遗留的第二个卸载器（旧 AppId 时代生成 unins001）。
; 现在 AppId 已与全量包统一，只留 unins000 一个卸载器；绝不删 000。
; InstallDelete 在文件复制前执行，本包的新卸载器最后才生成，不会误删。
Type: files; Name: "{app}\unins001.exe"
Type: files; Name: "{app}\unins001.dat"
; 本次「基线里有、现在已删除」的文件，安装时从客户机删掉。目录级删除同样经过白名单校验，
; 绝不可能命中 runtime/、data/、config.env 或客户上传文件（见 update_manifest.py 安全边界）。


[Code]
// ---------------------------------------------------------------------------
// 以下这段由 build_portable.py 在生成时从全量包模板原样注入（占位符注入）。
// 原因：Inno 追加卸载记录后，unins000.exe 里的自定义代码来自最后一次安装的包。
// 增量包必须带同一套卸载逻辑，否则全量包的清理/弹窗/告警会被静默替换掉。
// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
// 卸载前先弹「保留 / 清除数据」单选，再调用 uninstall_cleanup.py 清理运行期
// 文件。Inno 的卸载清单只记录安装时复制进去的文件，__pycache__ / 日志 /
// MySQL datadir / 凭据 / ProgramData junction 都不在其中。
//
// 2026-11-14 二次修正（关键：彻底弃用 TCheckBox + OnClick 模拟互斥）：
//   旧实现用两个 TCheckBox 的 OnClick 互相改写对方 Checked 来做"二选一"。
//   用户点「清除所有数据」-> 勾上 -> OnPurgeClick 把「保留」取消；而 VCL/Inno
//   的 Checked setter 会连带触发对方的 OnClick，两个事件互相回滚，刚勾上的
//   「清除」立刻被改回去，表现就是"复选框点不动"（进度窗抢焦点时还会双勾）。
//   现改用 TRadioButton：同一 Parent 下的单选按钮由 VCL 原生保证互斥，
//   零事件代码、点击必然生效、物理上不可能双选。
//   窗体仍在 InitializeUninstall 弹出（进度窗出现之前）；点「取消」/ 关窗会
//   中止卸载；静默卸载 /VERYSILENT 不弹窗，按「保留数据」处理。
// ---------------------------------------------------------------------------
var
  PurgeData: Boolean;
  UninstallCancelled: Boolean;
  RadioKeep: TRadioButton;
  RadioPurge: TRadioButton;
  NavicatPage: TInputOptionWizardPage;
  RemoveNavicat: Boolean;
  // 清理脚本说「数据库没停干净」时置 True，带到卸载完成页弹告警。
  // 必须放全局变量：usUninstall 和 usDone 是两次独立回调，局部变量传不过去。
  StopFailed: Boolean;

function AskPurgeChoice: Boolean;
var
  Form: TSetupForm;
  Lbl, Warn: TLabel;
  BtnOK, BtnCancel: TButton;
  ChkNavicat: TCheckBox;
  CW, M, BtnW, BtnH: Integer;
  HasNavicat: Boolean;
begin
  Result := False;
  UninstallCancelled := False;
  // Inno Setup 6.6+ 必须用 CreateCustomForm 创建窗体，直接 TSetupForm.Create(nil)
  // 会运行时报 "Resource TSetupForm not found" 让卸载器直接崩掉。
  // 传入的是窗口总尺寸（含标题栏），Client* 才是可放置区域；560x320 留出
  // 足够余量，Win11 / 高 DPI 下底部按钮也不会被裁切。
  // 560x360：比 320 多留出一行给「同时卸载 Navicat」复选框。
  Form := CreateCustomForm(ScaleX(560), ScaleY(360), False, False);
  try
    Form.Caption := '卸载选项 - YOLO 智能检测平台';
    Form.Position := poScreenCenter;
    Form.BorderStyle := bsDialog;
    // 2026-11-14 三次修正（焦点/Z 序）：卸载器进程未必是前台进程（从「程序和功能」、
    // 后台调度或高 DPI 环境下启动时尤其明显）。选项窗若不在 Z 序最上层，
    // 鼠标点击会被别的窗口接走，表现同样是"复选框点不动"。
    // fsStayOnTop + BringToFront 让它永远压在其它窗口之上；用纯 VCL 属性，
    // 不引入 user32 external 声明，32/64 位卸载器都安全。
    Form.FormStyle := fsStayOnTop;
    Form.BringToFront();

    CW := Form.ClientWidth;
    M := ScaleX(18);

    Lbl := TLabel.Create(Form);
    Lbl.Parent := Form;
    Lbl.Left := M;
    Lbl.Top := ScaleY(16);
    Lbl.Width := CW - 2 * M;
    Lbl.Height := ScaleY(42);
    Lbl.AutoSize := False;
    Lbl.WordWrap := True;
    Lbl.Caption := '请选择卸载后如何处理运行数据（数据库、账号、模型配置、上传文件、日志）：';

    // 同一 Parent 下的 TRadioButton 由 VCL 原生互斥，无需任何 OnClick。
    RadioKeep := TRadioButton.Create(Form);
    RadioKeep.Parent := Form;
    RadioKeep.Left := M;
    RadioKeep.Top := ScaleY(70);
    RadioKeep.Width := CW - 2 * M;
    RadioKeep.Caption := '保留数据，下次重新安装时恢复（默认）';
    RadioKeep.Checked := True;

    RadioPurge := TRadioButton.Create(Form);
    RadioPurge.Parent := Form;
    RadioPurge.Left := M;
    RadioPurge.Top := ScaleY(100);
    RadioPurge.Width := CW - 2 * M;
    RadioPurge.Caption := '清除所有数据，不再使用（不可恢复）';
    RadioPurge.Checked := False;

    Warn := TLabel.Create(Form);
    Warn.Parent := Form;
    Warn.Left := M;
    Warn.Top := ScaleY(134);
    Warn.Width := CW - 2 * M;
    Warn.Height := ScaleY(72);
    Warn.AutoSize := False;
    Warn.WordWrap := True;
    Warn.Caption := '两项只选其一（单选）。选择「清除所有数据」会删除整个 data 目录：' +
                    '检测记录、用户账号、模型与上传文件均不可恢复。' +
                    '选「保留」时只清理缓存与日志，data 目录留在原处，' +
                    '重装到同一目录会自动复用。';

    // 独立的第三个选项（复选框，不参与上面两个单选按钮的互斥）：
    // 只有检测到「随本平台安装」的 Navicat 目录才显示，避免误删用户自己装的。
    HasNavicat := DirExists(ExpandConstant('{app}\Navicat-Premium-Lite'));
    ChkNavicat := nil;
    if HasNavicat then
    begin
      ChkNavicat := TCheckBox.Create(Form);
      ChkNavicat.Parent := Form;
      ChkNavicat.Left := M;
      ChkNavicat.Top := ScaleY(214);
      ChkNavicat.Width := CW - 2 * M;
      ChkNavicat.Caption := '同时卸载随本平台安装的 Navicat Premium Lite';
      ChkNavicat.Checked := True;
    end;

    BtnW := ScaleX(92);
    BtnH := ScaleY(28);

    BtnCancel := TButton.Create(Form);
    BtnCancel.Parent := Form;
    BtnCancel.Width := BtnW;
    BtnCancel.Height := BtnH;
    BtnCancel.Left := CW - M - 2 * BtnW - ScaleX(8);
    BtnCancel.Top := Form.ClientHeight - BtnH - ScaleY(14);
    BtnCancel.Caption := '取消';
    BtnCancel.ModalResult := mrCancel;

    BtnOK := TButton.Create(Form);
    BtnOK.Parent := Form;
    BtnOK.Width := BtnW;
    BtnOK.Height := BtnH;
    BtnOK.Left := CW - M - BtnW;
    BtnOK.Top := Form.ClientHeight - BtnH - ScaleY(14);
    BtnOK.Caption := '确定';
    BtnOK.ModalResult := mrOK;
    BtnOK.Default := True;

    // 键盘焦点落在单选项上：即使鼠标环境异常，也能用方向键/空格切换
    Form.ActiveControl := RadioKeep;
    if Form.ShowModal() = mrOK then
    begin
      Result := RadioPurge.Checked;
      RemoveNavicat := False;
      if HasNavicat and (ChkNavicat <> nil) then
        RemoveNavicat := ChkNavicat.Checked;
    end
    else
      UninstallCancelled := True;
  finally
    Form.Free();
  end;
end;

function InitializeUninstall(): Boolean;
begin
  // 在卸载真正开始、进度窗（"Uninstall Status"）出现之前弹出选项窗，
  // 确保它是唯一可交互窗口。
  Result := True;
  PurgeData := False;
  UninstallCancelled := False;
  StopFailed := False;
  // 静默卸载不弹窗：默认仍随主程序一起卸载「随本平台安装」的 Navicat，
  // 否则 {app}\Navicat-Premium-Lite 不在卸载清单里，会让整个 {app} 删不掉。
  RemoveNavicat := DirExists(ExpandConstant('{app}\Navicat-Premium-Lite'));
  if not UninstallSilent then
    PurgeData := AskPurgeChoice();
  // 用户点「取消」或关闭窗口 -> 中止卸载，避免误删数据。
  if UninstallCancelled then
    Result := False;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Py, Helper, Params: String;
  ResultCode: Integer;
begin
  if CurUninstallStep = usUninstall then
  begin
    // PurgeData 已在 InitializeUninstall 中确定；静默卸载时为 False（保留数据）
    Py := ExpandConstant('{app}\runtime\python.exe');
    Helper := ExpandConstant('{app}\uninstall_cleanup.py');
    if FileExists(Py) and FileExists(Helper) then
    begin
      Params := '"' + Helper + '" --root "' + ExpandConstant('{app}') + '"';
      if PurgeData then
        Params := Params + ' --purge';
      if RemoveNavicat then
        Params := Params + ' --uninstall-navicat';
      // 清理脚本退出码 2 = 停库没成功；脚本压根没跑起来也按失败算。
      // 这个标志要带到 usDone 才能弹窗，局部变量的生命周期不够用。
      if not Exec(Py, Params, ExpandConstant('{app}'), SW_HIDE,
                  ewWaitUntilTerminated, ResultCode) then
        StopFailed := True
      else
        StopFailed := (ResultCode = 2);
    end;
  end
  else if CurUninstallStep = usDone then
  begin
    // 停库失败一定要让用户看见：日志写在系统临时目录，用户不会去翻。
    // 静默卸载（/VERYSILENT）不弹窗，但清理脚本日志仍然留痕。
    if StopFailed and (not UninstallSilent) then
      MsgBox('警告：便携数据库未能停止，可能有文件残留。' + #13#10 + #13#10 +
             '安装目录下的 data\mysql 等文件可能删不掉，导致卸载不干净。' + #13#10 +
             '请先手动结束对应的 mysqld 进程，再删除残留目录。' + #13#10 + #13#10 +
             '详情见系统临时目录下的 yolo_uninstall_cleanup.log。',
             mbError, MB_OK);
    if (not PurgeData) and (not UninstallSilent) then
      MsgBox('卸载完成。' + #13#10 + #13#10 +
             '运行数据已保留在：' + #13#10 +
             ExpandConstant('{app}\data') + #13#10 + #13#10 +
             '重新安装到同一目录会自动恢复这些数据；' + #13#10 +
             '如确认不再需要，可手动删除该文件夹。',
             mbInformation, MB_OK);
  end;
end;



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

