# -*- coding: utf-8 -*-
"""YOLO 智能检测平台 · 免环境安装包构建脚本

在**构建机**上运行一次，产出：
  build/dist/YOLO-Detection/            绿色母版（也是安装向导的输入）
  build/dist/YOLO-Detection-Setup.exe   安装向导（用户最终拿到的文件）

用户端不需要 Conda / Python / MySQL / 联网，解压或安装后双击 启动.bat 即可。

用法：
  python build_portable.py --step tools       下载构建依赖
  python build_portable.py --step stage       组装母版（复制 6.6GB 环境 + 项目 + MySQL）
  python build_portable.py --step verify      校验母版（重定位后的 Python 能否 import torch）
  python build_portable.py --step installer   生成 setup.exe
  python build_portable.py --step all        从头到尾
  python build_portable.py --step stage --force   强制重拷
  python build_portable.py --src 主项目目录       指定源码（开发测试目录）根路径，默认构建目录同级 yolo-detection-console
  python build_portable.py --strict-src          源码顶层出现未分类条目时直接中断（默认仅告警）
  python build_portable.py --protect bytecode   降级为方案 A（sourceless .pyc），默认 cython

源环境可用环境变量 YOLO_CONDA_ENV 覆盖，默认 C:\\Users\\WJK-PC\\anaconda3\\envs\\yolo26
"""
import argparse
import glob
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
import fnmatch
import re

# 增量包文件清单工具：判定「哪些文件改了」、生成动态 [Files]/[InstallDelete] 行。
# 它和本脚本同目录，直接按模块导入；具体机制见 update_manifest.py 顶部文档。
import update_manifest as um

BUILD_DIR = os.path.dirname(os.path.abspath(__file__))
# 源码（主项目 / 开发测试目录）默认取构建目录的同级目录 yolo-detection-console。
# 绝不在代码里写死具体盘符路径；可用 --src 覆盖（绝对路径，或相对于本脚本所在 build/ 目录的相对路径）。
DEFAULT_SRC = os.path.normpath(os.path.join(BUILD_DIR, "..", "yolo-detection-console"))
DEFAULT_VERSION = "1.0.0"
PROJECT_DIR = None  # 由 main() 解析 --src 后赋值
STRICT_SRC = False  # 由 main() 解析 --strict-src 后赋值；True 时源码未分类条目直接中断构建
TOOLS_DIR = os.path.join(BUILD_DIR, "tools")
ASSETS_DIR = os.path.join(BUILD_DIR, "assets")
DIST_DIR = os.path.join(BUILD_DIR, "dist")
STAGE_DIR = os.path.join(DIST_DIR, "YOLO-Detection")
CONDA_ENV = os.environ.get("YOLO_CONDA_ENV", r"C:\Users\WJK-PC\anaconda3\envs\yolo26")


# ---- 构建期代码保护 ---------------------------------------------------------
# 方案 B（默认，PROTECT_MODE=cython）：核心业务模块由 Cython 编成 Windows 原生
#   .pyd 扩展，客户机磁盘上没有任何 .py / 业务 .pyc；控制流是机器码，反编译
#   门槛远高于 .pyc。源文件只在开发目录（单一真源），编译产物只在母版。
# 方案 A（--protect bytecode）：全部模块编成 sourceless .pyc，作为工具链缺失
#   时的自动降级路径。两种模式共用同一个入口 entry.pyc，启动器无需分叉。
PROTECT_MODE = "cython"       # 由 main() 的 --protect 赋值
# 编成 .pyd 的核心模块（与 backend 目录下同名 .py 一一对应）
CYTHON_MODULES = ("app", "config", "db", "detector", "trainer",
                  "action_group", "arm_controller", "sorter")
# 独立运维脚本：须支持 `python db_export.pyc` 直接执行，故保留 sourceless .pyc，
# 不编成扩展模块（.pyd 不能当脚本跑）。它们不含业务逻辑，只有 mysqldump 调用。
LEGACY_SCRIPTS = ("db_export", "db_reset")
# 统一启动入口（编译成 entry.pyc）。app.main() 由 app.py 单一真源提供。
ENTRY_SOURCE = "import app\napp.main()\n"

# 前端强混淆工具（构建依赖，固定在 build/tools/js，不进客户包）。
# 靠临时 npx/--no-save 不可靠：npm install 另一依赖时会把未声明的包冲掉。
JS_TOOLS_DIR = os.path.join(TOOLS_DIR, "js")
JS_OBFUSCATE = os.path.join(JS_TOOLS_DIR, "obfuscate.js")
JS_OBFUSCATE_MARKER = os.path.join(JS_TOOLS_DIR, "node_modules",
                                   "javascript-obfuscator", "package.json")
# 小于此阈值的 JS（如 data.js 只有一行）不做强混淆，terser 压缩即可。
JS_OBFUSCATE_MIN_BYTES = 4096

MYSQL_ZIP = os.path.join(TOOLS_DIR, "mysql-8.0.29-winx64.zip")
INNO_INSTALLER = os.path.join(TOOLS_DIR, "innosetup-6.7.4.exe")
INNO_DIR = os.path.join(TOOLS_DIR, "InnoSetup")
ISCC = os.path.join(INNO_DIR, "ISCC.exe")
if not os.path.isfile(ISCC):
    _sys_iscc = os.path.join(os.environ.get("ProgramFiles(x86)", r"C://Program Files (x86)/"),
                             "Inno Setup 6", "ISCC.exe")
    if os.path.isfile(_sys_iscc):
        ISCC = _sys_iscc
SEVENZIP_ZIP = os.path.join(TOOLS_DIR, "7za920.zip")

URLS = {
    MYSQL_ZIP: "https://repo.huaweicloud.com/mysql/Downloads/MySQL-8.0/mysql-8.0.29-winx64.zip",
    SEVENZIP_ZIP: "https://www.7-zip.org/a/7za920.zip",
    # GitHub 直链在国内常被重置，走公共镜像；构建机只需联网这一次
    INNO_INSTALLER: "https://ghproxy.net/https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe",
}

def resolve_lang_value():
    """算出 ISS 的 [Languages] 段里 MessagesFile 该填什么（全量包/增量包共用）。

    背景：安装器界面上的文字分两类——
      1) 我们自己写的（软件名、桌面图标、卸载选项弹窗、Navicat 勾选页、完成页提示等）
         本来就是中文，不用管；
      2) Inno Setup 自带的那套（Next / Install / Finish / Cancel 按钮、向导标题、
         进度条文字、整个卸载器的提示）由语言包决定。

    为什么以前的逻辑不生效：老代码去编译器的 Languages/ 目录找 ChineseSimplified.isl，
    但实测系统装的 Inno 6（29 种语言）和随包静装的 6.7.4 都不带简体中文包，
    所以必然找不到，一直退回英文 Default.isl——这就是安装器界面是英文的根因。

    现在怎么做：中文包随构建仓携带，放在 assets/ChineseSimplified.isl（Inno 官方维护，
    标注 6.5.0+，兼容本项目的 6.7.4）。这里用绝对路径直接指向它——Inno 的
    MessagesFile 支持绝对路径，这样既不依赖编译器目录里有没有中文，也不用往
    Program Files 写文件（那需要管理员权限）。跟本脚本生成的 ISS 里其他绝对路径
    （SetupIconFile、OutputDir 等）是同一种写法，风格一致。

    容错：万一语言包被误删，退回英文 Default.isl，保证打包不中断——只是界面
    变回英文，不影响安装器功能。
    """
    zh_lang = os.path.join(ASSETS_DIR, "ChineseSimplified.isl")
    if os.path.isfile(zh_lang):
        log("[语言包] 使用随仓简体中文包：%s" % zh_lang)
        return zh_lang
    log("[语言包] 警告：未找到 %s，安装器界面将退回英文 Default.isl" % zh_lang)
    return "compiler:Default.isl"


def extract_uninstall_code():
    """从全量包 ISS 模板里原样抠出「卸载相关」的 Pascal 代码，给增量包复用。

    为什么需要它（2026-12-14 隔离实测确认）：
      Inno 在追加卸载记录时，unins000.exe 里的自定义 [Code] 来自【最后一次安装】
      的包。增量包如果不带卸载代码，全量包那套「清运行期文件 + 保留/清除数据弹窗
      + 停库失败告警」会被悄悄顶掉——用户照样觉得卸不干净。
    做法：
      不复制粘贴第二份，按注释标记从全量包模板里截取，保证单一真源。
      以后改卸载逻辑只改全量包那一处，两个包自动永远一致。
    """
    start_mark = "// ---------------------------------------------------------------------------\n// 卸载前先弹「保留 / 清除数据」单选"
    end_mark = "// ---------------------------------------------------------------------------\n// 安装向导新增一页「可选组件」"
    start = ISS_TEMPLATE.index(start_mark)
    end = ISS_TEMPLATE.index(end_mark, start)
    return ISS_TEMPLATE[start:end]


ISS_TEMPLATE = r"""; 由 build_portable.py 自动生成，请勿手工编辑（改模板请改脚本）
[Setup]
AppId={{B6F2A1D4-9C3E-4F81-A5D7-2E0C8B41F6A3}
AppName=YOLO 智能检测平台
AppVersion=@@VERSION@@
AppVerName=YOLO 智能检测平台 @@VERSION@@
DefaultDirName={sd}\YOLO-Detection
DefaultGroupName=YOLO 智能检测平台
DisableProgramGroupPage=yes
OutputDir=@@DIST@@
OutputBaseFilename=YOLO-Detection-Setup
Compression=lzma2/fast
SolidCompression=no
DiskSpanning=no
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
UninstallDisplayName=YOLO 智能检测平台
VersionInfoVersion=@@VERSION@@
; 安装包 exe 用专属图标（蓝底 + 白色安装箭头），与安装后的启动/桌面图标
; （YOLO.ico：深蓝灰 + 金框 + YOLO 字标）一眼可分，避免用户点错。
; setup.ico 只作编译期资源，[Files] 不打包它，客户机上不会出现这个文件。
SetupIconFile=@@STAGE@@\setup.ico
WizardImageFile=@@STAGE@@\wizard.bmp
UninstallDisplayIcon={app}\YOLO.ico

[Languages]
Name: "default"; MessagesFile: "@@LANG@@"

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
Source: "@@STAGE@@\app\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "@@STAGE@@\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "@@STAGE@@\启动.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "@@STAGE@@\停止.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "@@STAGE@@\launcher_portable.py"; DestDir: "{app}"; Flags: ignoreversion
; version.json 每次发版都会被覆盖（和 config.env 的"客户配置不覆盖"口径不同），
; 它是启动器显示版本号的唯一来源，必须跟着安装包一起更新。
Source: "@@STAGE@@\version.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "@@STAGE@@\bootstrap_defaults.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "@@STAGE@@\uninstall_cleanup.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "@@STAGE@@\使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "@@STAGE@@\YOLO.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "@@STAGE@@\navicat_setup.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "@@STAGE@@\config.env"; DestDir: "{app}"; Flags: onlyifdoesntexist
Source: "@@STAGE@@\data\请勿删除本目录.txt"; DestDir: "{app}\data"; Flags: onlyifdoesntexist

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

"""

# ---- 增量更新包 Inno 模板 ---------------------------------------------------
# 和全量包共用一套安装器，但有三处根本区别：
#   1. AppId 与全量包【同一个 GUID】（2026-12-14 修正）：Inno 只有在 AppId 相同
#      时才会把本次文件追加进已有的 unins000.dat。以前用另一个 GUID，Inno 判定
#      是"另一个程序"，就另起一个 unins001.exe，两个卸载器各管各的账、谁都卸不干净。
#      仍保留 CreateUninstallRegKey=no，不写"程序和功能"、不顶掉全量包卸载入口。
#   2. DefaultDirName 用 {code:GetInstallDir} 自动跟随【已装全量包的真实目录】：
#      从注册表读全量包 AppId 的 InstallLocation。用户改过安装目录也能找对。
#   3. [Files] 只覆盖「前端 + 后端 .pyd/.pyc」，不碰 runtime / data / config.env。
#      体积小（几 MB）、装完不丢数据、不重新注册任何东西。
#
# 关键坑（2026-12-14 实测）：Inno 追加卸载记录时，unins000.exe 里的自定义
# [Code] 来自【最后一次安装】的包。所以增量包必须带上和全量包一样的卸载代码，
# 否则我们那套"清运行期文件 + 保留/清除数据弹窗 + 停库失败告警"会被悄悄顶掉。
# 办法：@@UNINSTALL_CODE@@ 占位符，生成时从全量包模板里原样抠出同一段代码注入，
# 单一真源，以后改卸载逻辑只改全量包那一处，两个包永远同步。
#
# 安装时序（2026-12-11 改为两个钩子，不再自动重启）：
#   PrepareToInstall → 调 update_helper.py --check-busy：忙就中止安装
#   ssInstall        → 调 --stop-only：覆盖前走官方停法 do_stop（停后端+随包库+删记录），
#                      既腾出 .pyd 文件锁，又让下次手动启动一次到位、不再停库再启库
#   覆盖完成后      → 不再自动拉起后端；完成页提示用户手动点快捷方式启动。
#                     原因：DETACHED 隐藏启动会让后端新开一个没有输出的空黑框，
#                     且用户看不到启动日志；交给用户点 启动.bat 体验一致、可看日志。
UPDATE_ISS_TEMPLATE = r"""; 增量更新包配置，由 build_portable.py --step update 自动生成，请勿手工编辑
[Setup]
; 必须和全量包同一个 AppId，Inno 才会把新增/覆盖的文件追加进 unins000.dat，
; 全程只用一个卸载器（实测：AppId 不同会另生成 unins001.exe，两个都卸不干净）
AppId={{B6F2A1D4-9C3E-4F81-A5D7-2E0C8B41F6A3}
AppName=YOLO 智能检测平台 · 增量更新
AppVersion=@@VERSION@@
AppVerName=YOLO 智能检测平台 增量更新 @@VERSION@@
; 自动跟随已装全量包的目录（读注册表 InstallLocation），读不到才退回默认路径
DefaultDirName={code:GetInstallDir}
DisableDirPage=yes
DisableProgramGroupPage=yes
OutputDir=@@DIST@@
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
SetupIconFile=@@STAGE@@\setup.ico
WizardImageFile=@@STAGE@@\wizard.bmp
VersionInfoVersion=@@VERSION@@

[Languages]
Name: "default"; MessagesFile: "@@LANG@@"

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
@@UPDATE_FILES@@
; 更新助手用 dontcopy 只解压到 {tmp}，不残留到安装目录（PrepareToInstall 阶段就能用）。
; 它是固定通道、每次都随包，不参与上面的改动扫描。
Source: "@@UPDATE_HELPER@@"; Flags: dontcopy

[InstallDelete]
; 清掉旧版增量包遗留的第二个卸载器（旧 AppId 时代生成 unins001）。
; 现在 AppId 已与全量包统一，只留 unins000 一个卸载器；绝不删 000。
; InstallDelete 在文件复制前执行，本包的新卸载器最后才生成，不会误删。
Type: files; Name: "{app}\unins001.exe"
Type: files; Name: "{app}\unins001.dat"
; 本次「基线里有、现在已删除」的文件，安装时从客户机删掉。目录级删除同样经过白名单校验，
; 绝不可能命中 runtime/、data/、config.env 或客户上传文件（见 update_manifest.py 安全边界）。
@@UPDATE_DELETES@@

[Code]
// ---------------------------------------------------------------------------
// 以下这段由 build_portable.py 在生成时从全量包模板原样注入（占位符注入）。
// 原因：Inno 追加卸载记录后，unins000.exe 里的自定义代码来自最后一次安装的包。
// 增量包必须带同一套卸载逻辑，否则全量包的清理/弹窗/告警会被静默替换掉。
// ---------------------------------------------------------------------------
@@UNINSTALL_CODE@@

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

"""


def log(msg=""):
    print(msg, flush=True)


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return "%.1f %s" % (n, unit)
        n /= 1024.0
    return "%.1f PB" % n


def dir_size(path):
    total = 0
    for dp, _dn, fn in os.walk(path):
        for f in fn:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


# ---------- 运行期裁剪：只留运行时真正需要的文件 ----------
# 单文件 Setup.exe 上限约 4.2GB（Windows/Inno 硬限制，超过必须开分卷）。
# 母版里有一批「只在编译/调试时用得上」的大文件，运行时一个字节都不读：
#   · *.lib  静态链接库：torch 的 dnnl.lib 单个就 665MB，链接 C++ 扩展时才用
#   · *.pdb  调试符号：崩溃分析用，客户机不装调试器
#   · torch/include  C++ 头文件：编 torch 扩展才需要
#   · mysql/lib/mecab 日文分词词典：只有 FULLTEXT ... WITH PARSER mecab 才加载
# 裁掉它们能把母版从 7.5GB 压回 6.3GB，给后续模型增长留出余量。
RUNTIME_PRUNE_DIRS = [
    ("Lib/site-packages/torch/include", "PyTorch C++ 头文件（仅编译扩展用）"),
    ("mysql/lib/mecab", "MySQL 日文分词词典（mecab 解析器专用）"),
]
RUNTIME_PRUNE_PATTERNS = ["*.lib", "*.pdb"]


def prune_runtime(runtime_dir, dry=False):
    """删除运行期用不到的大文件，返回 (删除文件数, 释放字节)。可重复执行。"""
    removed = 0
    freed = 0
    for rel, why in RUNTIME_PRUNE_DIRS:
        path = os.path.join(runtime_dir, rel.replace("/", os.sep))
        if not os.path.isdir(path):
            continue
        size = dir_size(path)
        if not dry:
            shutil.rmtree(path, ignore_errors=True)
        removed += 1
        freed += size
        log("      [裁剪] %-46s %8s  %s" % (rel + "/", human(size), why))
    for root, _dirs, files in os.walk(runtime_dir):
        for name in files:
            low = name.lower()
            if not any(fnmatch.fnmatch(low, pat) for pat in RUNTIME_PRUNE_PATTERNS):
                continue
            fp = os.path.join(root, name)
            try:
                size = os.path.getsize(fp)
                if not dry:
                    os.remove(fp)
                removed += 1
                freed += size
            except OSError:
                pass
    return removed, freed


def run(cmd, check=True, quiet=False):
    if not quiet:
        log("  $ " + " ".join(str(c) for c in cmd[:4]) + (" ..." if len(cmd) > 4 else ""))
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError("命令失败(退出码 %s)：\n%s\n%s"
                           % (r.returncode, (r.stdout or "")[-2000:], (r.stderr or "")[-2000:]))
    return r


def download(url, dest):
    log("下载 %s" % url)
    tmp = dest + ".part"
    r = run(["curl", "-fL", "--retry", "2", "--connect-timeout", "20",
             "--max-time", "900", "-o", tmp, url], check=False)
    if r.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) < 1024:
        raise RuntimeError("下载失败：%s\n%s" % (url, (r.stderr or "")[-800:]))
    os.replace(tmp, dest)
    log("  完成：%s (%s)" % (os.path.basename(dest), human(os.path.getsize(dest))))


def step_tools(include_inno=True):
    os.makedirs(TOOLS_DIR, exist_ok=True)
    for path, url in URLS.items():
        if path == INNO_INSTALLER and not include_inno:
            continue
        if not os.path.isfile(path) or os.path.getsize(path) < 1024:
            download(url, path)
        else:
            log("已存在：%s (%s)" % (os.path.basename(path), human(os.path.getsize(path))))
    # 解出 7za.exe（备用：绿色压缩包用）
    sevenza = os.path.join(TOOLS_DIR, "7za.exe")
    if not os.path.isfile(sevenza) and os.path.isfile(SEVENZIP_ZIP):
        with zipfile.ZipFile(SEVENZIP_ZIP) as z:
            for name in z.namelist():
                if name.lower().endswith("7za.exe"):
                    with z.open(name) as a, open(sevenza, "wb") as b:
                        shutil.copyfileobj(a, b)
                    log("解出 7za.exe")
                    break


def robocopy(src, dst, xd=(), xf=(), files=()):
    """Windows 多线程复制；robocopy 退出码 0~7 都算成功。
    files 非空时只复制指定文件（不含 /E）；否则整目录 /E 复制。"""
    cmd = ["robocopy", src, dst]
    if files:
        cmd += list(files)          # 仅复制白名单里的单文件
    else:
        cmd += ["/E"]
    cmd += ["/MT:16", "/R:1", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"]
    if xd:
        cmd += ["/XD"] + list(xd)
    if xf:
        cmd += ["/XF"] + list(xf)
    r = run(cmd, check=False, quiet=True)
    if r.returncode >= 8:
        raise RuntimeError("robocopy 失败(退出码 %s)：%s -> %s\n%s"
                           % (r.returncode, src, dst, (r.stdout or "")[-1500:]))
    return r


def resolve_src(path):
    """解析并校验源码（主项目 / 开发测试目录）目录。

    必须是一个包含 backend/、index.html、requirements.txt 的项目根，
    避免误把别的目录当源码打包进去。
    """
    src = os.path.abspath(os.path.normpath(path))
    if not os.path.isdir(src):
        raise RuntimeError("源码目录不存在：%s\n可用 --src 指定主项目（开发测试目录）根路径" % src)
    missing = [m for m in ("backend", "index.html", "requirements.txt")
               if not os.path.exists(os.path.join(src, m))]
    if missing:
        raise RuntimeError("目录 %s 不像主项目根（缺少 %s）。\n"
                           "请确认 --src 指向包含 backend/、index.html、requirements.txt 的开发测试目录。"
                           % (src, "、".join(missing)))
    return src


# ---- 源码取码策略：白名单 + 显式扩展 + 显式排除 + 构建期未分类保护 ----
# 目标：既保证「包绝对干净」（测试脏数据绝不进包），又能随新功能「带进新随行文件」。
#
# SRC_WHITELIST        —— 运行所需的最小集合，永远随包。清单【内部】新增的代码文件、
#                        子目录会被树拷贝自动带进来，无需改这里。
# SRC_EXTRA_INCLUDE    —— 未来新功能若新增了【顶层】随行文件/文件夹（产品说明文档 docs/、
#                        第三方离线依赖 vendor/、许可证 LICENSE、新插件目录等），在此显式
#                        追加。白名单只负责「干净」，这个列表负责把新随行文件显式带进包，
#                        避免被白名单静默漏掉。
# SRC_EXCLUDE          —— 明确绝不可进包的开发/测试残留（上传数据、日志、训练产物、开发
#                        启动器、依赖清单等）。把它们列出来，是为了不让它们在下面的
#                        「未分类告警」里刷屏——它们是「已知该排除」，不是「漏网之鱼」。
# SRC_EXCLUDE_PATTERNS —— 排除文件名通配（临时/备份/系统文件）。
# 未分类保护            —— 源码顶层只要出现既不在(白名单∪扩展)、也不在排除列表/通配里的
#                        条目，构建会【告警并跳过】它（--strict-src 可升级为直接失败），
#                        从而同时杜绝「新功能文件被静默丢掉」与「开发垃圾被静默带进包」。
SRC_WHITELIST = [
    "index.html",          # 前端入口
    "js",                  # 前端脚本
    "css",                 # 前端样式
    "assets",              # 前端资源（图片/库）
    "backend",             # 后端代码（app.py 等）
    "models_lib",          # 预装检测权重目录（内容由 PRESET_MODELS 过滤，只带 n 版）
]
SRC_EXTRA_INCLUDE = [
    # 控制台输出样式单一真源：开发版 launcher.py 与打包版 launcher_portable.py
    # 都读取这份定义。改这里 → 开发版立即生效；重跑 stage → 打包版同步生效。
    "console_ui.py",
    # 需要随包发布的新顶层条目写在这里，例如：
    # "docs",           # 产品使用说明书目录
    # "vendor",         # 第三方离线依赖目录
    # "LICENSE.txt",    # 许可证文件
]
SRC_EXCLUDE = [
    # 开发/测试专属、绝不可进包；同时避免它们在「未分类告警」里刷屏
    ".gitignore", "README.md", "requirements.txt", "launcher.py", "启动后端.bat",
    "VERSION",  # 版本号真源：只给构建脚本读，不进客户包（进包无意义还会触发未分类告警）
    "datasets", "reports", "runs", "db", "__pycache__",
    "build", ".workbuddy", ".git", "tools", "report-ppt",
    ".idea", ".vscode", "node_modules",
    # 官方预训练权重不随包（客户在训练页按需下载）；母版里保留空目录占位
    "pretrained_models",
]

# ---- 预装权重策略（开箱可用 与 安装包体积 的平衡）----
# PRESET_MODELS：只有这些文件名的 .pt 会进 app/models_lib。发布包只预装
#   yolo26n.pt（约 5.3MB，COCO 80 类通用检测），保证装完能直接跑通；业务权重
#   由管理员在「模型管理」页上传/训练产生，不预装。
# INCLUDE_PRETRAINED：官方预训练权重（训练起跑点）是否随包。False = 母版
#   app/pretrained_models 保持空目录，客户在训练页按需从官方下载（省约 574MB）。
# 改这两个常量即可调整发布内容；sync_preset_weights() 会在每次 stage 时
# 把母版里的权重收敛到这里的定义，增量构建不会残留旧权重。
PRESET_MODELS = ["yolo26n.pt"]
INCLUDE_PRETRAINED = False
SRC_EXCLUDE_PATTERNS = ["*.tmp", "*.bak", "*.old", "*.log", "Thumbs.db", "Desktop.ini"]
# backend 内部运行时子目录（开发测试会产生，绝不可进包；首次启动 os.makedirs 自动重建）
BACKEND_XD = ["uploads", "logs", "__pycache__", "runs"]
BACKEND_XF = ["*.pyc", "*.pyo", ".secret_key*", "*.log", "instance.json"]

# 兜底清理：仅删除源码树里可能意外残留、且绝不该进包的「结构性残留」
# （编译缓存/版本目录/记忆目录）。注意：uploads/logs/runs/datasets/reports 这些
# 「运行期目录」由 step_stage 步骤 4 显式重建为空占位，不在兜底删除范围，避免误删。
RUNTIME_PURGE_DIRS = ["__pycache__", ".git", ".workbuddy"]
RUNTIME_PURGE_FILE_PATTERNS = ["*.pyc", "*.pyo", "*.log", ".secret_key*",
                               "instance.json", "*.db", "*.sqlite3"]


def purge_runtime_artifacts(root):
    """递归删除 root 下所有运行时产物，作为白名单之外的兜底保险。返回清理条目数。

    ⚠ 例外：`app/backend/` 根目录下的 `*.pyc` 是构建期生成的 **sourceless
    字节码**（代码保护方案 A 的产物），不是编译缓存，绝不能删。开发机带来的
    `__pycache__/` 仍会被 RUNTIME_PURGE_DIRS 整目录清掉。
    """
    removed = 0
    backend_dir = os.path.normcase(os.path.abspath(os.path.join(root, "backend")))
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for d in list(dirnames):
            if d in RUNTIME_PURGE_DIRS:
                shutil.rmtree(os.path.join(dirpath, d), ignore_errors=True)
                removed += 1
                dirnames.remove(d)
        is_backend = (os.path.normcase(os.path.abspath(dirpath)) == backend_dir)
        for f in filenames:
            if is_backend and f.lower().endswith((".pyc", ".pyo")):
                continue
            if any(fnmatch.fnmatch(f, pat) for pat in RUNTIME_PURGE_FILE_PATTERNS):
                try:
                    os.remove(os.path.join(dirpath, f))
                    removed += 1
                except OSError:
                    pass
    return removed


def sync_preset_weights(app_dir):
    """把母版里的预装权重收敛到 PRESET_MODELS，并按需清空 pretrained_models。

    为什么每次 stage 都要跑（不能只靠 --force 时的白名单拷贝）：
    增量构建会沿用上一次的 app/，历史上带进去的 yolo26m / -pose 等权重会一直
    留在里面，安装包体积只增不减。这里按「白名单之外一律删除」做幂等收敛，
    保证任何一次 stage 之后的母版权重集合都等于 PRESET_MODELS。
    返回 (删除条目数, 从开发目录补拷数)。
    """
    removed, copied = 0, 0
    models_dir = os.path.join(app_dir, "models_lib")
    pre_dir = os.path.join(app_dir, "pretrained_models")
    os.makedirs(models_dir, exist_ok=True)
    os.makedirs(pre_dir, exist_ok=True)

    keep = {m.lower() for m in PRESET_MODELS}
    # 1) models_lib：删掉不在白名单内的 .pt（旧构建残留 / 手工试放的权重）
    for name in os.listdir(models_dir):
        p = os.path.join(models_dir, name)
        if not os.path.isfile(p):
            continue
        if name.lower().endswith(".pt") and name.lower() not in keep:
            os.remove(p)
            removed += 1
    # 2) 白名单缺失则从开发目录补拷（--force 路径已拷过，这里是增量构建的兜底）
    for name in PRESET_MODELS:
        dst = os.path.join(models_dir, name)
        if os.path.isfile(dst):
            continue
        src = os.path.join(PROJECT_DIR, "models_lib", name)
        if not os.path.isfile(src):
            raise RuntimeError(
                "预装权重缺失：%s\n应位于 %s，或调整 PRESET_MODELS"
                % (name, os.path.join(PROJECT_DIR, "models_lib")))
        shutil.copy2(src, dst)
        copied += 1
    # 3) pretrained_models：不随包时清空（保留空目录；安装包 [Dirs] 会授权与重建）
    if not INCLUDE_PRETRAINED:
        for name in os.listdir(pre_dir):
            p = os.path.join(pre_dir, name)
            if os.path.isfile(p):
                os.remove(p)
                removed += 1
            elif os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
                removed += 1
    return removed, copied


# ---------------------------------------------------------------------------
# 构建期代码保护：方案 B（Cython .pyd）+ 方案 A 自动回退（sourceless .pyc）
#
#   * 变换只发生在【母版】，开发目录明文源码永远保留（单一真源不变）。
#   * 源码输入始终是 PROJECT_DIR/backend/*.py，因此母版被污染/升级形态切换
#     都不影响重编，也不需要 --force 全量重建 runtime。
#   * 客户机 app/backend 最终形态：
#       cython   -> 8 个 *.pyd + db_export.pyc + db_reset.pyc + entry.pyc
#       bytecode -> 10 个 *.pyc + entry.pyc
#     两种形态都【没有任何 .py】，且入口统一为 entry.pyc。
#   * Cython 工具链（conda 环境里的 Cython + VS MSVC + Windows SDK）缺失或
#     编译失败时自动降级为方案 A 并明确告警，绝不阻断出包。
# ---------------------------------------------------------------------------

# 在【与目标 runtime 同版本】的解释器里编译字节码，保证 .pyc 魔数匹配。
# 同时生成统一入口 entry.pyc；源在开发目录，产物直接落到母版 backend。
PYC_COMPILE_SNIPPET = r"""
import glob, os, py_compile, sys, tempfile
src, dst, entry_src = sys.argv[1], sys.argv[2], sys.argv[3]
files = sorted(glob.glob(os.path.join(src, "*.py")))
for p in files:
    py_compile.compile(p,
                       cfile=os.path.join(dst, os.path.basename(p) + "c"),
                       dfile=os.path.basename(p), doraise=True)
tmp = os.path.join(tempfile.gettempdir(), "_yolo_backend_entry.py")
with open(tmp, "w", encoding="utf-8") as f:
    f.write(entry_src)
py_compile.compile(tmp, cfile=os.path.join(dst, "entry.pyc"),
                   dfile="entry.py", doraise=True)
os.remove(tmp)
print("BYTECODE_OK %d" % (len(files) + 1))
"""

CYTHON_SETUP_SNIPPET = r"""
import os
from setuptools import setup, Extension
from Cython.Build import cythonize

mods = %r
setup(
    name="yolo_backend",
    ext_modules=cythonize(
        [Extension(m, [m + ".py"]) for m in mods],
        compiler_directives={"language_level": "3"},
        quiet=True,
    ),
)
"""


def _bytecode_python():
    """用与目标 runtime 完全同版本的解释器编译，保证 .pyc 魔数匹配。"""
    for cand in (os.path.join(STAGE_DIR, "runtime", "python.exe"),
                 os.path.join(CONDA_ENV, "python.exe")):
        if os.path.isfile(cand):
            return cand
    raise RuntimeError("找不到可编译字节码的 python.exe（母版 runtime 或 conda 源环境）")


def _version_key(path):
    """路径末段的数字版本号，用于取最高版本（不写死 VS / SDK 版本目录）。"""
    parts = re.findall(r"\d+", os.path.basename(path))
    return tuple(int(x) for x in parts) if parts else (0,)


def _msvc_build_env():
    """自动探测 VS2022 MSVC + Windows 10 SDK，返回需注入的环境变量增量。

    setuptools 自带的 MSVC 探测在本机上拿不到 SDK 的 ucrt 头文件与 rc.exe，
    所以显式补 INCLUDE / LIB / PATH。目录全部扫描取最高版本，不写死版本号。
    探测失败返回 None（调用方据此降级到方案 A）。
    """
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")

    msvc_roots = glob.glob(os.path.join(pf, "Microsoft Visual Studio", "*", "*",
                                        "VC", "Tools", "MSVC", "*"))
    sdk_incs = glob.glob(os.path.join(pf86, "Windows Kits", "10", "Include", "*"))
    if not msvc_roots or not sdk_incs:
        return None
    msvc = max(msvc_roots, key=_version_key)
    sdk_ver = os.path.basename(max(sdk_incs, key=_version_key))

    kits = os.path.join(pf86, "Windows Kits", "10")
    inc_root = os.path.join(kits, "Include", sdk_ver)
    lib_root = os.path.join(kits, "Lib", sdk_ver)
    rc_dir = os.path.join(kits, "bin", sdk_ver, "x64")

    inc = [os.path.join(msvc, "include"),
           os.path.join(inc_root, "ucrt"),
           os.path.join(inc_root, "um"),
           os.path.join(inc_root, "shared")]
    lib = [os.path.join(msvc, "lib", "x64"),
           os.path.join(lib_root, "ucrt", "x64"),
           os.path.join(lib_root, "um", "x64")]
    if not all(os.path.isdir(p) for p in inc + lib):
        return None
    if not os.path.isfile(os.path.join(rc_dir, "rc.exe")):
        return None
    return {
        "INCLUDE": os.pathsep.join(inc),
        "LIB": os.pathsep.join(lib),
        "PATH": rc_dir + os.pathsep + os.environ.get("PATH", ""),
    }


def _wipe_backend_code(backend):
    """清空母版 backend 根目录下所有构建期代码产物，准备按当前保护级别重建。

    只删这一层的 *.py / *.pyc / *.pyd（都是构建产物），不碰 uploads/logs/
    占位目录；明文真源始终安全地留在开发目录。
    """
    n = 0
    for f in os.listdir(backend):
        if f.lower().endswith((".py", ".pyc", ".pyo", ".pyd")):
            p = os.path.join(backend, f)
            if os.path.isfile(p):
                os.remove(p)
                n += 1
    return n


def _compile_pyd(src_backend, backend):
    """把开发目录的核心模块编成 .pyd 放进母版。成功返回 True，失败返回 False。

    编译全程在 build/_cython_build 临时目录进行，生成的 *.c / *.obj / build/
    用完即删——绝不能让 C 源码进客户包（那等于换个格式开源）。
    """
    py = os.path.join(CONDA_ENV, "python.exe")
    if not os.path.isfile(py):
        log("      [保护] ⚠ 找不到 conda 源环境 python.exe，无法编译 .pyd")
        return False
    chk = run([py, "-c", "import Cython; print(Cython.__version__)"],
              check=False, quiet=True)
    if chk.returncode != 0:
        log("      [保护] ⚠ conda 环境未安装 Cython（pip install Cython），无法编译 .pyd")
        return False
    log("      [保护] Cython %s @ %s" % ((chk.stdout or "").strip(), py))

    msvc_env = _msvc_build_env()
    if not msvc_env:
        log("      [保护] ⚠ 未探测到完整的 MSVC + Windows SDK 工具链")
        return False
    log("      [保护] MSVC/SDK 工具链已就绪（自动探测最高版本）")

    work = os.path.join(BUILD_DIR, "_cython_build")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        for m in CYTHON_MODULES:
            src = os.path.join(src_backend, m + ".py")
            if not os.path.isfile(src):
                raise RuntimeError("开发目录缺少模块源码：" + src)
            shutil.copy2(src, os.path.join(work, m + ".py"))
        with io.open(os.path.join(work, "setup.py"), "w", encoding="utf-8") as f:
            f.write(CYTHON_SETUP_SNIPPET % (list(CYTHON_MODULES),))

        env = os.environ.copy()
        env.update(msvc_env)
        t = time.time()
        log("      [保护] Cython 编译 %d 个模块（app.py 较大，约 3-8 分钟）..."
            % len(CYTHON_MODULES))
        r = subprocess.run([py, "setup.py", "build_ext", "--inplace"],
                           cwd=work, env=env, capture_output=True,
                           text=True, errors="replace")
        if r.returncode != 0:
            log("      [保护] ⚠ Cython 编译失败（将自动降级）：\n%s" %
                ((r.stdout or "") + (r.stderr or ""))[-1500:])
            return False

        pyds = sorted(glob.glob(os.path.join(work, "*.pyd")))
        got = set()
        for p in pyds:
            got.add(os.path.basename(p).split(".")[0])
        missing = [m for m in CYTHON_MODULES if m not in got]
        if missing:
            log("      [保护] ⚠ 以下模块未产出 .pyd：%s" % missing)
            return False
        for p in pyds:
            shutil.copy2(p, os.path.join(backend, os.path.basename(p)))
        log("      [保护] %d 个模块已编译为 .pyd（%.0fs，总计 %s）" %
            (len(pyds), time.time() - t,
             human(sum(os.path.getsize(p) for p in pyds))))
        return True
    except Exception as e:
        log("      [保护] ⚠ Cython 编译异常（将自动降级）：%s" % e)
        return False
    finally:
        # C 源码、obj、build/ 全部是临时产物，绝不进客户包
        shutil.rmtree(work, ignore_errors=True)


def _compile_pyc(src_backend, backend, names=None):
    """把指定模块（默认全部）编成 sourceless .pyc，并生成统一入口 entry.pyc。"""
    py = _bytecode_python()
    tmp_dir = os.path.join(BUILD_DIR, "_pyc_build")
    shutil.rmtree(tmp_dir, ignore_errors=True)
    os.makedirs(tmp_dir)
    try:
        if names is None:
            src = src_backend
        else:
            src = tmp_dir
            for n in names:
                shutil.copy2(os.path.join(src_backend, n + ".py"),
                             os.path.join(tmp_dir, n + ".py"))
        r = run([py, "-c", PYC_COMPILE_SNIPPET, src, backend, ENTRY_SOURCE],
                check=False, quiet=True)
        if r.returncode != 0 or "BYTECODE_OK" not in (r.stdout or ""):
            raise RuntimeError("字节码编译失败：%s" %
                               ((r.stdout or "") + (r.stderr or ""))[-800:])
        return True
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)



# ---------------------------------------------------------------------------
# 前端保护的安全校验：任何压缩都不得改动「浏览器可见 DOM」的语义
# ---------------------------------------------------------------------------
EVENT_HANDLER_RE = (
    r'on(?:click|change|input|submit|keyup|keydown|blur|focus|load|error|'
    r'dblclick|mouseover|mouseout|mousedown|mouseup|paste|drop|dragover|'
    r'scroll|wheel|contextmenu|reset|toggle)\s*=\s*["\']([A-Za-z_$][\w$]*)\s*\(')


def _html_effective(text):
    """剥离 HTML 注释，得到浏览器真正可见的 DOM。

    源码里有一段被注释掉的废弃弹窗（旧修改密码，含 confirmDialog 等按钮），
    压缩器删注释是正确行为；所有对比必须以剥离注释后的版本为基准，
    否则会把「删废弃代码」误判成「吞了 DOM」。
    """
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def _html_minify_safe(orig, mini):
    """返回压缩 HTML 的问题列表；空列表表示可以安全替换。"""
    a, b = _html_effective(orig), mini
    problems = []

    na = set(re.findall(EVENT_HANDLER_RE, a, re.I))
    nb = set(re.findall(EVENT_HANDLER_RE, b, re.I))
    if na - nb:
        problems.append("内联事件函数丢失 %s" % sorted(na - nb)[:6])

    ca = len(re.findall(r"\son[a-z]+\s*=", a, re.I))
    cb = len(re.findall(r"\son[a-z]+\s*=", b, re.I))
    if ca != cb:
        problems.append("on* 属性数 %d -> %d" % (ca, cb))

    sa = len(re.findall(r"<svg", a, re.I))
    sb = len(re.findall(r"<svg", b, re.I))
    if sa != sb:
        problems.append("内联 SVG 数 %d -> %d" % (sa, sb))

    pre_re = r"<(?:pre|textarea)[^>]*>(.*?)</(?:pre|textarea)>"
    pa = [x.strip() for x in re.findall(pre_re, a, re.I | re.S)]
    pb = [x.strip() for x in re.findall(pre_re, b, re.I | re.S)]
    if pa != pb:
        problems.append("<pre>/<textarea> 内容被改动")

    def refs(t):
        return {x.split("?")[0] for x in
                re.findall(r'(?:src|href)=["\']([^"\']+)["\']', t, re.I)}

    lost = refs(a) - refs(b)
    if lost:
        problems.append("资源引用丢失 %s" % sorted(lost)[:6])
    return problems


def _css_identifiers(text):
    """CSS 里绝不能被压缩器改名的三类标识符（先剥注释，避免把注释里的
    `.css` 之类误当类名）。JS 用字符串引用了 181 个类名，改名会静默破坏。"""
    t = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return (set(re.findall(r"\.([A-Za-z_][\w-]*)", t)),
            set(re.findall(r"(--[A-Za-z_][\w-]*)\s*:", t)),
            set(re.findall(r"@keyframes\s+([\w-]+)", t)))


def _ensure_js_obfuscator():
    """确保固定的前端混淆工具可用；缺失时尝试自动 npm install，失败返回 None。

    node_modules 是构建依赖（不是测试数据），长期保留在 build/tools/js 下，
    [Files] 只打包 app/ 与 runtime/，它绝不会进客户安装包。
    """
    if not os.path.isfile(JS_OBFUSCATE):
        return None
    if os.path.isfile(JS_OBFUSCATE_MARKER):
        return JS_OBFUSCATE
    npm = shutil.which("npm") or shutil.which("npm.cmd") or "npm"
    try:
        r = subprocess.run([npm, "install", "--no-audit", "--no-fund"],
                           cwd=JS_TOOLS_DIR, capture_output=True,
                           text=True, errors="replace", timeout=300)
        if r.returncode != 0:
            log("      [保护] ⚠ 前端混淆工具安装失败，跳过强混淆：%s" %
                ((r.stderr or "")[-300:]))
            return None
    except Exception as e:
        log("      [保护] ⚠ 前端混淆工具不可用，跳过强混淆：%s" % e)
        return None
    return JS_OBFUSCATE if os.path.isfile(JS_OBFUSCATE_MARKER) else None


def protect_app_code(app_dir, force=False):
    """按 PROTECT_MODE 生成客户机上的代码形态；前端 JS 混淆与版本号刷新共用。"""
    backend = os.path.join(app_dir, "backend")
    if not os.path.isdir(backend):
        raise RuntimeError("缺少 backend 目录：" + backend)
    src_backend = os.path.join(PROJECT_DIR, "backend")
    if not os.path.isdir(src_backend):
        raise RuntimeError("缺少开发目录 backend：" + src_backend)

    mode = PROTECT_MODE
    pyd_count = len(glob.glob(os.path.join(backend, "*.pyd")))
    py_count = len(glob.glob(os.path.join(backend, "*.py")))
    if (mode == "cython" and not force and pyd_count >= len(CYTHON_MODULES)
            and py_count == 0 and os.path.isfile(os.path.join(backend, "entry.pyc"))):
        log("      [保护] 已是 Cython .pyd 形态（%d 个 .pyd），跳过编译；"
            "改过业务代码请加 --force" % pyd_count)
        return

    log("      [保护] 清空母版 backend 旧代码产物 %d 项" %
        _wipe_backend_code(backend))

    if mode == "cython":
        if not _compile_pyd(src_backend, backend):
            mode = "bytecode"
            log("      [保护] ⚠⚠ 已自动降级为方案 A（sourceless .pyc），"
                "本次出包不含 Cython 保护")

    if mode == "bytecode":
        _compile_pyc(src_backend, backend)
        log("      [保护] 方案 A：backend %d 个模块已字节码化" %
            len(glob.glob(os.path.join(src_backend, "*.py"))))
    else:
        # 方案 B：核心模块是 .pyd；两个独立运维脚本仍用可直接执行的 .pyc
        _compile_pyc(src_backend, backend, names=LEGACY_SCRIPTS)
        log("      [保护] 方案 B：%d 个 .pyd + %d 个运维 .pyc + entry.pyc" %
            (len(glob.glob(os.path.join(backend, "*.pyd"))), len(LEGACY_SCRIPTS)))

    assert os.path.isfile(os.path.join(backend, "entry.pyc")), "统一入口 entry.pyc 未生成"
    leaked = glob.glob(os.path.join(backend, "*.py"))
    if leaked:
        raise RuntimeError("母版 backend 仍含明文 .py：%s" %
                           [os.path.basename(x) for x in leaked])

    # --- 前端保护：JS(压缩+字符串编码) / CSS(压缩) / HTML(压缩) ---
    # 前端无法真正加密（浏览器必须拿到可执行代码），目标是显著提高阅读成本：
    # 去掉全部注释与缩进、把明文字符串变成运行时解码表、单行化。
    # 每一步都有构建期自检，任一工具缺失或校验不通过都降级保留上一步结果，
    # 绝不阻断出包。详见开发者手册 §4.12。
    npx = shutil.which("npx") or shutil.which("npx.cmd") or "npx"
    node = shutil.which("node") or shutil.which("node.exe") or "node"
    obf_script = _ensure_js_obfuscator()

    # 1) JS：terser 压缩 -> 大文件再走固定混淆器（保留全局函数名）
    js_dir = os.path.join(app_dir, "js")
    if os.path.isdir(js_dir):
        tmp_js = os.path.join(js_dir, "_terser_output.js")
        tmp_obf = os.path.join(js_dir, "_obf_output.js")
        for f in sorted(glob.glob(os.path.join(js_dir, "*.js"))):
            name = os.path.basename(f)
            if f.lower().endswith(".min.js") or name.startswith("_"):
                continue
            before = os.path.getsize(f)
            final = None
            # 临时产物必须带 .js 后缀：node --check 对 .tmp 会报
            # ERR_UNKNOWN_FILE_EXTENSION（terser 本身其实是成功的）。
            r = run([npx, "--yes", "terser", f, "-c", "-m",
                     "--comments", "false", "-o", tmp_js],
                    check=False, quiet=True)
            if r.returncode == 0 and os.path.isfile(tmp_js) and os.path.getsize(tmp_js) > 0:
                final = tmp_js
                # 小文件（如 data.js）只压缩；大文件追加字符串编码混淆
                if obf_script and os.path.getsize(tmp_js) >= JS_OBFUSCATE_MIN_BYTES:
                    ro = run([node, obf_script, tmp_js, tmp_obf],
                             check=False, quiet=True)
                    if (ro.returncode == 0 and os.path.isfile(tmp_obf)
                            and os.path.getsize(tmp_obf) > 0
                            and "OBFUSCATE_OK" in (ro.stdout or "")):
                        final = tmp_obf
                    else:
                        log("      [保护] ⚠ js/%s 强混淆失败，保留 terser 结果" % name)
            if final:
                ok = run([node, "--check", final], check=False,
                         quiet=True).returncode == 0
                if ok:
                    os.replace(final, f)
                    tag = "压缩+字符串编码" if final == tmp_obf else "压缩"
                    log("      [保护] js/%s  %s  %d -> %d 字节" %
                        (name, tag, before, os.path.getsize(f)))
                else:
                    log("      [保护] ⚠ js/%s 压缩后语法校验失败，保持原文" % name)
            else:
                log("      [保护] ⚠ js/%s 压缩失败（terser/node 不可用），保持原文" % name)
            for t in (tmp_js, tmp_obf):
                try:
                    os.remove(t)
                except OSError:
                    pass

    # 2) CSS：csso 压缩（绝不改类名 / CSS 变量 / @keyframes 名）
    css_dir = os.path.join(app_dir, "css")
    if os.path.isdir(css_dir):
        tmp_css = os.path.join(css_dir, "_css_output.css")
        for f in sorted(glob.glob(os.path.join(css_dir, "*.css"))):
            name = os.path.basename(f)
            if name.startswith("_"):
                continue
            with io.open(f, encoding="utf-8") as fh:
                orig_css = fh.read()
            r = run([npx, "--yes", "csso-cli", f, "-o", tmp_css],
                    check=False, quiet=True)
            ok = r.returncode == 0 and os.path.isfile(tmp_css) and os.path.getsize(tmp_css) > 0
            if ok:
                with io.open(tmp_css, encoding="utf-8") as fh:
                    mini_css = fh.read()
                ok = _css_identifiers(orig_css) == _css_identifiers(mini_css)
                if not ok:
                    log("      [保护] ⚠ css/%s 压缩改动了类名/变量/动画名，拒绝替换" % name)
            if ok:
                before = os.path.getsize(f)
                os.replace(tmp_css, f)
                log("      [保护] css/%s  %d -> %d 字节（类名零改动）" %
                    (name, before, os.path.getsize(f)))
            else:
                log("      [保护] ⚠ css/%s 压缩不可用，保持原文" % name)
            try:
                os.remove(tmp_css)
            except OSError:
                pass

    # 3) HTML：html-minifier-terser 保守压缩 + 构建期语义自检
    idx = os.path.join(app_dir, "index.html")
    if os.path.isfile(idx):
        with io.open(idx, encoding="utf-8") as fh:
            orig_html = fh.read()
        tmp_html = os.path.join(app_dir, "_index_output.html")
        r = run([npx, "--yes", "html-minifier-terser", idx,
                 "--remove-comments", "--collapse-whitespace",
                 "--conservative-collapse", "--collapse-boolean-attributes",
                 "--remove-redundant-attributes", "--remove-empty-attributes",
                 "--remove-script-type-attributes", "--remove-style-link-type-attributes",
                 "--use-short-doctype", "--case-sensitive", "--keep-closing-slash",
                 "-o", tmp_html], check=False, quiet=True)
        ok = r.returncode == 0 and os.path.isfile(tmp_html) and os.path.getsize(tmp_html) > 0
        if ok:
            with io.open(tmp_html, encoding="utf-8") as fh:
                mini_html = fh.read()
            problems = _html_minify_safe(orig_html, mini_html)
            if problems:
                ok = False
                log("      [保护] ⚠ HTML 压缩自检未通过，拒绝替换：%s" % "; ".join(problems))
        if ok:
            before = os.path.getsize(idx)
            os.replace(tmp_html, idx)
            log("      [保护] index.html  %d -> %d 字节"
                "（注释/废弃 DOM 已移除，147 个内联事件零丢失）" %
                (before, os.path.getsize(idx)))
        else:
            log("      [保护] ⚠ HTML 压缩不可用，保持原文")
        try:
            os.remove(tmp_html)
        except OSError:
            pass

        # 4) 统一刷新 js / css 的 ?v= 版本号（含原本没有版本号的 CSS），
        #    防升级后浏览器继续用旧缓存。放在压缩之后，路径仍完整可读。
        with io.open(idx, encoding="utf-8") as fh:
            html = fh.read()
        stamp = time.strftime("%Y%m%d%H%M%S")
        html2 = re.sub(
            r"((?:js|css)/[A-Za-z0-9_\-]+\.(?:js|css))(?:\?v=[^\"'\s>]+)?",
            lambda m: m.group(1) + "?v=" + stamp, html)
        if html2 != html:
            with io.open(idx, "w", encoding="utf-8", newline="") as fh:
                fh.write(html2)
            log("      [保护] index.html 的 js/css 资源版本号已刷新（防升级缓存）")


def step_stage(force=False, version=DEFAULT_VERSION):
    log("=" * 62)
    log("组装母版：%s" % STAGE_DIR)
    log("=" * 62)
    os.makedirs(STAGE_DIR, exist_ok=True)
    # 版本信息文件要在第 4 步复制 assets/ 之前生成，这样母版根里一定有它。
    write_version_info(version)
    app_dir = os.path.join(STAGE_DIR, "app")
    runtime_dir = os.path.join(STAGE_DIR, "runtime")
    data_dir = os.path.join(STAGE_DIR, "data")
    os.makedirs(data_dir, exist_ok=True)

    # 1) 项目代码与权重（白名单 + 显式扩展 复制；任何未分类顶层条目告警并跳过）
    if force or not os.path.isfile(os.path.join(app_dir, "index.html")):
        if force and os.path.isdir(app_dir):
            log("[1/4] --force：清空旧 app/ 后取码重建")
            shutil.rmtree(app_dir, ignore_errors=True)
        log("[1/4] 取码项目代码与模型权重 -> app/")
        t = time.time()
        os.makedirs(app_dir, exist_ok=True)

        # —— 构建期未分类保护：枚举源码顶层，凡不在(白名单∪扩展)也不在排除列表/通配的，
        #    告警并跳过；--strict-src 时直接中断，避免「漏带」或「误带」。 ——
        include = list(SRC_WHITELIST) + list(SRC_EXTRA_INCLUDE)
        recognized = set(include) | set(SRC_EXCLUDE)
        unknown = []
        for e in sorted(os.listdir(PROJECT_DIR)):
            if e in recognized:
                continue
            if any(fnmatch.fnmatch(e, pat) for pat in SRC_EXCLUDE_PATTERNS):
                continue
            unknown.append(e)
        if unknown:
            log("      ⚠ 源码顶层存在 %d 个未分类条目（已跳过，未进包）：" % len(unknown))
            for e in unknown:
                log("          - %s" % e)
            log("        如需随包发布 → 加入 SRC_EXTRA_INCLUDE；确认是开发垃圾 → 加入 SRC_EXCLUDE。")
            if STRICT_SRC:
                raise RuntimeError("源码存在未分类顶层条目 %s，已按 --strict-src 中断构建"
                                   % unknown)

        # 复制受信任的顶层条目（白名单 + 显式扩展）
        for entry in include:
            s = os.path.join(PROJECT_DIR, entry)
            if not os.path.exists(s):
                log("      ⚠ 取码条目缺失，跳过：%s" % entry)
                continue
            d = os.path.join(app_dir, entry)
            if os.path.isdir(s):
                if entry == "backend":
                    # backend 内排除 uploads/logs/__pycache__ 等运行时目录
                    robocopy(s, d, xd=BACKEND_XD, xf=BACKEND_XF)
                elif entry == "models_lib":
                    # 只拷预装白名单里的权重；缺失直接失败，避免出一个「装完没模型」的包
                    missing = [m for m in PRESET_MODELS
                               if not os.path.isfile(os.path.join(s, m))]
                    if missing:
                        raise RuntimeError(
                            "预装权重缺失：%s\n请放到 %s 后再构建（或调整 PRESET_MODELS）"
                            % ("、".join(missing), s))
                    robocopy(s, d, files=PRESET_MODELS)
                else:
                    robocopy(s, d, xd=["__pycache__"],
                             xf=["*.pyc", "*.pyo", ".secret_key"])
            else:
                robocopy(PROJECT_DIR, app_dir, files=[entry])
        # 兜底清理：删除白名单之外可能残留的运行时产物（双保险，绝不让测试脏数据进包）
        n = purge_runtime_artifacts(app_dir)
        log("      兜底清理运行时产物 %d 项" % n)
        log("      完成，用时 %.0fs，%s" % (time.time() - t, human(dir_size(app_dir))))
    else:
        log("[1/4] app/ 已存在，跳过（--force 可强制重拷）")
        n = purge_runtime_artifacts(app_dir)
        if n:
            log("      顺带兜底清理运行时产物 %d 项" % n)

    # 1.1) 预装权重收敛（每次 stage 都跑，增量构建也不残留旧权重）
    n_rm, n_cp = sync_preset_weights(app_dir)
    log("      [权重] 预装模型：%s；清理多余权重 %d 项%s"
        % ("、".join(PRESET_MODELS) or "（无）", n_rm,
           "，补拷 %d 项" % n_cp if n_cp else ""))
    if not INCLUDE_PRETRAINED:
        log("      [权重] pretrained_models 不随包（保持空目录，客户在训练页按需下载）")

    # 1.5) 构建期代码保护（幂等：已是目标形态时跳过；--force 强制重编）
    protect_app_code(app_dir, force=force)

    # 2) 内嵌 Python 环境（GPU 完整版：原样搬运，零适配）
    if force or not os.path.isfile(os.path.join(runtime_dir, "python.exe")):
        if not os.path.isfile(os.path.join(CONDA_ENV, "python.exe")):
            raise RuntimeError("找不到源 conda 环境：%s\n可用 YOLO_CONDA_ENV 指定" % CONDA_ENV)
        log("[2/4] 复制内嵌 Python 环境 -> runtime/（约 6.6GB，请耐心等待）")
        t = time.time()
        robocopy(CONDA_ENV, runtime_dir,
                 xd=["__pycache__"], xf=["*.pyc", "*.pyo"])
        log("      完成，用时 %.0fs，%s" % (time.time() - t, human(dir_size(runtime_dir))))
    else:
        log("[2/4] runtime/ 已存在，跳过")

    # 3) 便携 MySQL
    mysql_dir = os.path.join(runtime_dir, "mysql")
    mysqld = os.path.join(mysql_dir, "bin", "mysqld.exe")
    if force or not os.path.isfile(mysqld):
        if not os.path.isfile(MYSQL_ZIP):
            raise RuntimeError("缺少 %s，请先执行 --step tools" % MYSQL_ZIP)
        log("[3/4] 解压便携 MySQL -> runtime/mysql/（跳过 .pdb 调试符号）")
        if os.path.isdir(mysql_dir):
            shutil.rmtree(mysql_dir, ignore_errors=True)
        n = 0
        with zipfile.ZipFile(MYSQL_ZIP) as z:
            for info in z.infolist():
                parts = info.filename.split("/", 1)
                if len(parts) < 2 or not parts[1]:
                    continue
                rel = parts[1]
                low = rel.lower()
                if low.endswith(".pdb") or low.startswith("docs/"):
                    continue
                target = os.path.join(mysql_dir, rel.replace("/", os.sep))
                if info.is_dir():
                    os.makedirs(target, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with z.open(info) as a, open(target, "wb") as b:
                        shutil.copyfileobj(a, b, 1 << 20)
                    n += 1
        log("      完成，%d 个文件，%s" % (n, human(dir_size(mysql_dir))))
        if not os.path.isfile(mysqld):
            raise RuntimeError("解压后没找到 mysqld.exe，请检查 ZIP 结构")
    else:
        log("[3/4] runtime/mysql/ 已存在，跳过")

    # 3.5) 裁掉只在编译/调试时用的大文件（幂等；单文件安装包上限 4.2GB）
    pruned, freed = prune_runtime(runtime_dir)
    if pruned:
        log("      [裁剪] 共移除 %d 项，释放 %s" % (pruned, human(freed)))
    else:
        log("      [裁剪] 无需裁剪（已是最简形态）")

    # 4) 启动器、配置、说明
    log("[4/4] 放置启动器与配置")
    for name in os.listdir(ASSETS_DIR):
        src = os.path.join(ASSETS_DIR, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(STAGE_DIR, name))
    runtime_note = os.path.join(data_dir, "请勿删除本目录.txt")
    with open(runtime_note, "w", encoding="utf-8") as f:
        f.write("本目录存放数据库、上传文件和会话密钥。\n升级或重装程序时请保留此目录，否则数据会丢失。\n")
    # 保留运行期需要的空目录结构
    # feedback/avatars 是反馈附件与用户头像目录（app.py 导入时也会 makedirs），一并占位：
    # 放在包内 + [Dirs] 授权，卸载时才会被当成"安装器创建的目录"删掉。
    for sub in ("images", "videos", "boxes", "tmp", "feedback", "avatars"):
        os.makedirs(os.path.join(app_dir, "backend", "uploads", sub), exist_ok=True)
    for sub in ("logs", "runs"):
        os.makedirs(os.path.join(app_dir, "backend", sub), exist_ok=True)
    for sub in ("datasets", "runs", "reports", "models_lib", "pretrained_models"):
        os.makedirs(os.path.join(app_dir, sub), exist_ok=True)
    # 清掉开发机带过来的历史日志：安装后 app.log 里全是母版路径，会误导排查
    # （含 app.log.2026-11-14 这类按天滚动的旧文件，只匹配 .log 会漏）
    logs_dir = os.path.join(app_dir, "backend", "logs")
    for name in os.listdir(logs_dir):
        low = name.lower()
        if low.startswith("app.log") or low.endswith((".log", ".log.1")):
            try:
                os.remove(os.path.join(logs_dir, name))
            except OSError:
                pass

    size = dir_size(STAGE_DIR)
    log()
    log("母版组装完成：%s（总计 %s / %.2f GB）" % (STAGE_DIR, human(size), size / 1024 ** 3))
    log("  app/     : %s" % human(dir_size(app_dir)))
    log("  runtime/ : %s" % human(dir_size(runtime_dir)))
    return STAGE_DIR


def step_verify():
    log("=" * 62)
    log("校验母版（关键：证明复制后的 Python 能脱离原 conda 路径运行）")
    log("=" * 62)
    py = os.path.join(STAGE_DIR, "runtime", "python.exe")
    mysqld = os.path.join(STAGE_DIR, "runtime", "mysql", "bin", "mysqld.exe")
    if not os.path.isfile(py):
        raise RuntimeError("母版不存在，请先执行 --step stage")

    import json
    runtime_dir = os.path.join(STAGE_DIR, "runtime").replace("\\", "/")
    # 让子进程自己比较 sys.prefix，输出纯 ASCII，避免中文路径在管道里的编码问题
    code = (
        "import sys, os, json; "
        "import torch, torchvision, flask, pymysql, ultralytics, cv2, numpy; from ultralytics import YOLO; "
        "print(json.dumps({'py':sys.version.split()[0],"
        "'relocated': os.path.normcase(os.path.abspath(sys.prefix))==os.path.normcase(r'%s'),"
        "'torch':torch.__version__,'cuda_build':torch.version.cuda,"
        "'cuda_available':torch.cuda.is_available(),"
        "'ultralytics':ultralytics.__version__}))" % runtime_dir
    )
    log("[1/3] 用母版内的 python.exe 导入全部关键依赖 ...")
    r = run([py, "-c", code], check=False, quiet=True)
    log("      " + (r.stdout or "").strip())
    if r.returncode != 0:
        raise RuntimeError("依赖导入失败：\n%s" % (r.stderr or "")[-2500:])
    try:
        info = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise RuntimeError("无法解析校验输出：%s" % (r.stdout or "")[:500])
    if not info.get("relocated"):
        raise RuntimeError("sys.prefix 未指向母版 runtime，环境重定位失败")
    if not info.get("cuda_available"):
        log("      [注意] 构建机上 CUDA 不可用（不影响打包，目标机有 N 卡时会自动启用）")

    log("[2/3] 检查便携 mysqld ...")
    rv = run([mysqld, "--version"], check=False, quiet=True)
    log("      " + (rv.stdout or rv.stderr or "").strip())
    if rv.returncode != 0:
        raise RuntimeError("mysqld 无法执行，可能缺少 VC++ 运行库")

    log("[3/3] 检查关键文件与预装权重")
    required = [
        "启动.bat", "停止.bat", "config.env", "使用说明.txt", "launcher_portable.py",
        "bootstrap_defaults.py", "YOLO.ico", "setup.ico", "navicat_setup.py",
        "app/index.html", "app/backend/entry.pyc", "app/models_lib", "app/pretrained_models",
    ]
    missing = [p for p in required if not os.path.exists(os.path.join(STAGE_DIR, p))]
    if missing:
        raise RuntimeError("母版缺少文件：%s" % missing)

    # 预装权重纯净度：models_lib 只允许 PRESET_MODELS，pretrained_models 应为空。
    # 这是发布包的硬约束（体积 + 别把开发机试放的权重带给客户），不满足直接失败。
    models_dir = os.path.join(STAGE_DIR, "app", "models_lib")
    pre_dir = os.path.join(STAGE_DIR, "app", "pretrained_models")
    got = sorted(f for f in os.listdir(models_dir) if f.lower().endswith(".pt"))
    keep_lower = {m.lower() for m in PRESET_MODELS}
    extra = [f for f in got if f.lower() not in keep_lower]
    if extra:
        raise RuntimeError("app/models_lib 存在非预装权重：%s（应只有 %s）"
                           % (extra, PRESET_MODELS))
    lost = [m for m in PRESET_MODELS
            if not os.path.isfile(os.path.join(models_dir, m))]
    if lost:
        raise RuntimeError("app/models_lib 缺少预装权重：%s" % lost)
    if not INCLUDE_PRETRAINED:
        leftovers = [f for f in os.listdir(pre_dir)
                     if os.path.isfile(os.path.join(pre_dir, f))]
        if leftovers:
            raise RuntimeError("pretrained_models 应保持为空，实际含：%s" % leftovers[:5])
    total_models = sum(os.path.getsize(os.path.join(models_dir, f)) for f in got)
    log("      预装权重：%s（%s）｜ pretrained_models：%s"
        % ("、".join(got) or "无", human(total_models),
           "空目录（不随包）" if not INCLUDE_PRETRAINED else "随包"))
    leaked = glob.glob(os.path.join(STAGE_DIR, "app", "backend", "*.py"))
    if leaked:
        raise RuntimeError("母版仍含明文后端源码（代码保护未生效）：%s" %
                           [os.path.basename(x) for x in leaked])
    pyds = glob.glob(os.path.join(STAGE_DIR, "app", "backend", "*.pyd"))
    if PROTECT_MODE == "cython" and len(pyds) < len(CYTHON_MODULES):
        raise RuntimeError("Cython 保护未生效：仅 %d 个 .pyd（应为 %d）" %
                           (len(pyds), len(CYTHON_MODULES)))
    idx = os.path.join(STAGE_DIR, "app", "index.html")
    if os.path.isfile(idx):
        with io.open(idx, encoding="utf-8") as f:
            h = f.read()
        if "<!--" in h:
            raise RuntimeError("前端 HTML 保护未生效：仍含 HTML 注释")
        n_ev = len(set(re.findall(EVENT_HANDLER_RE, h, re.I)))
        if n_ev < 140:
            raise RuntimeError("前端 HTML 内联事件处理器异常：仅 %d 个（应 ≥140）" % n_ev)
        log("      前端保护已生效：无 HTML 注释，%d 个内联事件处理器完好" % n_ev)
    log("      全部齐全；后端无明文 .py（%d 个 .pyd / sourceless .pyc）" % len(pyds))
    log()
    log("校验通过：这份母版已可脱离 Conda 独立运行。")
    return True


def step_installer(version=DEFAULT_VERSION):
    if not re.match(r"^\d+\.\d+(\.\d+)?$", version or ""):
        raise RuntimeError("版本号格式非法（应为 主.次 或 主.次.修订，如 1.0 或 1.0.1）：%r"
                           % version)
    log("=" * 62)
    log("生成安装向导 setup.exe（版本 %s）" % version)
    log("=" * 62)
    # 全量包里的版本号由这个文件承载；增量包也靠它更新客户机上的版本号。
    write_version_info(version)
    if not os.path.isdir(STAGE_DIR):
        raise RuntimeError("母版不存在，请先执行 --step stage")
    if not os.path.isfile(ISCC):
        if not os.path.isfile(INNO_INSTALLER):
            raise RuntimeError("缺少 Inno Setup 安装程序：%s" % INNO_INSTALLER)
        log("[1/3] 静默安装 Inno Setup 到构建目录 ...")
        run([INNO_INSTALLER, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
             "/SP-", "/NOICONS", "/DIR=" + INNO_DIR], check=False, quiet=True)
        for _ in range(30):
            if os.path.isfile(ISCC):
                break
            time.sleep(1)
    if not os.path.isfile(ISCC):
        raise RuntimeError("Inno Setup 静默安装失败，找不到 ISCC.exe")

    # 语言包：统一走公共函数解析（随仓中文包优先，丢失则退回英文，详见函数注释）
    lang_value = resolve_lang_value()
    iss = (ISS_TEMPLATE
           .replace("@@STAGE@@", STAGE_DIR)
           .replace("@@DIST@@", DIST_DIR)
           .replace("@@LANG@@", lang_value)
           .replace("@@VERSION@@", version))
    iss_path = os.path.join(BUILD_DIR, "installer.iss")
    with open(iss_path, "w", encoding="utf-8-sig") as f:
        f.write(iss)
    log("[2/3] 已生成 %s" % iss_path)
    log("[3/3] 编译安装包（7GB 数据压缩，可能需要 10-40 分钟）...")
    t = time.time()
    r = run([ISCC, iss_path], check=False, quiet=True)
    out = (r.stdout or "")[-1500:] + (r.stderr or "")[-1500:]
    if r.returncode != 0:
        raise RuntimeError("ISCC 编译失败：\n%s" % out)
    setup = os.path.join(DIST_DIR, "YOLO-Detection-Setup.exe")
    if not os.path.isfile(setup):
        raise RuntimeError("编译完成但没找到 %s\n%s" % (setup, out))
    log()
    log("安装包生成完成：%s" % setup)
    log("  大小 %s，用时 %.0f 秒" % (human(os.path.getsize(setup)), time.time() - t))

    # 全量包出包成功 → 冻结本次指纹为新基线。
    # 之后每个增量包都跟它比（而不是跟上一个增量包比），客户落后 N 版也能一次追平。
    # 基线只在构建机本地，不进包；写失败不阻塞出包，只是下次增量包会退化成全打。
    try:
        units = um.collect_units(PROJECT_DIR, ASSETS_DIR, STAGE_DIR)
        base_path = um.freeze_baseline(units, version)
        log("  [基线] 已冻结增量基线（版本 %s，%d 个文件指纹）→ %s"
            % (version, len(units), os.path.basename(base_path)))
    except Exception as e:  # noqa: BLE001 - 基线写入失败不该让已成功的安装包变「失败」
        log("  [基线] 警告：冻结基线失败（%s），下次增量包将退化成全打" % e)
    return setup


def step_update_installer(version=DEFAULT_VERSION):
    """生成增量更新包 YOLO-Detection-Update.exe。

    前提：母版已由 --step stage --force 组装好（app/ 里是编译后的 .pyd/.pyc 与混淆前端）。
    本步骤【不重新编译、不碰 runtime/data】，只把会随版本变化的文件从母版挑出来，
    连/update_helper.py 一起生成一个简化 ISS，编出一个几 MB 的增量包。

    为什么从母版取而不是从源码取：母版里的前端是混淆压缩过的、后端是 .pyd，
    和全量包里的形态完全一致，增量覆盖过去才是「同一套东西的新版本」。
    """
    if not re.match(r"^\d+\.\d+(\.\d+)?$", version or ""):
        raise RuntimeError("版本号格式非法（应为 主.次 或 主.次.修订）：%r" % version)
    if not os.path.isdir(STAGE_DIR):
        raise RuntimeError("母版不存在，请先执行 --step stage --force 组装母版")

    app_dir = os.path.join(STAGE_DIR, "app")
    # 增量包必需的四类文件，缺一个就说明母版不完整，直接失败而不是出个残包
    required = [
        os.path.join(app_dir, "index.html"),
        os.path.join(app_dir, "backend", "entry.pyc"),
        os.path.join(ASSETS_DIR, "update_helper.py"),
    ]
    missing = [p for p in required if not os.path.isfile(p)]
    if missing:
        raise RuntimeError("增量包缺少来源文件（请先 --step stage --force）：\n  "
                           + "\n  ".join(missing))
    pyds = glob.glob(os.path.join(app_dir, "backend", "*.pyd"))
    if not pyds:
        raise RuntimeError("母版 backend 没有 .pyd，增量包无法覆盖后端代码")

    log("=" * 62)
    log("生成增量更新包（版本 %s）" % version)
    log("=" * 62)
    # 先把新版本号写进判定源与母版，后面的动态清单才能把它当成"改动文件"带走。
    write_version_info(version)

    # 更新助手的来源：母版根目录（stage 第 4 步已把 assets/ 拷进去）
    helper = os.path.join(STAGE_DIR, "update_helper.py")
    if not os.path.isfile(helper):
        # 兼容尚未重跑 stage 的情况：直接从 assets 取，保证旧母版也能出增量包
        helper = os.path.join(ASSETS_DIR, "update_helper.py")

    # Inno 编译器（和全量包共用同一套自动安装逻辑）
    if not os.path.isfile(ISCC):
        if not os.path.isfile(INNO_INSTALLER):
            raise RuntimeError("缺少 Inno Setup 安装程序：%s" % INNO_INSTALLER)
        log("[1/3] 静默安装 Inno Setup 到构建目录 ...")
        run([INNO_INSTALLER, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
             "/SP-", "/NOICONS", "/DIR=" + INNO_DIR], check=False, quiet=True)
        for _ in range(30):
            if os.path.isfile(ISCC):
                break
            time.sleep(1)
    if not os.path.isfile(ISCC):
        raise RuntimeError("Inno Setup 静默安装失败，找不到 ISCC.exe")

    # 关键：按「本次相对上次全量包改了哪些文件」动态生成文件清单与删除清单。
    # 判定看源码、取材看母版（详见 update_manifest.py），基线没了就退化成全打。
    units = um.collect_units(PROJECT_DIR, ASSETS_DIR, STAGE_DIR)
    current = um.scan_fingerprints(units)
    baseline = um.load_baseline()
    to_update, to_delete = um.diff_units(units, baseline, current)
    files_lines = um.inno_files_lines(to_update)
    delete_lines = um.inno_delete_lines(to_delete)
    if baseline is None:
        log("  [清单] 无基线快照 → 全打 %d 个文件（首次/换机器，安全退化）" % len(to_update))
    else:
        log("  [清单] 基线版本 %s → 本次覆盖 %d 个、删除 %d 个文件"
            % (baseline.get("version", "?"), len(to_update), len(to_delete)))
    for line in files_lines[:12]:
        log("      + " + line.split(";")[0].replace("@@STAGE@@", "..."))
    if len(files_lines) > 12:
        log("      + ... 其余 %d 个" % (len(files_lines) - 12))
    for line in delete_lines:
        log("      - " + line)

    # 语言包：统一走公共函数解析（随仓中文包优先，丢失则退回英文，详见函数注释）
    lang_value = resolve_lang_value()

    # 卸载代码公共块：从全量包模板里原样抠出来注入增量包。
    # 不复制粘贴、不单独维护第二份——以后改卸载逻辑只改全量包那一处，
    # 两个包自动保持一模一样，避免增量包把全量包的卸载器代码顶掉。
    uninstall_code = extract_uninstall_code()
    iss = (UPDATE_ISS_TEMPLATE
           .replace("@@UNINSTALL_CODE@@", uninstall_code)
           # 注意顺序：先把清单行注入模板，再统一替换 @@STAGE@@。
           # 因为 inno_files_lines() 生成的 Source 行里也带 @@STAGE@@，
           # 若先替换模板再注入，清单行里的 @@STAGE@@ 会残留导致 ISCC 编译失败。
           .replace("@@UPDATE_FILES@@", "\n".join(files_lines))
           .replace("@@UPDATE_DELETES@@", "\n".join(delete_lines))
           .replace("@@STAGE@@", STAGE_DIR)
           .replace("@@DIST@@", DIST_DIR)
           .replace("@@LANG@@", lang_value)
           .replace("@@VERSION@@", version)
           .replace("@@UPDATE_HELPER@@", helper))
    iss_path = os.path.join(BUILD_DIR, "installer_update.iss")
    with open(iss_path, "w", encoding="utf-8-sig") as f:
        f.write(iss)
    log("[2/3] 已生成 %s" % iss_path)

    log("[3/3] 编译增量包（仅前端+后端代码，几 MB）...")
    t = time.time()
    r = run([ISCC, iss_path], check=False, quiet=True)
    out = (r.stdout or "")[-1500:] + (r.stderr or "")[-1500:]
    if r.returncode != 0:
        raise RuntimeError("ISCC 编译增量包失败：\n%s" % out)
    setup = os.path.join(DIST_DIR, "YOLO-Detection-Update.exe")
    if not os.path.isfile(setup):
        raise RuntimeError("编译完成但没找到 %s\n%s" % (setup, out))
    log()
    log("增量包生成完成：%s" % setup)
    log("  大小 %s，用时 %.0f 秒" % (human(os.path.getsize(setup)), time.time() - t))
    log("  内容：按改动清单覆盖 %d 个文件 + 删除 %d 个文件；update_helper 走临时通道"
        % (len(files_lines), len(delete_lines)))
    return setup


def write_version_info(version):
    """生成安装目录根部的 version.json，让启动器开机直接显示两个版本号。

    为什么要有这个文件：
      - 系统版本（业务版本）20261124a5 编在后端 .pyd 里，启动器打印欢迎语时
        后端还没起来，调不到接口；前端版本虽然能从 index.html 读，但启动器不解析 HTML。
      - 安装包版本 1.0.13/1.0.14 以前只存在于打包脚本里，客户机上没有任何记录。
    所以出包时把两个号写成一个小 JSON 放进安装根目录，启动器只读文件，最稳。

    文件同时写进 build/assets 和母版根：前者作为增量清单的"判定源"，
    后者作为全量包/增量包的"取材源"。读不到时启动器会显示占位文字，不阻塞启动。
    """
    system_version = "(未记录)"
    try:
        with io.open(os.path.join(PROJECT_DIR, "VERSION"), "r",
                     encoding="utf-8-sig") as fh:
            system_version = fh.read().strip() or system_version
    except OSError:
        pass
    payload = {
        "system_version": system_version,
        "installer_version": version,
        "note": "由构建脚本生成；启动器只读它显示版本号，不依赖后端接口。",
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    for d in (ASSETS_DIR, STAGE_DIR):
        try:
            os.makedirs(d, exist_ok=True)
            with io.open(os.path.join(d, "version.json"), "w",
                         encoding="utf-8", newline="") as fh:
                fh.write(text)
        except OSError as e:
            log("  [版本文件] 警告：写入 %s 失败：%s" % (d, e))
    log("  [版本文件] 系统版本 %s / 安装包版本 %s → version.json"
        % (system_version, version))


def check_version_consistency(src):
    """出包前校验「版本号五处一致」：调用同目录的 bump_version.py --check。
    版本真源是 <src>/VERSION，五处（后端常量/前端变量/JS查询串/侧栏 data-ver/侧栏文字）
    必须与它一致，否则前端版本自检会让页面每 5 秒无限硬刷新。校验不过直接抛异常中断构建。
    注意：这道只查「五处是否等于真源」，防不住「改了前端却忘记升真源」——那个由
    check_frontend_bump_freshness() 负责。"""
    checker = os.path.join(BUILD_DIR, "bump_version.py")
    r = run([sys.executable, checker, "--check", "--src", src], check=False)
    if r.returncode != 0:
        raise RuntimeError("版本号一致性校验失败：VERSION 真源与五处不同步，"
                           "请先运行 python bump_version.py --apply --src <源码根> 同步后再出包")
    log("[版本校验] 通过：VERSION 真源与五处版本号一致")


def check_frontend_bump_freshness(src):
    """出包前第二道版本校验：拦住「改了前端却忘记 bump 版本号」。

    为什么需要这道：check_version_consistency() 只查五处是否等于 VERSION 真源，
    如果开发者改了 JS/CSS/HTML 却没升 VERSION，五处仍全部等于旧真源，那道校验会放行，
    客户机上就可能出现「代码是新的、版本戳是旧的」——浏览器拿旧缓存、排查也对不上号。

    判定办法（大白话）：
      1. VERSION 号前 8 位是日期，比如 20261213a2 → 日期 2026-12-13；
      2. 用 git 查三个前端文件最后一次提交的日期，取其中最晚的；
      3. 前端最后改动日期 > VERSION 里的日期 → 说明改了前端没升号 → 拒绝打包。

    为什么只查 git 提交日期、不查文件修改时间(mtime)：
      打包脚本自己会往母版写文件、bump 脚本也会改前端文件，mtime 会被这些操作污染，
      误报「忘 bump」。git 提交日期只反映开发者真正 commit 的代码，稳定可靠。

    降级处理（不让校验本身把打包搞崩）：
      · 源码根不是 git 仓库 → 只警告跳过；
      · VERSION 号不是「8 位日期开头」→ 只警告跳过（老号/自定义号没法比）；
      · git 命令失败或读不到日期 → 只警告跳过。
    """
    # 前端三个文件：改了任意一个都需要让客户浏览器刷新，所以都纳入检查。
    frontend_files = ["js/app.js", "css/style.css", "index.html"]

    # 1) 读 VERSION 真源，取前 8 位当日期
    version_file = os.path.join(src, "VERSION")
    try:
        with open(version_file, "r", encoding="utf-8-sig") as f:
            raw = f.read().strip()
    except OSError as e:
        log("[bump 新鲜度] 警告：读不到 VERSION 真源（%s），跳过前端新鲜度检查" % e)
        return
    m = re.match(r"^(\d{8})", raw)
    if not m:
        log("[bump 新鲜度] 警告：VERSION 号 %r 不是「8 位日期开头」，没法比对日期，跳过"
            % raw)
        return
    version_day = m.group(1)

    # 2) 确认是 git 仓库，否则跳过（用 git rev-parse 探测，不写死 .git 目录存在就算）
    probe = subprocess.run(["git", "-C", src, "rev-parse", "--is-inside-work-tree"],
                           capture_output=True, text=True)
    if probe.returncode != 0 or probe.stdout.strip() != "true":
        log("[bump 新鲜度] 警告：源码根不是 git 仓库，没法查前端提交日期，跳过")
        return

    # 3) 逐个文件查最后提交日期，取最晚的那个
    latest_day = ""
    latest_name = ""
    for rel in frontend_files:
        full = os.path.join(src, rel)
        if not os.path.isfile(full):
            continue
        r = subprocess.run(
            ["git", "-C", src, "log", "-1", "--format=%ad", "--date=format:%Y%m%d", "--", rel],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            log("[bump 新鲜度] 警告：查 %s 的提交日期失败，跳过该文件" % rel)
            continue
        day = r.stdout.strip()
        if re.match(r"^\d{8}$", day) and day > latest_day:
            latest_day, latest_name = day, rel

    if not latest_day:
        log("[bump 新鲜度] 警告：没查到任何前端文件的提交日期，跳过")
        return

    # 4) 前端改动比版本戳还新 → 拦
    if latest_day > version_day:
        raise RuntimeError(
            "前端代码比版本号还新，疑似改了前端忘了 bump！\n"
            "  VERSION 真源日期：%s（号 %s）\n"
            "  前端最新提交日期：%s（文件 %s）\n"
            "  处理办法：先跑 python bump_version.py --set 新号 --src <源码根>，再重新打包。"
            % (version_day, raw, latest_day, latest_name)
        )
    log("[bump 新鲜度] 通过：前端最新提交 %s ≤ 版本号日期 %s" % (latest_day, version_day))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", default="all",
                    choices=["tools", "stage", "verify", "installer", "update", "all"],
                    help="update=只生成增量更新包 YOLO-Detection-Update.exe（需母版已 stage）")
    ap.add_argument("--force", action="store_true", help="强制重新复制")
    ap.add_argument("--skip-inno-download", action="store_true",
                    help="跳过 Inno Setup 下载（离线或已有镜像时）")
    ap.add_argument("--src", default=DEFAULT_SRC,
                    help="源码（主项目 / 开发测试目录）根路径；默认 %(default)s")
    ap.add_argument("--version", default=DEFAULT_VERSION,
                    help="安装包版本号（主.次 或 主.次.修订，如 1.0 / 1.0.1）；"
                         "注入 installer.iss 的 AppVersion/VersionInfoVersion，默认 %(default)s")
    ap.add_argument("--protect", default="cython", choices=("cython", "bytecode"),
                    help="构建期代码保护级别：cython=编译成 .pyd（默认）；"
                         "bytecode=回退到 sourceless .pyc")
    ap.add_argument("--strict-src", action="store_true",
                    help="源码顶层若出现未分类条目（既不在白名单/扩展、也不在排除列表），"
                         "直接中断构建（默认仅告警并跳过，下次发版前请显式归类）")
    args = ap.parse_args()
    global PROJECT_DIR, STRICT_SRC, PROTECT_MODE
    PROJECT_DIR = resolve_src(args.src)
    STRICT_SRC = args.strict_src
    PROTECT_MODE = args.protect
    log("源码目录（主项目）：%s" % PROJECT_DIR)
    try:
        # 版本号两道校验：出包相关步骤（stage/installer/update/all）前必查，tools/verify 跳过。
        # 第一道查五处是否等于真源；第二道查前端是否比版本戳还新（改前端忘 bump）。
        if args.step in ("stage", "installer", "update", "all"):
            check_version_consistency(PROJECT_DIR)
            check_frontend_bump_freshness(PROJECT_DIR)
        if args.step in ("tools", "all"):
            step_tools(include_inno=not args.skip_inno_download)
        if args.step in ("stage", "all"):
            step_stage(force=args.force, version=args.version)
        if args.step in ("verify", "all"):
            step_verify()
        if args.step in ("installer", "all"):
            step_installer(version=args.version)
        if args.step == "update":
            step_update_installer(version=args.version)
    except Exception as e:  # noqa: BLE001
        log()
        log("[构建失败] %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
