# -*- coding: utf-8 -*-
r"""YOLO 智能检测平台 · 增量更新助手（安装器专用，不面向用户直接运行）
================================================================================
【它是干什么的】
增量包（YOLO-Detection-Update.exe）在小版本升级时只覆盖「前端文件 + 后端 .pyd」，
不碰 runtime（6.6GB 环境）、不碰 data（数据库/账号/上传文件）、不重新注册卸载器。
但光覆盖文件不够，还要解决三件事，本脚本就是干这三件事的：

  1. 安装【前】：问后端「现在有没有任务在跑」。有（训练/检测/视频流/标注合成）
     → 拦下安装，让用户等任务结束；没有 → 放行。
  2. 安装【中】：安装器把新 .pyd 覆盖到 app/backend。此时后端还在跑、文件被占用，
     Windows 下覆盖会失败甚至把后端搞崩。所以覆盖前要停服务——而且直接复用
     launcher_portable.do_stop()（「停止.bat」用的官方停法）：停后端 + 停随包库
     + 删实例记录，让下次手动启动一次到位。
  3. 安装【后】：不自动重启，完成页提示用户自己点快捷方式启动（这样日志控制台
     正常显示，也不会出现空黑框）。

【退出码约定】（安装器 Inno 靠退出码决定继续/中止）
    0  = 可以继续 / 操作成功
   10  = 忙：有任务在跑，必须中止安装（最常见）
   11  = 环境校验失败：安装目录不对、缺关键文件，中止
   20  = 其他错误：探测不到忙状态、停/启后端失败，中止（保守处理）

【调用方式】（由安装器用客户机的 runtime\python.exe 执行）
    python update_helper.py --check-busy --root "{app}"      # 装前查忙，安装器用
    python update_helper.py --stop-only   --root "{app}"      # 覆盖前停服务，安装器用
    python update_helper.py --restart     --root "{app}"      # 保留未删，安装器已不再调

【和后端怎么通信】
忙状态走 HTTP：GET http://127.0.0.1:<web_port>/api/system/busy?token=<会话密钥>
web_port 从 data/instance.json 读；会话密钥从 data/session_secret.txt 读。
这两个文件都在客户机安装目录里，外部机器拿不到，配合接口本机的 token 校验，
相当于一道「只有本机安装程序才能问」的门。

【为什么重启不用 launcher_portable.py 的 start_backend()】
launcher 是常驻进程，它用管道(PIPE)+泵线程实时读后端输出，父进程必须一直活着。
本脚本是短命进程，调完就退；若用 PIPE，父进程退出会把管道读端关掉，后端往
stdout 写东西时会 BrokenPipe 崩掉。所以这里用 DETACHED_PROCESS + 输出重定向到
日志文件的方式启动，父进程退出后后端完全独立运行。

【黑窗口问题与三步修复】
现象：用户开着启动器窗口时跑增量包，更新器停掉后端后，启动器主循环发现「后端没了」，
      误判成崩溃 → 返回错误码 1 → 启动.bat 打印 [START FAIL] 并 pause，窗口卡在屏幕上。
      其实后端是被更新器正常停的，这是误报。上一版只靠「握手标记」，但已经打开的老窗口
      内存里跑的还是旧代码，不认标记，所以窗口还是会停住。
三步修复（顺序很重要）：
  第一步·先记窗口：停服务【之前】通过单实例锁端口 47831 找到启动器进程，再顺着它的
      父进程找到承载它的 cmd 控制台窗口，把两个 PID 先记下来。必须现在记，因为停服务会
      杀后端、删实例记录，事后再找就找不到了。
  第二步·写握手标记并停服务：先写 data/update_stop.flag，再调官方 do_stop()。
      升级后的新启动器看到标记就知道「更新器接管了」，会正常退出；老启动器看不懂标记，
      但马上就会被第三步处理掉。
  第三步·收尾关窗口：等几秒给新启动器优雅退出的机会。如果 cmd 窗口还在（老启动器
      已经走到 pause），直接按刚才记下的 PID 结束整棵进程树。最后清掉没被消费的标记。
  标记带时间戳，超过 10 分钟视为过期自动忽略，防止上次残留误伤下次正常启动。

【重要边界】
- 停服务走官方 do_stop()，它只对 db_mode=bundled 的本包库发 SHUTDOWN（优雅关闭，
  不丢数据），绝不碰客户机系统上的 3306 正式 MySQL。删实例记录是为了下次启动干净。
- 关窗口只结束「命令行确认是本程序启动器」的子进程及其 cmd 父窗口；47831 被别的软件
  占用时绝不动手，避免误杀客户机上其它程序。
- check-busy / do_stop 只碰本机安装目录内的进程与文件；忙/失败信息落盘便于排查。
- 所有诊断信息都写 data/update_restart.log，方便装完出问题时排查。
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# ---------------------------------------------------------------------------
# 区块：路径与常量
# 安装根目录一律由 --root 参数传入（安装器的 {app}），绝不靠本文件的 __file__ 定位。
# 原因：Inno 用 dontcopy 把本脚本解压到 {tmp} 再执行，__file__ 指向临时目录，
# 用它定位安装目录必然错。
# ---------------------------------------------------------------------------
CREATE_NO_WINDOW = 0x08000000       # 隐藏子进程控制台窗口，不打扰用户
DETACHED_PROCESS = 0x00000008       # 脱离父进程控制台：安装器退出后后端照常运行
DETACHED_NEW_GROUP = 0x00000200     # CREATE_NEW_PROCESS_GROUP，配合脱离用

DATA_DIR_NAME = "data"
INSTANCE_FILE = "instance.json"     # 后端启动器写的实例记录：port / pid 都在这里
SECRET_FILE = "session_secret.txt"  # 后端会话密钥，也是 busy 接口的 token
CHECK_LOG = "update_check.json"     # check-busy 的结果写这里给 Inno 读
RESTART_LOG = "update_restart.log"  # restart 全过程日志，排查用
STOP_FLAG = "update_stop.flag"      # 握手标记：告诉新版启动器「后端退出是更新导致，正常退出」
LOCK_PORT = 47831                   # 启动器单实例锁端口，反查旧启动器窗口进程用
CHECK_TIMEOUT_SEC = 3               # busy 接口 HTTP 超时，秒；短一点避免安装器卡住
STOP_WAIT_SEC = 12                  # 停后端后等端口释放的最长秒数
START_WAIT_SEC = 120                # 重启后等后端端口就绪的最长秒数
GRACEFUL_EXIT_WAIT_SEC = 3          # 停完后给启动器自己退出的时间；超时才强制关窗口
PROCESS_TREE_MAX_DEPTH = 10         # 查父进程链最多往上找几层，防止异常链路死循环


def _log_file(root):
    """日志文件路径；data/ 不存在时先建。所有诊断信息落盘，不依赖控制台。"""
    d = os.path.join(root, DATA_DIR_NAME)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, RESTART_LOG)


def log(root, msg):
    """写一行带时间戳的日志，同时打印到 stdout（安装器可能捕获）。"""
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        with open(_log_file(root), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def write_check_result(root, payload):
    """把 check-busy 的结构化结果写到 data/update_check.json。
    Inno 的 Exec 拿不到子进程 stdout，只能靠这个文件读回「忙的是哪个任务」，
    从而在中断弹窗里告诉用户具体原因。"""
    path = os.path.join(root, DATA_DIR_NAME, CHECK_LOG)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
    except OSError:
        pass


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def port_in_use(port, timeout=0.25):
    """端口是否被占用。连得上 127.0.0.1:port 即视为有人监听。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        r = s.connect_ex(("127.0.0.1", int(port)))
        s.close()
        return r == 0
    except Exception:
        return False


def _taskkill_pid(pid, tree=True):
    """按 PID 结束进程；tree=True 连子进程一起结束。

    后端/启动器用树杀，确保被它拉起的子进程不残留；cmd 控制台窗口只杀它自己，
    不带 /T——万一用户是从同一个 cmd 里手动跑的安装包，带 /T 会把安装器也捅掉。
    """
    if not pid:
        return
    args = ["taskkill", "/PID", str(int(pid))]
    if tree:
        args.append("/T")
    args.append("/F")
    try:
        subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=CREATE_NO_WINDOW, timeout=15)
    except Exception:
        pass


def load_launcher(root):
    """导入同目录的 launcher_portable.py，复用它已验证的配置解析/环境构造逻辑。
    这样 config.env 的解析口径（引号、行内注释、编码兜底）与正常启动完全一致，
    避免两处实现升级后出现分歧。导入失败返回 None，调用方走内置兜底。"""
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        import launcher_portable as lp
        return lp
    except Exception:
        return None


def write_stop_flag(root):
    """写握手标记 data/update_stop.flag，内容是当前时间戳（epoch 秒）。
    新版启动器主循环发现后端退出时，若读到此标记且时间新鲜，就当「更新器正常停机」
    处理——打印正常退出、不再判失败也不 pause，窗口自行关闭。
    写失败不影响更新主流程（只是丢了一层兜底），所以异常一律吞掉只记日志。"""
    path = os.path.join(root, DATA_DIR_NAME, STOP_FLAG)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="ascii") as f:
            f.write(str(int(time.time())))
        log(root, "已写更新停机标记 %s（新版启动器将据此正常退出）" % STOP_FLAG)
    except OSError as e:
        log(root, "写停机标记失败（%s），不影响更新，旧窗口关闭靠进程树兜底" % e)


def _pid_alive(pid):
    """判断 PID 是否还活着。只查进程是否存在，不看端口——因为老启动器可能已经
    走到 pause，Python 进程退了但 cmd 窗口还在，这时端口早就释放了。"""
    if not pid:
        return False
    try:
        r = subprocess.run(["tasklist", "/FI", "PID eq %d" % int(pid), "/NH"],
                           capture_output=True, text=True, errors="replace",
                           creationflags=CREATE_NO_WINDOW, timeout=8)
        return str(int(pid)) in (r.stdout or "")
    except Exception:
        return False


def _console_ancestor_pid(pid):
    """从启动器进程往上找它的 cmd.exe 父进程，也就是用户屏幕上那个黑窗口。

    为什么要找父进程：旧启动器失败后，Python 进程会退出，但 cmd.exe 还停在
    `Press any key to continue . . .`。只杀 Python 没用，必须杀 cmd 这一层。
    已经确认子节点是本程序的 launcher_portable.py，所以它的 cmd 父窗口一定是本程序的，
    不会因为命令行里没写完整路径就误杀别的窗口。查不到返回 None，不抛异常。
    """
    if not pid:
        return None
    ps = (
        "$ErrorActionPreference='SilentlyContinue'; $cur=%d; "
        "for($i=0;$i -lt %d;$i++){"
        "$o=Get-CimInstance Win32_Process -Filter \"ProcessId=$cur\"; "
        "if(-not $o){break}; "
        "if($o.Name -ieq 'cmd.exe'){Write-Output $o.ProcessId; break}; "
        "$cur=$o.ParentProcessId; "
        "if(-not $cur){break}"
        "}"
    ) % (int(pid), PROCESS_TREE_MAX_DEPTH)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, errors="replace",
                           creationflags=CREATE_NO_WINDOW, timeout=10)
        lines = [x.strip() for x in (r.stdout or "").splitlines() if x.strip().isdigit()]
        if lines:
            return int(lines[-1])
    except Exception:
        pass
    return None


def capture_launcher_window(root):
    """停服务【之前】先记住启动器进程和它的 cmd 父窗口 PID。

    这一步必须在 do_stop() 之前做：停服务会杀后端、删 instance.json，
    事后单实例锁端口虽然还在（启动器还活着），但一旦启动器失败退出，连端口都没了，
    就再也找不到那个停在 pause 的 cmd 窗口。
    返回 (launcher_pid, console_pid)，找不到就是 (None, None)。
    """
    launcher_pid = _pid_listening_on(LOCK_PORT)
    if not launcher_pid:
        log(root, "锁端口 %s 无监听进程（没有开着的启动器窗口），无需记窗口 PID" % LOCK_PORT)
        return (None, None)
    if not _is_our_launcher(launcher_pid):
        # 47831 被别的软件占了：绝不动手，避免误杀客户机其它程序。
        log(root, "锁端口 %s 被 PID %s 占用，但命令行不是本程序启动器，放弃结束（防误杀）"
            % (LOCK_PORT, launcher_pid))
        return (None, None)
    console_pid = _console_ancestor_pid(launcher_pid)
    if console_pid:
        log(root, "已记下启动器 PID %s 和它的控制台窗口 PID %s" % (launcher_pid, console_pid))
    else:
        log(root, "已记下启动器 PID %s，但没找到 cmd 父窗口（可能不是从 bat 启动）" % launcher_pid)
    return (launcher_pid, console_pid)


def close_launcher_window(root, launcher_pid, console_pid):
    """停服务后收尾：还在的旧窗口直接关掉，避免用户还得按任意键。

    pause 是 cmd 父窗口在等按键，所以两个都要看：启动器进程还在就先关它这一棵，
    cmd 窗口还在再单独关掉 cmd。两种都不在，说明新版启动器已经靠握手标记优雅退出。
    返回被结束掉的 PID 列表（方便测试和日志）。
    """
    closed = []
    # 先杀启动器这一棵（它的子进程只可能是我们自己的后端），再单独关 cmd 窗口。
    # cmd 不带 /T：就算用户碰巧从同一个 cmd 里启动了安装包，也不会把安装器一起结束。
    if launcher_pid and _pid_alive(launcher_pid):
        log(root, "启动器进程 PID %s 仍在，先结束它这一棵进程树" % launcher_pid)
        _taskkill_pid(launcher_pid, tree=True)
        closed.append(launcher_pid)
    if console_pid and _pid_alive(console_pid):
        log(root, "旧启动器窗口 PID %s 仍在，单独关掉它，避免停在 pause" % console_pid)
        _taskkill_pid(console_pid, tree=False)
        closed.append(console_pid)
    if not closed:
        log(root, "启动器窗口已经自行退出，无需强制关闭")
    return closed


def clear_stop_flag(root):
    """清掉没被启动器消费掉的握手标记。

    新版启动器正常退出时会自己删；老启动器被强制关掉时不会删，这里统一兜底，
    免得下次用户手动启动时读到上次残留标记，把真故障误当成正常停机。
    """
    path = os.path.join(root, DATA_DIR_NAME, STOP_FLAG)
    try:
        if os.path.isfile(path):
            os.remove(path)
            log(root, "已清理未消费的停机标记 %s" % STOP_FLAG)
    except OSError as e:
        log(root, "清理停机标记失败（%s），不影响更新" % e)


def close_old_launcher(root):
    """兼容旧调用：立刻记住并关掉当前启动器窗口。

    新的 stop_backend() 已经改成「先记 PID → 停服务 → 等优雅退出 → 再关剩余窗口」
    四步，不再直接调用本函数；保留它只是为了兼容可能存在的外部测试脚本。
    """
    launcher_pid, console_pid = capture_launcher_window(root)
    return close_launcher_window(root, launcher_pid, console_pid)


def _pid_listening_on(port):
    """反查本机哪个 PID 在监听指定 TCP 端口。跨平台兜底：先试 psutil，
    没有就用 Windows 自带的 netstat -ano 解析 LISTENING 行。取不到返回 None。"""
    try:
        import psutil  # noqa: W0611 - 有就用，没有走 netstat
        for conn in psutil.net_connections(kind="tcp"):
            if conn.status == psutil.CONN_LISTEN and conn.laddr and \
                    conn.laddr.port == int(port) and conn.pid:
                return int(conn.pid)
    except Exception:
        pass
    try:
        r = subprocess.run(["netstat", "-ano", "-p", "TCP"],
                           capture_output=True, text=True, errors="replace",
                           creationflags=CREATE_NO_WINDOW, timeout=10)
        for line in (r.stdout or "").splitlines():
            parts = line.split()
            # LISTENING 行形如：TCP  0.0.0.0:47831  0.0.0.0:0  LISTENING  1234
            if len(parts) >= 5 and parts[-2].upper() == "LISTENING" and \
                    parts[1].endswith(":%d" % int(port)) and parts[-1].isdigit():
                return int(parts[-1])
    except Exception:
        pass
    return None


def _is_our_launcher(pid):
    """核对某 PID 的命令行确实含 launcher_portable.py，避免误杀占用 47831 的其它程序。
    用 PowerShell 查（客户机必有）；查不到/不确定一律返回 False（保守不杀）。"""
    try:
        ps = ("(Get-CimInstance Win32_Process -Filter \"ProcessId=%d\").CommandLine" % int(pid))
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, errors="replace",
                           creationflags=CREATE_NO_WINDOW, timeout=10)
        cmd = r.stdout or ""
        return "launcher_portable.py" in cmd
    except Exception:
        return False


def get_instance(root):
    """读 data/instance.json，取 web_port / db_port / backend_pid。
    文件不存在或坏了返回空字典——意味着后端从没成功启动过。"""
    path = os.path.join(root, DATA_DIR_NAME, INSTANCE_FILE)
    try:
        return read_json(path)
    except (OSError, ValueError):
        return {}


def get_secret(root):
    """读 data/session_secret.txt，作为 busy 接口的 token。"""
    path = os.path.join(root, DATA_DIR_NAME, SECRET_FILE)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# 区块：--check-busy 安装前探测
# 流程：读实例端口 → 端口没监听(后端没跑)=空闲放行 → 监听中则带 token 问 busy 接口
#      → busy=true 返回 10 拦安装；接口异常返回 20 保守拦安装。
# ---------------------------------------------------------------------------
def check_busy(root):
    info = get_instance(root)
    web_port = info.get("web_port")
    result = {"exit": 0, "busy": False, "busy_tasks": [], "msg": ""}

    # 后端没在跑：没有进程占用 .pyd，也不可能有训练/检测任务，直接放行。
    if not web_port or not port_in_use(web_port):
        result["msg"] = "后端未运行，视为空闲，可安全更新"
        write_check_result(root, result)
        log(root, result["msg"])
        return 0

    token = get_secret(root)
    if not token:
        # 端口在监听却读不到 token：多半是实例异常，保守中止。
        result["exit"] = 20
        result["msg"] = "检测到后端在运行，但读不到会话密钥，无法确认是否忙，已中止更新"
        write_check_result(root, result)
        log(root, result["msg"])
        return 20

    url = "http://127.0.0.1:%s/api/system/busy?token=%s" % (
        web_port, urllib.parse.quote(token, safe=""))
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "yolo-updater/1.0"})
        with urllib.request.urlopen(req, timeout=CHECK_TIMEOUT_SEC) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # 403 通常是后端版本较旧、还没有这个接口（token 校验或路由不存在）。
        # 老后端 => 按「无法确认」保守中止，提示先把平台升到支持检测的版本。
        result["exit"] = 20
        result["msg"] = "忙状态接口返回 HTTP %s，无法确认任务状态，已中止更新" % e.code
        write_check_result(root, result)
        log(root, result["msg"] + " url=" + url)
        return 20
    except Exception as e:
        result["exit"] = 20
        result["msg"] = "无法连接忙状态接口，已中止更新（%s）" % type(e).__name__
        write_check_result(root, result)
        log(root, result["msg"] + " url=" + url)
        return 20

    if not body.get("ok"):
        result["exit"] = 20
        result["msg"] = "忙状态接口校验失败：%s" % (body.get("msg") or "未知原因")
    elif body.get("busy"):
        tasks = body.get("busy_tasks") or []
        result["exit"] = 10
        result["busy"] = True
        result["busy_tasks"] = tasks
        result["msg"] = "后端还有任务在跑（%s），请先等任务结束再更新" % "、".join(tasks)
    else:
        result["msg"] = "后端空闲，可安全更新"
    write_check_result(root, result)
    log(root, result["msg"])
    return result["exit"]


# ---------------------------------------------------------------------------
# 区块：--stop-only 覆盖前停服务，直接走「官方停法」
# 调用 launcher_portable.do_stop()（就是「停止.bat」用的那个函数），一次做三件事：
#   ① 停后端进程  ② 对随包库发 SHUTDOWN（bundled 才停，绝不碰系统 3306）
#   ③ 删除 data/instance.json
# 第 ③ 步很关键：记录删掉后，下次用户点快捷方式启动时，启动器读不到残留实例，
# 就直接走干净的全启动，不会再经历「先停库、再启库」那一趟折腾。
# 拿不到 launcher 模块时才退回内置兜底（只杀后端），至少保证 .pyd 文件锁能释放。
# ---------------------------------------------------------------------------
def _stop_backend_fallback(root):
    """拿不到 launcher 模块时的兜底：只杀后端，确保 .pyd 文件锁能释放。

    数据库由 launcher_portable.do_stop() 优雅 SHUTDOWN，兜底路径不碰数据库，
    免得在极端情况下误伤客户机上的其它 MySQL。返回 0 表示尽到最大努力。
    """
    info = get_instance(root)
    pid = info.get("backend_pid")
    web_port = info.get("web_port")
    log(root, "内置兜底：停止后端进程 pid=%s（数据库未处理）" % pid)
    _taskkill_pid(pid)
    if web_port:
        deadline = time.time() + STOP_WAIT_SEC
        while time.time() < deadline and port_in_use(web_port):
            time.sleep(0.4)
        if port_in_use(web_port):
            log(root, "警告：后端端口 %s 仍被占用，可能是别的进程，继续更新" % web_port)
        else:
            log(root, "后端已停止，端口 %s 已释放" % web_port)
    return 0


def stop_backend(root):
    data_dir = os.path.join(root, DATA_DIR_NAME)
    instance_file = os.path.join(data_dir, INSTANCE_FILE)

    # 黑窗口根治四步，顺序不能乱：
    #   ① 停服务前先记下启动器进程和它的 cmd 父窗口 PID（事后就找不到了）；
    #   ② 写握手标记，让新版启动器有机会识别「正常更新停机」并自己退出；
    #   ③ 调官方 do_stop() 停后端+随包库+删实例记录，腾出 .pyd 文件锁；
    #   ④ 给几秒优雅退出时间，仍没关的旧窗口直接按刚才记的 PID 关掉，最后清标记。
    # 旧版只在停服务前简单杀一次启动器进程，cmd 父窗口没关，所以用户还是得按任意键。
    launcher_pid, console_pid = capture_launcher_window(root)
    write_stop_flag(root)

    result = 0
    lp = load_launcher(root)
    if lp is not None and hasattr(lp, "do_stop"):
        log(root, "调用官方停法 launcher_portable.do_stop()（停后端+随包库+删实例记录）")
        try:
            lp.do_stop(data_dir, instance_file)
            log(root, "官方停法执行完毕，实例记录已清理")
        except Exception as e:
            # 官方停法出错不放弃：继续走内置兜底，尽量把后端停掉让文件覆盖能进行。
            log(root, "官方停法出错（%s: %s），改用内置兜底只停后端"
                % (type(e).__name__, e))
            result = _stop_backend_fallback(root)
    else:
        result = _stop_backend_fallback(root)

    # 等新版启动器读标记后自己退出；老启动器不认标记，等满时间就强制关窗口。
    if launcher_pid or console_pid:
        deadline = time.time() + GRACEFUL_EXIT_WAIT_SEC
        while time.time() < deadline:
            if not _pid_alive(launcher_pid) and not _pid_alive(console_pid):
                log(root, "启动器已自行退出，无需强制关闭窗口")
                break
            time.sleep(0.4)

    close_launcher_window(root, launcher_pid, console_pid)
    clear_stop_flag(root)
    return result


# ---------------------------------------------------------------------------
# 区块：--restart 覆盖完成后直接重启后端
# 场景 A（instance.json 存在、后端刚被停）：复用原 db_port/web_port/secret，
#        用 DETACHED + 日志重定向把后端拉起来，再更新 instance.json 的 backend_pid。
# 场景 B（instance.json 不存在，后端从没跑过）：直接脱离启动 launcher_portable.py，
#        让它走完整初始化流程。两种都用 DETACHED，安装器退出后进程独立存活。
# ---------------------------------------------------------------------------
def _build_env_from_launcher(lp, root, cfg, db_port, web_port, secret, db_password):
    """复用 launcher 的 build_env（PATH/YOLO_* 环境变量注入），保证与正常启动一致。"""
    return lp.build_env(cfg, db_port, web_port, secret, db_password)


def _build_env_fallback(root, db_port, web_port, secret, db_password):
    """launcher 导入失败时的最小兜底环境。只覆盖后端真正需要的几个变量。"""
    env = os.environ.copy()
    for k in ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE",
              "CONDA_PREFIX", "CONDA_DEFAULT_ENV", "CONDA_PYTHON_EXE"):
        env.pop(k, None)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
              "http_proxy", "https_proxy", "all_proxy"):
        env.pop(k, None)
    env["YOLO_DB_HOST"] = "127.0.0.1"
    env["YOLO_DB_PORT"] = str(db_port)
    env["YOLO_DB_USER"] = "root"
    env["YOLO_DB_PASSWORD"] = db_password or ""
    env["YOLO_DB_NAME"] = "yolo_console"
    env["YOLO_PORT"] = str(web_port)
    env["YOLO_SECRET"] = secret
    # 不再传 YOLO_ADMIN_PHONE（2026-12-16）：出厂无默认账号，超管由前端初始化页创建。
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _db_password(root, cfg, bundled):
    """数据库密码：bundled 模式读 data/db_credential.txt，external 用配置里的。"""
    if not bundled:
        return cfg.get("DB_PASSWORD", "")
    path = os.path.join(root, DATA_DIR_NAME, "db_credential.txt")
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _spawn_detached(argv, cwd, env, log_path):
    """以脱离进程方式启动，stdout/stderr 追加到日志文件（不用 PIPE！）。
    返回子进程 PID。DETACHED + 新进程组保证安装器退出后它独立存活。"""
    flags = DETACHED_PROCESS | DETACHED_NEW_GROUP | CREATE_NO_WINDOW
    with open(log_path, "a", encoding="utf-8", errors="replace") as out:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=out,
                                stderr=subprocess.STDOUT, creationflags=flags,
                                close_fds=True)
    return proc.pid


def restart_backend(root):
    info = get_instance(root)
    runtime_py = os.path.join(root, "runtime", "python.exe")
    backend_dir = os.path.join(root, "app", "backend")
    entry = os.path.join(backend_dir, "entry.pyc")
    console_log = os.path.join(root, DATA_DIR_NAME, "backend_console.log")

    if not os.path.isfile(runtime_py):
        log(root, "失败：找不到 runtime\\python.exe")
        return 20
    if not os.path.isfile(entry):
        log(root, "失败：找不到 app\\backend\\entry.pyc")
        return 20

    lp = load_launcher(root)

    # 场景 B：没有实例记录 → 后端从没起来过，交给 launcher 走完整启动。
    if not info.get("web_port"):
        log(root, "无实例记录，改由 launcher_portable.py 完整启动")
        try:
            pid = _spawn_detached([runtime_py, "launcher_portable.py"], root,
                                  os.environ.copy(), console_log)
            log(root, "已拉起启动器 pid=%s" % pid)
            return 0
        except Exception as e:
            log(root, "启动器拉起失败：%s" % e)
            return 20

    # 场景 A：复用原端口/密钥重启后端。
    web_port = info["web_port"]
    db_port = info.get("db_port")
    db_mode = info.get("db_mode", "bundled")
    secret = get_secret(root)
    if not db_port:
        # 没有 db_port：无法安全重建后端环境，退回让 launcher 自己探库。
        log(root, "实例记录缺 db_port，改由 launcher_portable.py 处理")
        try:
            pid = _spawn_detached([runtime_py, "launcher_portable.py"], root,
                                  os.environ.copy(), console_log)
            return 0
        except Exception as e:
            log(root, "启动器拉起失败：%s" % e)
            return 20
    if not secret:
        log(root, "失败：读不到会话密钥 session_secret.txt")
        return 20

    try:
        cfg = lp.load_config() if lp else {}
        bundled = (cfg.get("DB_MODE", "bundled") == "bundled")
        pwd = _db_password(root, cfg, bundled)
        if lp:
            env = _build_env_from_launcher(lp, root, cfg, db_port, web_port, secret, pwd)
        else:
            env = _build_env_fallback(root, db_port, web_port, secret, pwd)
    except Exception as e:
        log(root, "构造后端环境失败：%s，改用兜底环境" % e)
        env = _build_env_fallback(root, db_port, web_port, secret, "")

    try:
        pid = _spawn_detached([runtime_py, "entry.pyc"], backend_dir, env, console_log)
    except Exception as e:
        log(root, "后端拉起失败：%s" % e)
        return 20
    log(root, "后端已拉起 pid=%s，端口 %s（数据库端口 %s 未改动）"
        % (pid, web_port, db_port))

    # 更新 instance.json 的 backend_pid，保留其余字段（尤其 db_port/web_port）。
    info["backend_pid"] = pid
    try:
        with open(os.path.join(root, DATA_DIR_NAME, INSTANCE_FILE), "w",
                  encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False, indent=2)
    except OSError as e:
        log(root, "警告：更新 instance.json 失败：%s" % e)

    # 等端口就绪，确认真的起来了（失败不回滚文件，只报错让人查日志）。
    deadline = time.time() + START_WAIT_SEC
    while time.time() < deadline and not port_in_use(web_port):
        time.sleep(0.5)
    if port_in_use(web_port):
        log(root, "后端端口 %s 已就绪，更新完成" % web_port)
        return 0
    log(root, "警告：等待 %ss 后端口 %s 仍未就绪，请查 %s"
        % (START_WAIT_SEC, web_port, console_log))
    return 20


# ---------------------------------------------------------------------------
# 区块：命令行入口
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="YOLO 增量更新助手（安装器专用）")
    ap.add_argument("--root", required=True, help="安装根目录（Inno 传 {app}）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check-busy", action="store_true", help="安装前探测忙状态")
    g.add_argument("--stop-only", action="store_true", help="覆盖前停服务（官方停法：停后端+随包库+删记录）")
    g.add_argument("--restart", action="store_true", help="覆盖后直接重启后端")
    args = ap.parse_args()

    root = os.path.abspath(args.root)
    # 环境校验：至少要有 data/ 和 app/backend，否则不像一个已装好的实例。
    if not os.path.isdir(os.path.join(root, DATA_DIR_NAME)) or \
            not os.path.isdir(os.path.join(root, "app", "backend")):
        msg = "安装目录不合法（缺 data 或 app/backend）：%s" % root
        print(msg, flush=True)
        write_check_result(root, {"exit": 11, "busy": False, "busy_tasks": [], "msg": msg})
        return 11

    if args.check_busy:
        return check_busy(root)
    if args.stop_only:
        return stop_backend(root)
    if args.restart:
        return restart_backend(root)
    return 20


if __name__ == "__main__":
    sys.exit(main())
