; 由 build_portable.py 自动生成，请勿手工编辑（改模板请改脚本）
[Setup]
AppId={{B6F2A1D4-9C3E-4F81-A5D7-2E0C8B41F6A3}
AppName=YOLO 智能检测平台
AppVersion=1.0.18
AppVerName=YOLO 智能检测平台 1.0.18
DefaultDirName={sd}\YOLO-Detection
DefaultGroupName=YOLO 智能检测平台
DisableProgramGroupPage=yes
OutputDir=D:\YOLO智能检测系统\build\dist
OutputBaseFilename=YOLO-Detection-Setup
Compression=lzma2/fast
SolidCompression=no
DiskSpanning=no
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
UninstallDisplayName=YOLO 智能检测平台
VersionInfoVersion=1.0.18
; 安装包 exe 用专属图标（蓝底 + 白色安装箭头），与安装后的启动/桌面图标
; （YOLO.ico：深蓝灰 + 金框 + YOLO 字标）一眼可分，避免用户点错。
; setup.ico 只作编译期资源，[Files] 不打包它，客户机上不会出现这个文件。
SetupIconFile=D:\YOLO智能检测系统\build\dist\YOLO-Detection\setup.ico
WizardImageFile=D:\YOLO智能检测系统\build\dist\YOLO-Detection\wizard.bmp
UninstallDisplayIcon={app}\YOLO.ico

[Languages]
Name: "default"; MessagesFile: "D:\YOLO智能检测系统\build\assets\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"; Flags: unchecked

[InstallDelete]
; [Files] 用 ignoreversion 覆盖安装，不会删除旧版本遗留文件。升级时必须把
; backend 里的旧形态代码文件全部清掉，否则：
;   * 旧版 *.py 残留 -> 明文源码仍然可见；
;   * 旧版 *.pyc 残留 -> 与新版 .pyd 同名时 Python 可能优先加载旧字节码；
;   * 已废弃模块的 *.pyd 残留 -> 目录里混着两套代码。
; 只限定 {app}\app\backend 这一层，绝不碰 data\ 与 runtime\。
; 清完后由 [Files] 的 app\* 通配把新形态文件复制进来。
Type: files; Name: "{app}\app\backend\*.py"
Type: files; Name: "{app}\app\backend\*.pyc"
Type: files; Name: "{app}\app\backend\*.pyd"
; 清掉旧版增量包遗留的第二个卸载器。旧增量包固定用另一个 AppId，只会生成
; unins001（再装同 AppId 的增量是追加，不会冒出 002）；现在 AppId 统一了，
; 只留 unins000。残留的 unins001 留着用户会点错、卸不干净。绝不删 unins000。
Type: files; Name: "{app}\unins001.exe"
Type: files; Name: "{app}\unins001.dat"

[Files]
; data\ 与 config.env 单独处理：升级时绝不覆盖用户数据与自定义配置
; 显式列出顶层条目，绝不用 Excludes 通配符：
; 实测 "data\*" 会连带排掉 runtime\Lib\site-packages\ultralytics\data\，
; 导致安装后报 No module named ultralytics.data.augment
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\app\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\启动.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\停止.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\launcher_portable.py"; DestDir: "{app}"; Flags: ignoreversion
; version.json 每次发版都会被覆盖（和 config.env 的"客户配置不覆盖"口径不同），
; 它是启动器显示版本号的唯一来源，必须跟着安装包一起更新。
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\version.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\bootstrap_defaults.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\uninstall_cleanup.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\YOLO.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\navicat_setup.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\config.env"; DestDir: "{app}"; Flags: onlyifdoesntexist
Source: "D:\YOLO智能检测系统\build\dist\YOLO-Detection\data\请勿删除本目录.txt"; DestDir: "{app}\data"; Flags: onlyifdoesntexist

[Dirs]
; 双击图标时是非提升令牌：所有会被后端写入的目录都要显式授权，
; 否则装到 Program Files 等受限位置时上传/训练/日志会失败。
Name: "{app}\data"; Permissions: users-modify
Name: "{app}\app\backend"; Permissions: users-modify
Name: "{app}\app\backend\logs"; Permissions: users-modify
Name: "{app}\app\backend\uploads"; Permissions: users-modify
Name: "{app}\app\backend\uploads\feedback"; Permissions: users-modify
Name: "{app}\app\backend\uploads\avatars"; Permissions: users-modify
Name: "{app}\app\models_lib"; Permissions: users-modify
Name: "{app}\app\pretrained_models"; Permissions: users-modify
Name: "{app}\app\datasets"; Permissions: users-modify
Name: "{app}\app\runs"; Permissions: users-modify
Name: "{app}\app\reports"; Permissions: users-modify

[Icons]
; 安装目录启动入口 / 开始菜单 / 桌面快捷方式，全部指向同一品牌图标。
; .bat 本身无法带图标，靠 .lnk 的 IconFilename 实现。
Name: "{app}\启动 YOLO 检测平台"; Filename: "{app}\启动.bat"; WorkingDir: "{app}"; IconFilename: "{app}\YOLO.ico"
Name: "{group}\启动 YOLO 检测平台"; Filename: "{app}\启动.bat"; WorkingDir: "{app}"; IconFilename: "{app}\YOLO.ico"
Name: "{group}\停止服务"; Filename: "{app}\停止.bat"; WorkingDir: "{app}"; IconFilename: "{app}\YOLO.ico"
Name: "{group}\使用说明"; Filename: "{app}\使用说明.txt"
Name: "{group}\卸载 YOLO 检测平台"; Filename: "{uninstallexe}"; IconFilename: "{app}\YOLO.ico"
Name: "{commondesktop}\YOLO 智能检测平台"; Filename: "{app}\启动.bat"; WorkingDir: "{app}"; IconFilename: "{app}\YOLO.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\启动.bat"; Description: "立即启动 YOLO 检测平台"; WorkingDir: "{app}"; Flags: postinstall nowait unchecked skipifsilent

[Code]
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

// ---------------------------------------------------------------------------
// 安装向导新增一页「可选组件」：自动下载并静默安装 Navicat Premium Lite。
//   * 默认不勾选；只有勾选才联网，失败不阻断主安装。
//   * 下载目录、安装位置都跟随 {app}（系统根目录），完成后由 Python 脚本
//     自动删除安装包与临时目录。
//   * 桌面快捷方式跟随主向导的「创建桌面快捷方式」勾选（WizardIsTaskSelected）。
//   * 进度与失败原因由 Python 脚本的独立窗口展示，Inno 侧不弹任何对话框；
//     结果同时落盘到 {app}\data\navicat_setup.{log,progress,status,ok} 备查。
// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
// Ready to Install 页汇总：Inno 只会自动把 [Tasks] 段列进 "Additional Tasks"，
// CreateInputOptionPage 自定义页的选择不会自动出现（用户反馈的「清单里没有
// Navicat」就是这个机制限制，不是漏写）。用官方 UpdateReadyMemo 事件把勾选
// 结果补进同一份清单：勾选了才显示，未勾选则与 [Tasks] 行为一致。
// ---------------------------------------------------------------------------
function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo,
  MemoTypeInfo, MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  S, Tasks: String;
begin
  Tasks := MemoTasksInfo;
  if (NavicatPage <> nil) and NavicatPage.Values[0] then
  begin
    if Tasks <> '' then
      Tasks := Tasks + NewLine + Space +
               '下载并安装 Navicat Premium Lite（需联网，约 160 MB）'
    else
      Tasks := '附加任务:' + NewLine + Space +
               '下载并安装 Navicat Premium Lite（需联网，约 160 MB）';
  end;
  S := '';
  if MemoUserInfoInfo <> '' then S := S + MemoUserInfoInfo + NewLine + NewLine;
  if MemoDirInfo <> '' then S := S + MemoDirInfo + NewLine + NewLine;
  if MemoTypeInfo <> '' then S := S + MemoTypeInfo + NewLine + NewLine;
  if MemoComponentsInfo <> '' then S := S + MemoComponentsInfo + NewLine + NewLine;
  if MemoGroupInfo <> '' then S := S + MemoGroupInfo + NewLine + NewLine;
  if Tasks <> '' then S := S + Tasks + NewLine + NewLine;
  Result := S;
end;

procedure InitializeWizard();
begin
  NavicatPage := CreateInputOptionPage(wpSelectTasks,
    '可选组件：数据库管理工具',
    '是否同时安装一个可视化的数据库管理工具？',
    'Navicat Premium Lite 是免费的数据库管理客户端，可用于查看本平台的检测记录、用户与模型数据。' + #13#10 + #13#10 +
    '勾选后，安装程序会从 Navicat 官网自动下载适配本机的 64 位安装包，静默安装到本系统目录下，' +
    '并在完成后自动删除下载的安装包。' + #13#10 +
    '此步骤需要联网、安装包约 160 MB。下载与安装的实时进度、失败原因会显示在独立窗口中；' +
    '即使下载超时或安装失败，也完全不影响本平台的安装与使用。不勾选则直接跳过。',
    False, False);
  NavicatPage.Add('下载并安装 Navicat Premium Lite（可选，需联网，约 160 MB）');
  NavicatPage.Values[0] := False;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Py, Helper, Params: String;
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    if (NavicatPage <> nil) and NavicatPage.Values[0] then
    begin
      Py := ExpandConstant('{app}\runtime\python.exe');
      Helper := ExpandConstant('{app}\navicat_setup.py');
      if FileExists(Py) and FileExists(Helper) then
      begin
        Params := '"' + Helper + '" --root "' + ExpandConstant('{app}') + '"';
        if WizardIsTaskSelected('desktopicon') then
          Params := Params + ' --desktop-icon 1'
        else
          Params := Params + ' --desktop-icon 0';
        // 关键：ewNoWait 非阻塞。主安装向导立刻进入完成页，绝不会因为
        // 这个可选组件的网络超时 / 下载失败 / 安装失败而卡住或回滚。
        // 进度与失败原因由 navicat_setup.py 自己的独立窗口展示。
        Exec(Py, Params, ExpandConstant('{app}'), SW_HIDE, ewNoWait, ResultCode);
      end;
    end;
  end;
end;

