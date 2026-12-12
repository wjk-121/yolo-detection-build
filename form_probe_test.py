# -*- coding: utf-8 -*-
"""真实卸载器交互探针：验证「卸载选项」窗体的单选按钮能被鼠标点中。

与旧版的区别（旧版验证不足，导致 2026-11-13 的修复误判为通过）：
  * 旧版构建的是【安装器】，在 InitializeSetup 里弹窗，并非真正的 uninstall.exe；
  * 旧版只是从 Pascal 侧预置 Checked 来"模拟"勾选，从未投递任何真实点击。
  因此旧版根本覆盖不到「用户点击复选框/单选按钮」这个动作，也就发现不了
  OnClick 互斥互相回滚导致的"点不动"。

本版：编译一个最小安装器 -> 静默安装 -> 运行它生成的 unins000.exe ->
用真实鼠标事件点击「清除所有数据」-> 读两个单选按钮的 BM_GETCHECK 状态 ->
点击「确定」-> 读 InitializeUninstall 写出的结果文件。全程验证的是真实卸载流程。

验证结束会清理所有临时产物（探针 exe/iss、临时安装目录、结果文件）。
"""
import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from ctypes import wintypes

BUILD = os.path.dirname(os.path.abspath(__file__))
ISCC = r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
ISS = os.path.join(BUILD, "_uc_probe.iss")
PAYLOAD = os.path.join(BUILD, "_uc_probe_payload.txt")
EXE = os.path.join(BUILD, "_UCProbe.exe")
# 每次运行用唯一目录：连续跑多轮时，上一轮卸载器可能仍在异步清理自己的目录，
# 复用同一路径会让静默安装走"升级"分支而不生成 unins000.exe（探针自身误报）。
PROBE_DIR = os.path.join(tempfile.gettempdir(),
                         "UCProbe_%d_%d" % (os.getpid(), int(time.time()) % 100000))
RESULT = os.path.join(tempfile.gettempdir(),
                      "uc_probe_result_%d.txt" % os.getpid())

u = ctypes.WinDLL("user32", use_last_error=True)
P = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
BM_GETCHECK = 0x00F0
BST_CHECKED = 1
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


def txt(h):
    n = u.GetWindowTextLengthW(h)
    b = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(h, b, n + 1)
    return b.value


def cls(h):
    b = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(h, b, 256)
    return b.value


def tops():
    out = []
    def cb(h, _l):
        out.append(h)
        return True
    u.EnumWindows(P(cb), 0)
    return out


def kids(h):
    out = []
    def cb(c, _l):
        out.append(c)
        return True
    u.EnumChildWindows(h, P(cb), 0)
    return out


def check(h):
    return u.SendMessageW(h, BM_GETCHECK, 0, 0)


def center(h):
    r = RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    return (r.left + r.right) // 2, (r.top + r.bottom) // 2


def real_click(h):
    """投递真实鼠标事件（由桌面会话分发，能触发 VCL 的 Click/OnClick）。"""
    x, y = center(h)
    u.SetCursorPos(x, y)
    time.sleep(0.12)
    u.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.08)
    u.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(0.35)


def message_click(h):
    """退化方案：直接给控件发鼠标按下/抬起消息（不依赖前台窗口焦点）。"""
    x, y = center(h)
    lparam = (y & 0xFFFF) << 16 | (x & 0xFFFF)
    u.SendMessageW(h, WM_LBUTTONDOWN, MK_LBUTTON, lparam)
    u.SendMessageW(h, WM_LBUTTONUP, 0, lparam)
    time.sleep(0.35)


def make_iss():
    src = open(os.path.join(BUILD, "build_portable.py"), encoding="utf-8").read()
    m = re.search(r'ISS_TEMPLATE = r"""(.*?)"""', src, re.S)
    if not m:
        raise RuntimeError("找不到 ISS_TEMPLATE")
    code = code_orig = m.group(1)
    body = code[code.index("[Code]"):]

    # 1) 探针没有 runtime/python.exe 与 uninstall_cleanup.py，去掉 usDone 的提示框，
    #    避免卸载器卡在 MsgBox 上。
    body = body.replace("if (not PurgeData) and (not UninstallSilent) then",
                        "if False then")
    # 2) 把 InitializeUninstall 的最终选择写进结果文件，便于断言。
    needle = "    PurgeData := AskPurgeChoice();"
    if needle not in body:
        raise RuntimeError("找不到 AskPurgeChoice 调用，模板可能已改")
    res_pascal = RESULT.replace("\\", "\\")
    body = body.replace(needle, needle + "\n"
                        "  if UninstallCancelled then\n"
                        "    SaveStringToFile('" + res_pascal + "', 'CANCEL', False)\n"
                        "  else if PurgeData then\n"
                        "    SaveStringToFile('" + res_pascal + "', 'PURGE', False)\n"
                        "  else\n"
                        "    SaveStringToFile('" + res_pascal + "', 'KEEP', False);")

    with open(PAYLOAD, "w", encoding="utf-8") as f:
        f.write("probe\n")
    iss = (
        "[Setup]\n"
        # 唯一 AppId：否则连续多轮安装会被 Inno 当成"同一应用已安装"而走升级
        # 分支，静默安装直接退出、不生成 unins000.exe（探针自身误报）。
        "AppId={{" + str(uuid.uuid4()) + "}\n"
        "AppName=UCProbe\n"
        "AppVersion=1.0\n"
        "DefaultDirName=" + PROBE_DIR + "\n"
        "OutputDir=" + BUILD + "\n"
        'OutputBaseFilename=_UCProbe\n'
        "PrivilegesRequired=lowest\n"
        "DisableProgramGroupPage=yes\n"
        "UninstallDisplayName=UCProbe\n"
        "\n[Languages]\n"
        'Name: "default"; MessagesFile: "compiler:Default.isl"\n'
        "\n[Files]\n"
        'Source: "' + PAYLOAD + '"; DestDir: "{app}"\n'
        "\n" + body + "\n"
    )
    with open(ISS, "w", encoding="utf-8-sig") as f:
        f.write(iss)


def compile_probe():
    r = subprocess.run([ISCC, ISS], capture_output=True, text=True,
                       errors="replace", timeout=180)
    if r.returncode != 0 or not os.path.isfile(EXE):
        print((r.stdout or "")[-3000:], (r.stderr or "")[-3000:])
        raise RuntimeError("探针编译失败（Pascal 语法错误请据此修正）")
    print("[编译] 最小安装器 OK，%d 字节" % os.path.getsize(EXE), flush=True)


def read_result():
    try:
        with open(RESULT, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def find_dialog(timeout=25):
    start = time.time()
    while time.time() - start < timeout:
        for h in tops():
            if "卸载选项" in (txt(h) or ""):
                return h
        time.sleep(0.2)
    return None


def force_front(h):
    """把卸载选项窗显式置为前台；返回是否真的成为前台窗口。

    Windows 有前台窗口锁：非前台进程调用 SetForegroundWindow 可能失败，
    这正是用户遇到「复选框点不动」的另一半根因——点击被别的窗口接走。
    """
    u.ShowWindow(h, 9)              # SW_RESTORE
    u.BringWindowToTop(h)
    u.SetForegroundWindow(h)
    time.sleep(0.35)
    fg = u.GetForegroundWindow()
    return fg == h, fg


def close_stale_dialogs():
    """关掉上一轮可能残留的「卸载选项」窗口，避免 find_dialog 找到旧窗体。

    卸载器点完确定后可能仍在异步清理目录，窗口不一定立刻销毁；不关掉的话
    下一轮会命中旧窗口（状态还是上一轮点过的），造成随机 FAIL。
    """
    n = 0
    for _ in range(3):
        hits = [h for h in tops() if "卸载选项" in (txt(h) or "")]
        if not hits:
            break
        for h in hits:
            u.PostMessageW(h, 0x0010, 0, 0)   # WM_CLOSE
        n += len(hits)
        time.sleep(0.5)
    return n


def controls(hwnd):
    keep = purge = ok = None
    labels = []
    for c in kids(hwnd):
        t = txt(c) or ""
        cn = cls(c) or ""
        if "Button" not in cn and "RadioButton" not in cn and "CheckBox" not in cn:
            continue
        if not t:
            continue
        labels.append("%s:%s" % (cn, t))
        if "保留数据" in t:
            keep = c
        elif "清除所有数据" in t:
            purge = c
        elif "确定" in t:
            ok = c
    return keep, purge, ok, labels


def run_probe(with_navicat=False):
    try:
        os.remove(RESULT)
    except OSError:
        pass
    # 静默安装，生成真正的 unins000.exe
    r = subprocess.run([EXE, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                       capture_output=True, text=True, errors="replace", timeout=120)
    unins = os.path.join(PROBE_DIR, "unins000.exe")
    if not os.path.isfile(unins):
        listing = (os.listdir(PROBE_DIR) if os.path.isdir(PROBE_DIR)
                   else "目录不存在")
        raise RuntimeError("未生成卸载器：%s（rc=%s stdout=%r stderr=%r 目录=%r）" %
                           (unins, r.returncode, (r.stdout or "")[-300:],
                            (r.stderr or "")[-300:], listing))
    print("[安装] 已生成真实卸载器 unins000.exe", flush=True)

    if with_navicat:
        # 模拟「随本平台安装过 Navicat」的客户机：目录存在时卸载选项窗
        # 才会出现第三个复选框。
        os.makedirs(os.path.join(PROBE_DIR, "Navicat-Premium-Lite"),
                    exist_ok=True)
    stale = close_stale_dialogs()
    if stale:
        print("[清理] 关闭上一轮残留选项窗 %d 个" % stale, flush=True)

    proc = subprocess.Popen([unins])
    hwnd = find_dialog()
    if not hwnd:
        raise RuntimeError("卸载选项窗体未出现（卸载器可能已静默退出）")
    time.sleep(0.4)
    # 严格模式：故意不施加任何外部置前，检验【产品代码自身】是否能让窗体可点。
    # 只有"不帮忙置前也能点中"才算修复到位。
    fg0 = u.GetForegroundWindow()
    print("[焦点] 不做任何外部置前：前台=%s 选项窗=%s 同一=%s" %
          (fg0, hwnd, fg0 == hwnd), flush=True)

    keep, purge, ok, labels = controls(hwnd)
    print("[窗体] 控件：%s" % labels, flush=True)

    nav_box = None
    for c in kids(hwnd):
        if "同时卸载" in (txt(c) or ""):
            nav_box = c
            break
    nav_ok = True
    if with_navicat:
        if nav_box is None:
            print("[Navicat] 复选框未出现（应为出现）", flush=True)
            nav_ok = False
        else:
            init = check(nav_box)
            print("[Navicat] 复选框初始=%d（应为 1）" % init, flush=True)
            real_click(nav_box)
            after_click = check(nav_box)
            print("[Navicat] 真实鼠标点击后=%d（应为 0）" % after_click,
                  flush=True)
            nav_ok = (init == BST_CHECKED and after_click != BST_CHECKED)
    else:
        nav_ok = (nav_box is None)
        print("[Navicat] 未安装时复选框应不显示：%s" %
              ("OK" if nav_ok else "FAIL（多出了控件）"), flush=True)
    if not (keep and purge and ok):
        raise RuntimeError("控件不齐，无法验证")
    before = (check(keep), check(purge))
    print("[初始] keep=%d purge=%d（应为 1/0）" % before, flush=True)

    # 关键：真实鼠标点击「清除所有数据」
    real_click(purge)
    after_mouse = (check(keep), check(purge))
    print("[真实鼠标点击后] keep=%d purge=%d（应为 0/1）" % after_mouse, flush=True)

    method = "真实鼠标"
    needed_force = False
    if after_mouse[1] != BST_CHECKED:
        needed_force = True
        print("      首次点击未生效 -> 检查是否因为窗体未置前", flush=True)
        is_front, fg = force_front(hwnd)
        print("      外部置前成功=%s" % is_front, flush=True)
        real_click(purge)
        after_mouse = (check(keep), check(purge))
        print("      [置前后真实鼠标点击] keep=%d purge=%d" % after_mouse,
              flush=True)
        if after_mouse[1] != BST_CHECKED:
            print("      仍无效 -> 退化 WM_LBUTTON 消息", flush=True)
            message_click(purge)
            after_mouse = (check(keep), check(purge))
            method = "WM_LBUTTON 消息"

    real_click(ok)
    try:
        proc.wait(timeout=25)
    except subprocess.TimeoutExpired:
        proc.kill()
    return before, after_mouse, read_result(), method, needed_force, nav_ok


def cleanup():
    for p in (ISS, EXE, PAYLOAD, RESULT):
        try:
            os.remove(p)
        except OSError:
            pass
    # 卸载器可能在进程退出后异步补写 unins000.dat，删一次可能删不干净；
    # 等一小会儿并重试，确保不留下任何测试残留。
    time.sleep(1.5)
    for _ in range(8):
        if not os.path.isdir(PROBE_DIR):
            break
        shutil.rmtree(PROBE_DIR, ignore_errors=True)
        if os.path.isdir(PROBE_DIR):
            time.sleep(0.4)
    print("[清理] 临时探针产物已全部删除（残留=%s）" %
          os.path.isdir(PROBE_DIR), flush=True)


def main():
    with_navicat = "--with-navicat" in sys.argv
    print("模式：%s" % ("模拟已装 Navicat" if with_navicat else "未装 Navicat"),
          flush=True)
    ok = False
    try:
        make_iss()
        compile_probe()
        before, after, res, method, needed_force, nav_ok = run_probe(with_navicat)
        print("[结果] InitializeUninstall 写出：%r（应为 PURGE）" % res, flush=True)
        checks = {
            "初始默认=保留": before == (BST_CHECKED, 0),
            "点击清除后互斥生效": after == (0, BST_CHECKED),
            "确定后返回 PURGE": res == "PURGE",
            "无需外部置前即可点中": not needed_force,
            "Navicat 复选框符合预期": nav_ok,
        }
        for k, v in checks.items():
            print("      %-24s %s" % (k, "OK" if v else "FAIL"), flush=True)
        ok = all(checks.values()) and method == "真实鼠标"
        print("=== 真实卸载器交互验证%s（点击方式：%s，外部置前=%s）===" %
              ("通过" if ok else "未通过", method, needed_force), flush=True)
    finally:
        cleanup()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
