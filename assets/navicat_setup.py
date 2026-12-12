# -*- coding: utf-8 -*-
"""可选组件：自动下载并静默安装 Navicat Premium Lite（带独立实时进度窗口）。

由 installer.iss 的 [Code] / CurStepChanged(ssPostInstall) 以 ewNoWait 启动：
  runtime\\python.exe navicat_setup.py --root "{app}" --desktop-icon 0|1

【绝不拖累主任务】的保证：
  1) Inno 侧用 ewNoWait 非阻塞启动，主安装向导立刻进入完成页；
  2) 本脚本是独立进程，所有异常都捕获、退出码恒为 0；
  3) 进度与失败原因只显示在本脚本自己的窗口里，不弹任何阻断主安装的对话框。
  失败时窗口会明确写出分类原因、手动下载链接，以及「主程序不受影响」。

官网真实下载机制（2026-11 实测；直接 GET direct-download 只会拿到中转页）：
  1) GET  https://www.navicat.com.cn/download/navicat-premium-lite.html
  2) POST https://www.navicat.com.cn/includes/Navicat/direct_download.php
     -> JSON {"download_link":"dn.navicat.com.cn/download/xxx.exe"}
  3) GET  https://<download_link> -> 302 阿里云 OSS 签名直链 -> 真正 exe（约 161MB）

路径约定（全部跟随 YOLO-Detection 系统根目录 --root）：
  下载暂存 <root>\\_navicat_download（结束连同安装包一并删除）
  安装位置 <root>\\Navicat-Premium-Lite（无空格，规避 /DIR 引号问题）
  日志/进度/状态 <root>\\data\\navicat_setup.{log,progress,status,ok}
  桌面快捷方式 跟随主安装向导的「创建桌面快捷方式」勾选
"""
import argparse
import io
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback

try:
    import requests
except ImportError:
    requests = None
    from urllib.request import Request, urlopen
    from urllib.parse import urlencode

PAGE_URL = "https://www.navicat.com.cn/download/navicat-premium-lite.html"
PRODUCT_URL = "https://www.navicat.com.cn/products/navicat-premium-lite"
API_URL = "https://www.navicat.com.cn/includes/Navicat/direct_download.php"
DIRECT_PAGE = "https://www.navicat.com.cn/download/direct-download?product={p}&location={loc}"
FALLBACK_PRODUCTS = ["navicat18_premium_lite_cs_x64.exe",
                     "navicat17_premium_lite_cs_x64.exe"]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
MIN_EXE_SIZE = 5 * 1024 * 1024
TOTAL_DEADLINE = 600            # 下载总时限，避免无限等待

BG, BG2, FG, ACCENT = "#1b222d", "#2a3340", "#eceae5", "#c9986b"
GREEN, RED, MUTED = "#5aa96c", "#e0655a", "#a8adb7"

CATEGORY = {
    "network": "网络不可达（请检查本机网络、代理或防火墙）",
    "timeout": "连接或下载超时",
    "source": "官网下载接口 / 直链已变更，或返回了非安装包内容",
    "install": "Navicat 静默安装未成功",
    "arch": "当前系统不是 64 位，官网仅提供 64 位安装包",
    "unknown": "未预期的内部异常",
}


class InstallFailure(Exception):
    def __init__(self, category, detail):
        super().__init__(detail)
        self.category = category
        self.detail = detail


def classify(exc):
    """把底层异常翻译成用户能看懂的失败分类。"""
    if isinstance(exc, InstallFailure):
        return exc.category, exc.detail
    name = type(exc).__name__
    low = str(exc).lower()
    if requests:
        if isinstance(exc, requests.exceptions.Timeout):
            return "timeout", "请求超时：%s" % exc
        if isinstance(exc, requests.exceptions.ConnectionError):
            return "network", "无法连接服务器：%s" % exc
        if isinstance(exc, requests.exceptions.HTTPError):
            return "source", "服务器返回错误：%s" % exc
    if any(k in name.lower() for k in ("timeout", "timedout")) or "timed out" in low:
        return "timeout", "请求超时：%s" % exc
    if any(k in name.lower() for k in ("connection", "urlerror", "gaierror", "socket")):
        return "network", "无法连接服务器：%s" % exc
    return "unknown", "%s: %s" % (name, exc)


# --------------------------------------------------------------------------
# 独立进度窗口：主线程跑 tkinter，工作线程跑下载/安装，通过队列推送进度
# --------------------------------------------------------------------------
class ProgressWindow(object):
    def __init__(self, auto_close=False):
        self.q = queue.Queue()
        self.enabled = False
        self.auto_close = auto_close
        self.root = None
        self.pct = 0
        try:
            import tkinter as tk
            self.tk = tk
            root = tk.Tk()
            self.root = root
            root.title("Navicat Premium Lite · 可选组件安装")
            root.geometry("580x400")
            root.resizable(False, False)
            root.configure(bg=BG)
            try:
                root.iconbitmap(os.path.join(os.path.dirname(
                    os.path.abspath(__file__)), "YOLO.ico"))
            except Exception:
                pass

            tk.Label(root, text="可选组件安装", bg=BG, fg=ACCENT,
                     font=("Microsoft YaHei", 10, "bold")).pack(
                         anchor="w", padx=20, pady=(14, 0))
            tk.Label(root, text="Navicat Premium Lite", bg=BG, fg=FG,
                     font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=20)

            self.phase = tk.StringVar(value="正在初始化…")
            tk.Label(root, textvariable=self.phase, bg=BG, fg=FG,
                     font=("Microsoft YaHei", 10), anchor="w").pack(
                         fill="x", padx=20, pady=(12, 6))

            self.canvas = tk.Canvas(root, height=12, bg=BG2,
                                   highlightthickness=0)
            self.canvas.pack(fill="x", padx=20)
            self.bar = self.canvas.create_rectangle(0, 0, 0, 12,
                                                    fill=ACCENT, width=0)
            self.detail = tk.StringVar(value="准备中…")
            tk.Label(root, textvariable=self.detail, bg=BG, fg=MUTED,
                     font=("Microsoft YaHei", 9), anchor="w").pack(
                         fill="x", padx=20, pady=(6, 10))

            box = tk.Frame(root, bg=BG2)
            box.pack(fill="both", expand=True, padx=20)
            self.text = tk.Text(box, height=8, bg=BG2, fg=MUTED,
                                font=("Consolas", 9), relief="flat",
                                wrap="word")
            sb = tk.Scrollbar(box, command=self.text.yview)
            self.text.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            self.text.pack(side="left", fill="both", expand=True, padx=6, pady=6)

            bottom = tk.Frame(root, bg=BG)
            bottom.pack(fill="x", padx=20, pady=(10, 14))
            self.result = tk.Label(bottom, text="", bg=BG, fg=FG,
                                   font=("Microsoft YaHei", 9), anchor="w",
                                   justify="left", wraplength=430)
            self.result.pack(side="left", fill="x", expand=True)
            self.btn = tk.Button(bottom, text="请稍候…", width=10,
                                 state="disabled", bg=BG2, fg=FG,
                                 relief="flat", command=self.close)
            self.btn.pack(side="right")
            self.enabled = True
        except Exception as e:
            self.enabled = False
            try:
                print("[进度窗口不可用，退化为纯日志模式] %s" % e, flush=True)
            except Exception:
                pass

    def emit(self, kind, *args):
        self.q.put((kind, args))

    def close(self):
        if self.root:
            try:
                self.root.destroy()
            except Exception:
                pass

    def _draw(self, pct):
        self.pct = max(0, min(100, pct))
        w = self.canvas.winfo_width() or 540
        self.canvas.coords(self.bar, 0, 0, int(w * self.pct / 100.0), 12)

    def pump(self):
        try:
            while True:
                kind, a = self.q.get_nowait()
                if kind == "phase":
                    self.phase.set(a[0])
                elif kind == "progress":
                    self._draw(a[0])
                    self.detail.set(a[1])
                elif kind == "log":
                    self.text.insert("end", a[0] + "\n")
                    self.text.see("end")
                elif kind == "done":
                    ok, msg = a[0], a[1]
                    self.btn.configure(state="normal",
                                       text="完成" if ok else "关闭")
                    self.result.configure(
                        text=msg, fg=GREEN if ok else RED)
                    self.phase.set("安装完成" if ok else "安装未完成")
                    if ok:
                        self._draw(100)
                        self.detail.set("全部步骤已结束，安装包已清理")
                    if self.auto_close and self.root:
                        self.root.after(1500, self.close)
        except queue.Empty:
            pass
        except Exception:
            pass
        if self.root:
            try:
                self.root.after(120, self.pump)
            except Exception:
                pass

    def run(self):
        if self.enabled and self.root:
            self.root.after(120, self.pump)
            self.root.mainloop()


# --------------------------------------------------------------------------
# 日志 / 进度上报
# --------------------------------------------------------------------------
class Reporter(object):
    def __init__(self, root, ui):
        self.path = os.path.join(root, "data", "navicat_setup.log")
        self.progress_path = os.path.join(root, "data", "navicat_setup.progress")
        self.lines = []
        self.ui = ui
        self.pct = 0
        self.phase_text = ""

    def add(self, msg):
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
        self.lines.append(line)
        try:
            print(line, flush=True)
        except Exception:
            pass
        self.ui.emit("log", line)

    def phase(self, text, pct=None):
        self.phase_text = text
        if pct is not None:
            self.pct = pct
        self.add("阶段：%s" % text)
        self.ui.emit("phase", text)
        if pct is not None:
            self.ui.emit("progress", pct, text)
        self._write_progress()

    def progress(self, pct, detail):
        self.pct = pct
        self.ui.emit("progress", pct, detail)
        self._write_progress()

    def _write_progress(self):
        try:
            os.makedirs(os.path.dirname(self.progress_path), exist_ok=True)
            with io.open(self.progress_path, "w", encoding="utf-8") as f:
                f.write("%s|%d|%s\n" % (self.phase_text, self.pct,
                                        self.pct and "" or ""))
        except Exception:
            pass

    def done(self, ok, msg):
        self.ui.emit("done", ok, msg)
        self.add("结果：%s" % msg.replace("\n", " "))

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with io.open(self.path, "w", encoding="utf-8") as f:
                f.write("\n".join(self.lines) + "\n")
        except Exception:
            pass


def write_status(root, text, ok=False):
    folder = os.path.join(root, "data")
    try:
        os.makedirs(folder, exist_ok=True)
        with io.open(os.path.join(folder, "navicat_setup.status"), "w",
                     encoding="utf-8") as f:
            f.write(text)
        marker = os.path.join(folder, "navicat_setup.ok")
        if ok:
            with io.open(marker, "w", encoding="utf-8") as f:
                f.write("OK")
        elif os.path.isfile(marker):
            os.remove(marker)
    except Exception:
        pass


# --------------------------------------------------------------------------
# 桌面快捷方式
# --------------------------------------------------------------------------
def desktop_dirs():
    out = [os.path.join(os.environ.get("PUBLIC") or r"C:\Users\Public", "Desktop"),
           os.path.join(os.path.expanduser("~"), "Desktop")]
    one = os.environ.get("OneDrive")
    if one:
        out.append(os.path.join(one, "Desktop"))
    return [d for d in dict.fromkeys(out) if os.path.isdir(d)]


def navicat_lnks():
    found = set()
    for d in desktop_dirs():
        try:
            for n in os.listdir(d):
                if n.lower().endswith(".lnk") and "navicat" in n.lower():
                    found.add(os.path.join(d, n))
        except OSError:
            pass
    return found


def find_navicat_exe(install_dir):
    for root, _d, files in os.walk(install_dir):
        for n in files:
            if n.lower().endswith(".exe") and "navicat" in n.lower():
                return os.path.join(root, n)
    for root, _d, files in os.walk(install_dir):
        for n in files:
            if n.lower().endswith(".exe"):
                return os.path.join(root, n)
    return ""


def make_shortcut(exe, lnk_path):
    ps = ('$s=(New-Object -ComObject WScript.Shell).CreateShortcut("%s");'
          '$s.TargetPath="%s";$s.WorkingDirectory="%s";$s.Save()' %
          (lnk_path, exe, os.path.dirname(exe)))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                        "-Command", ps], capture_output=True, timeout=60)
    return r.returncode == 0


def manage_shortcut(desired, before, install_dir, rep):
    after = navicat_lnks()
    added = after - before
    if not desired:
        for p in added:
            try:
                os.remove(p)
                rep.add("移除本次新增桌面快捷方式（用户未勾选）：%s" % p)
            except OSError as e:
                rep.add("移除快捷方式失败：%s" % e)
    elif added or after:
        rep.add("桌面快捷方式已由 Navicat 安装器创建")
    else:
        exe = find_navicat_exe(install_dir)
        if not exe:
            rep.add("未找到 navicat.exe，无法补建桌面快捷方式")
            return
        for d in desktop_dirs()[:1]:
            lnk = os.path.join(d, "Navicat Premium Lite.lnk")
            try:
                if make_shortcut(exe, lnk):
                    rep.add("已补建桌面快捷方式：%s" % lnk)
                    break
            except Exception as e:
                rep.add("补建快捷方式失败：%s" % e)


# --------------------------------------------------------------------------
# 官网解析 / 下载 / 安装
# --------------------------------------------------------------------------
def make_session():
    if requests:
        s = requests.Session()
        s.headers.update({"User-Agent": UA})
        return s
    return None


def http_text(sess, url, timeout=20):
    if sess:
        r = sess.get(url, timeout=timeout)
        r.raise_for_status()
        return r.text
    with urlopen(Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def candidate_products(rep):
    pairs = []
    try:
        html = http_text(make_session(), PAGE_URL)
        hits = re.findall(
            r"direct-download\?product=([A-Za-z0-9_\-]+\.exe)(?:&amp;|&)location=(\d+)",
            html)
        seen = set()
        for prod, loc in hits:
            low = prod.lower()
            if "premium_lite" in low and "64" in low and prod not in seen:
                seen.add(prod)
                pairs.append((prod, int(loc)))
        rep.add("官网解析到 %d 个 Premium Lite 64 位版本：%s" %
                (len(pairs), [p for p, _ in pairs][:5]))
    except Exception as e:
        cat, detail = classify(e)
        rep.add("官网下载页解析失败（%s / %s），改用内置版本列表" % (cat, detail))
    if not pairs:
        pairs = [(p, 1) for p in FALLBACK_PRODUCTS]
    out = []
    for prod, _ in list(pairs):
        for loc in (1, 2, 3):
            if (prod, loc) not in out:
                out.append((prod, loc))
    return out


def resolve_cdn(sess, product, location, rep):
    referer = DIRECT_PAGE.format(p=product, loc=location)
    data = {"product": product, "location": str(location),
            "support": "", "linux_dist": ""}
    rep.add("向官网换取下载直链（镜像 %s）…" % location)
    try:
        if sess:
            r = sess.post(API_URL, data=data, timeout=25,
                          headers={"User-Agent": UA,
                                   "X-Requested-With": "XMLHttpRequest",
                                   "Referer": referer})
            r.raise_for_status()
            payload = r.json()
        else:
            import json
            req = Request(API_URL, data=urlencode(data).encode("utf-8"),
                          headers={"User-Agent": UA,
                                   "X-Requested-With": "XMLHttpRequest",
                                   "Referer": referer})
            with urlopen(req, timeout=25) as r:
                payload = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        cat, detail = classify(e)
        raise InstallFailure(cat, "换取下载直链失败：%s" % detail)
    link = (payload.get("download_link") or "").strip().lstrip("/")
    if not link:
        raise InstallFailure("source", "官网接口未返回 download_link：%s" %
                            str(payload)[:150])
    cdn = link if link.startswith("http") else "https://" + link
    rep.add("  直链：%s" % cdn)
    return cdn


def fetch(sess, url, dest, rep, deadline):
    rep.add("开始下载安装包…")
    t0 = time.time()
    total = 0
    last_emit = 0
    try:
        if sess:
            with sess.get(url, stream=True, timeout=(15, 90),
                          headers={"Referer": PAGE_URL},
                          allow_redirects=True) as r:
                r.raise_for_status()
                total_expect = int(r.headers.get("Content-Length") or 0)
                with open(dest, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        if chunk:
                            f.write(chunk)
                            total += len(chunk)
                            if time.time() > deadline:
                                raise InstallFailure("timeout", "下载超过总时限 %ds" %
                                                     TOTAL_DEADLINE)
                            now = time.time()
                            if now - last_emit >= 0.3:
                                last_emit = now
                                pct = (12 + 68 * total / total_expect
                                       if total_expect else 20)
                                speed = total / max(0.1, now - t0) / 1048576.0
                                rep.progress(min(80, int(pct)),
                                             "已下载 %.1f / %.1f MB（%d%%）· %.1f MB/s" %
                                             (total / 1048576.0,
                                              total_expect / 1048576.0,
                                              min(100, int(100 * total / total_expect))
                                              if total_expect else 0, speed))
        else:
            with urlopen(Request(url, headers={"User-Agent": UA,
                                              "Referer": PAGE_URL}),
                         timeout=90) as r, open(dest, "wb") as f:
                total_expect = int(r.headers.get("Content-Length") or 0)
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    total += len(chunk)
                    if time.time() > deadline:
                        raise InstallFailure("timeout", "下载超过总时限 %ds" %
                                             TOTAL_DEADLINE)
                    now = time.time()
                    if now - last_emit >= 0.3:
                        last_emit = now
                        pct = 12 + 68 * total / total_expect if total_expect else 20
                        rep.progress(min(80, int(pct)),
                                     "已下载 %.1f / %.1f MB" %
                                     (total / 1048576.0,
                                      total_expect / 1048576.0))
    except InstallFailure:
        raise
    except Exception as e:
        cat, detail = classify(e)
        raise InstallFailure(cat, "下载中断：%s" % detail)

    size = os.path.getsize(dest)
    with open(dest, "rb") as f:
        magic = f.read(2)
    if size < MIN_EXE_SIZE or magic != b"MZ":
        raise InstallFailure("source",
                             "下载到的不是有效安装包（%d 字节，文件头 %r）" %
                             (size, magic))
    rep.add("下载完成：%.1f MB，PE 头校验通过" % (size / 1048576.0))
    return True


def download(pairs, dest, rep, direct_url=""):
    deadline = time.time() + TOTAL_DEADLINE
    sess = make_session()
    if direct_url:
        try:
            return fetch(sess, direct_url, dest, rep, deadline)
        except Exception as e:
            cat, detail = classify(e)
            raise InstallFailure(cat, "指定直链下载失败：%s" % detail)
    errors = []
    for product, loc in pairs:
        try:
            cdn = resolve_cdn(sess, product, loc, rep)
            if fetch(sess, cdn, dest, rep, deadline):
                return True
        except Exception as e:
            cat, detail = classify(e)
            rep.add("  镜像 %s 失败（%s）：%s" % (loc, CATEGORY.get(cat, cat), detail))
            errors.append((cat, detail))
        try:
            os.remove(dest)
        except OSError:
            pass
    if errors:
        cat, detail = errors[-1]
        raise InstallFailure(cat, "全部 %d 个下载源均失败：%s" %
                             (len(pairs), detail))
    raise InstallFailure("source", "没有可用的下载源")


# --------------------------------------------------------------------------
# 主流程（工作线程）
# --------------------------------------------------------------------------
def run_install(args, rep):
    root = os.path.abspath(args.root)
    desired = args.desktop_icon == "1"
    tmp_dir = os.path.join(root, "_navicat_download")
    install_dir = os.path.join(root, "Navicat-Premium-Lite")
    installer = os.path.join(tmp_dir, "navicat_premium_lite_x64.exe")
    write_status(root, "RUNNING")
    os.makedirs(tmp_dir, exist_ok=True)
    before = navicat_lnks()

    rep.phase("检查系统架构", 2)
    arch = os.environ.get("PROCESSOR_ARCHITECTURE", "AMD64")
    rep.add("系统架构 %s · 桌面快捷方式跟随：%s" %
            (arch, "创建" if desired else "不创建"))
    if "64" not in arch and arch.upper() != "AMD64":
        raise InstallFailure("arch", "PROCESSOR_ARCHITECTURE=%s" % arch)

    rep.phase("连接官网，解析可用版本", 5)
    pairs = [] if args.url else candidate_products(rep)

    rep.phase("换取下载直链", 10)
    download(pairs, installer, rep, args.url)

    rep.phase("校验安装包", 82)
    if not args.skip_install:
        rep.phase("静默安装 Navicat Premium Lite（约 1–3 分钟）", 88)
        cmd = [installer, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
               "/DIR=" + install_dir,
               "/MERGETASKS=" + ("desktopicon" if desired else "!desktopicon")]
        rep.add("执行：%s" % " ".join(cmd[1:]))
        try:
            r = subprocess.run(cmd, timeout=420, capture_output=True)
            rep.add("安装器退出码：%s" % r.returncode)
            if r.returncode != 0:
                raise InstallFailure("install",
                                     "安装器返回码 %s（可查看 Navicat 安装日志）" %
                                     r.returncode)
        except subprocess.TimeoutExpired:
            raise InstallFailure("install", "静默安装超过 7 分钟未完成")
        except InstallFailure:
            raise
        except Exception as e:
            cat, detail = classify(e)
            raise InstallFailure(cat, "启动安装器失败：%s" % detail)

        rep.phase("处理桌面快捷方式", 95)
        manage_shortcut(desired, before, install_dir, rep)
    else:
        rep.add("--skip-install：跳过安装（调试模式）")

    rep.phase("清理临时安装包", 98)
    return tmp_dir, installer


def worker(args, ui):
    rep = Reporter(args.root, ui)
    tmp_dir = None
    installer = None
    try:
        # run_install 内部会创建临时目录，先记录下来保证 finally 能清理
        tmp_dir = os.path.join(os.path.abspath(args.root), "_navicat_download")
        installer = os.path.join(tmp_dir, "navicat_premium_lite_x64.exe")
        run_install(args, rep)
        write_status(args.root, "OK", ok=True)
        rep.phase("完成", 100)
        rep.done(True, "✓ 安装完成。\nYOLO 智能检测平台不受影响，可正常使用。")
    except Exception as exc:
        cat, detail = classify(exc)
        title = CATEGORY.get(cat, cat)
        write_status(args.root, "FAIL: %s: %s" % (cat, detail))
        rep.add("失败分类：%s" % title)
        rep.add("失败详情：%s" % detail)
        if cat == "unknown":
            rep.add(traceback.format_exc())
        rep.done(False,
                 "✗ %s\n%s\n\n主程序 YOLO-Detection 的安装完全不受影响，"
                 "可正常使用。\n如需该工具，请稍后手动下载：\n%s" %
                 (title, detail[:160], PRODUCT_URL))
    finally:
        # 用户要求：安装包下载/安装完一并删除；成功失败都要清干净
        try:
            if tmp_dir and os.path.isdir(tmp_dir):
                shutil.rmtree(tmp_dir, ignore_errors=True)
            rep.add("已清理临时下载目录（安装包残留=%s）" %
                    bool(installer and os.path.exists(installer)))
        except Exception as e:
            rep.add("清理临时目录失败：%s" % e)
        rep.save()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--desktop-icon", default="0", choices=["0", "1"])
    ap.add_argument("--url", default="", help="调试：直接指定 CDN 直链")
    ap.add_argument("--skip-install", action="store_true",
                    help="调试：只下载不安装")
    ap.add_argument("--auto-close", action="store_true",
                    help="调试：完成后自动关闭进度窗口")
    args = ap.parse_args()

    ui = ProgressWindow(auto_close=args.auto_close)
    if ui.enabled:
        t = threading.Thread(target=worker, args=(args, ui), daemon=True)
        t.start()
        ui.run()
    else:
        worker(args, ui)
    return 0     # 恒为 0：绝不阻断主安装


if __name__ == "__main__":
    sys.exit(main())
