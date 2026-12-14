# -*- coding: utf-8 -*-
"""
卸载前清理（由 Inno Setup 卸载器在删除文件之前调用，也可手动运行）。

    runtime\\python.exe uninstall_cleanup.py                  # 保留数据库
    runtime\\python.exe uninstall_cleanup.py --purge           # 连数据库一起删
    runtime\\python.exe uninstall_cleanup.py --root <目录> --purge
    runtime\\python.exe uninstall_cleanup.py --root <目录> --purge --all-tags
    runtime\\python.exe uninstall_cleanup.py --root <目录> --uninstall-navicat

为什么需要它：Inno Setup 的卸载清单只记录「安装时复制进去的文件」。
程序运行期生成的 __pycache__、日志、便携 MySQL 的 datadir、数据库密码、
会话密钥，以及中文路径方案下 C:\\ProgramData\\YOLO-Detection 里的 junction
都不在清单里；只要这些文件还在，app/ data/ runtime/ 三个目录就不会被删，
卸载后会留下一个看起来「没卸干净」的空壳。

退出码（给卸载器判断用）：
  0 = 清理正常；
  2 = 便携数据库没停干净，可能有文件残留，卸载器会在完成页弹告警。
      只写日志不够——日志在系统临时目录，用户根本不会去看。

安全边界：
  * 只处理 --root（默认本脚本所在目录）之内的运行期文件；
  * 停便携 MySQL 只用保存的凭据对 >=3307 的本包端口发 SQL SHUTDOWN，
    绝不按 PID 强杀 mysqld，绝不触碰 3306 等系统端口；
    停不下来时放宽端口范围重试一次，仍然只用凭据软停，不强杀；
  * 停后端优先用 instance.json 的 PID；万一该文件还没落盘（启动器是
    「先起后端再写文件」），按命令行特征兜底找本包后端，认不全就不动；
  * ProgramData 下默认只删本安装路径对应的 md5 目录，或 junction 目标
    已消失的孤儿目录，避免误伤同机其它安装实例；--all-tags 才全删。
"""

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

CREATE_NO_WINDOW = 0x08000000
REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
_LOG = os.path.join(tempfile.gettempdir(), "yolo_uninstall_cleanup.log")

# 退出码约定：0=正常；2=服务没停干净（数据库端口还活着）。
# 卸载器的 Pascal 代码靠这个码决定要不要在「卸载完成」页弹告警，
# 不能只写日志——日志在系统临时目录里，用户根本不会去看。
EXIT_STOP_FAILED = 2

# 停库重试参数。第一轮只扫 instance.json 记的端口和默认起始端口往后 10 个；
# 失败后再把扫描范围放宽到 30 个端口（客户改过 DB_PORT_START 也能覆盖到），
# 仍然只用保存的 root 密码发 SQL SHUTDOWN，绝不按 PID 强杀 mysqld。
RETRY_PORT_SPAN = 30
WAIT_FIRST_SEC = 12
WAIT_RETRY_SEC = 10


def log(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    try:
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    print(line, flush=True)


def parse_args(argv):
    root = os.path.dirname(os.path.abspath(__file__))
    purge = "--purge" in argv
    all_tags = "--all-tags" in argv
    want_navicat = "--uninstall-navicat" in argv
    if "--root" in argv:
        i = argv.index("--root")
        if i + 1 < len(argv):
            root = os.path.abspath(argv[i + 1])
    return root, purge, all_tags, want_navicat


def port_in_use(port, timeout=0.25):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex(("127.0.0.1", int(port))) == 0


def read_text(path):
    """读文本：UTF-8 优先，失败退 GBK（客户可能用老记事本改过 config.env）。"""
    for enc in ("utf-8-sig", "gbk"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read().strip()
        except (OSError, UnicodeError):
            continue
    return ""


def read_instance(data_dir):
    try:
        with open(os.path.join(data_dir, "instance.json"), "r",
                  encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def config_port_start(root):
    """从 config.env 取便携库起始端口，取不到按 3307。

    与 launcher_portable.load_config 保持同一套取值口径：剥成对引号 + 剥行内注释，
    否则客户写成 `DB_PORT_START=3308  # 改过` 时这里会回落到 3307，
    导致卸载时对错误的端口发 SHUTDOWN，残留 mysqld 进程。
    """
    for line in read_text(os.path.join(root, "config.env")).splitlines():
        line = line.strip()
        if not line.upper().startswith("DB_PORT_START=") or line.startswith("#"):
            continue
        val = line.split("=", 1)[1].strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        else:
            for i, ch in enumerate(val):
                if ch == "#" and i > 0 and val[i - 1] in " \t":
                    val = val[:i].rstrip()
                    break
        try:
            return int(val)
        except ValueError:
            pass
    return 3307


def pid_is_python(pid):
    """taskkill 前先核对进程名，避免 PID 复用误伤无关进程。"""
    try:
        r = subprocess.run(["tasklist", "/FI", "PID eq %d" % int(pid),
                            "/FO", "CSV", "/NH"],
                           capture_output=True, text=True, errors="replace",
                           timeout=8, creationflags=CREATE_NO_WINDOW)
        out = (r.stdout or "").lower()
        return str(int(pid)) in out and "python.exe" in out
    except Exception:
        return False


def shutdown_mysql(port, password):
    """只发 SQL SHUTDOWN；密码不对会自然失败，不会伤到别的实例。"""
    try:
        import pymysql
        conn = pymysql.connect(host="127.0.0.1", port=int(port), user="root",
                               password=password, connect_timeout=2)
        try:
            with conn.cursor() as cur:
                cur.execute("SHUTDOWN")
        finally:
            try:
                conn.close()
            except Exception:
                pass
        log("已向 %d 发送 SHUTDOWN" % port)
        return True
    except Exception as e:
        log("端口 %d 未响应本包凭据（可能不是本实例）：%s" % (port, e))
        return False


def find_backend_pids(root):
    """⑤ 时序兜底：instance.json 没写成功时，按命令行特征找本包后端进程。

    启动器的顺序是「先起后端、再写 instance.json」。中间有零点几秒窗口，
    恰好这时候强关窗口或卸载，文件里就没有 backend_pid，清理脚本会跳过停后端。
    这里用 PowerShell 把 python.exe 的命令行全拉出来，只有命令行里同时出现
    本包的 runtime\\python.exe 和 entry.pyc 才认，匹配不到就返回空列表——
    绝不会凭「进程名叫 python」就乱杀别人的程序。

    注意：后端是用 cwd=app\\backend 启动的，命令行里只有 "entry.pyc" 这个相对
    文件名，并不包含后端目录本身，所以匹配本包内嵌 python 的完整路径才准。
    """
    runtime_py = os.path.normcase(os.path.abspath(
        os.path.join(root, "runtime", "python.exe")))
    # 外层用 PowerShell 单引号包筛选条件，里面的 "python.exe" 双引号才是字面量；
    # 输出用 tab 分隔 PID 和命令行，Python 这边按 \t 拆，命令行里有空格也不怕。
    ps = ("Get-CimInstance Win32_Process -Filter 'Name=\"python.exe\"' | "
          "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, errors="replace", timeout=12,
            creationflags=CREATE_NO_WINDOW)
    except Exception as e:
        log("扫描后端进程失败（跳过命令行兜底）：%s" % e)
        return []
    pids = []
    for line in (r.stdout or "").splitlines():
        if "\t" not in line:
            continue
        pid_s, cmd = line.split("\t", 1)
        cmd_norm = os.path.normcase(cmd)
        if runtime_py not in cmd_norm or "entry.pyc" not in cmd_norm:
            continue
        try:
            pids.append(int(pid_s.strip()))
        except ValueError:
            pass
    if pids:
        log("命令行兜底找到本包后端 PID：%s" % pids)
    return pids


def candidate_mysql_ports(root, info, span):
    """收集本包可能用到的数据库端口，只保留当前真在监听的。

    取值口径：instance.json 里记录的实际端口优先，再补 config.env 起始端口
    往后 span 个。只对 3307 及以上的端口动手，3306 等系统端口永远不碰。
    """
    ports = []
    if info.get("db_mode") == "bundled" and info.get("db_port"):
        try:
            ports.append(int(info["db_port"]))
        except (TypeError, ValueError):
            pass
    start = max(3307, config_port_start(root))
    for p in range(start, start + span):
        if p not in ports:
            ports.append(p)
    return [p for p in ports if 3307 <= p <= 65535 and port_in_use(p)]


def wait_ports_release(ports, timeout):
    """等端口自己关闭，返回等timeout秒后还活着的端口列表。

    正常 SHUTDOWN 发出去后 mysqld 要刷盘、关连接，不是瞬间就没，
    所以这里每 0.5 秒查一遍，全关了就立刻返回，不用干等满超时。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        alive = [p for p in ports if port_in_use(p)]
        if not alive:
            return []
        time.sleep(0.5)
    return [p for p in ports if port_in_use(p)]


def stop_services(root, data_dir):
    """停掉后端和便携数据库，返回停不干净的端口列表（空列表=都停掉了）。

    安全红线不变：数据库只发 SQL SHUTDOWN，永远不会按 PID 去强杀 mysqld，
    也绝不碰 3306。所谓「重试」只是把端口扫描范围放宽、再发一次 SHUTDOWN，
    仍然是密码对才停得掉的软停法，不会误伤别的实例。
    """
    info = read_instance(data_dir)

    # ---- 区块 1：停后端 python 进程 ---------------------------------------
    # 正常情况杀 instance.json 记的那个 PID；杀之前核对进程名，防止 PID 被
    # 系统回收给别的程序后误伤。⑤ 的兜底：这个文件里没可用 PID 时，
    # 再按命令行特征找一次本包后端，避免「后端起来但文件还没写」的窗口漏网。
    killed = set()
    pid = info.get("backend_pid")
    targets = []
    if pid and pid_is_python(pid):
        targets.append(int(pid))
    elif pid:
        log("跳过 PID=%s（进程已退出或不是 python.exe）" % pid)
    if not targets:
        targets = [p for p in find_backend_pids(root) if pid_is_python(p)]
    for target in targets:
        if target in killed:
            continue
        try:
            subprocess.run(["taskkill", "/PID", str(target), "/T", "/F"],
                           stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,
                           creationflags=CREATE_NO_WINDOW, timeout=15)
            log("已停止后端进程 PID=%s" % target)
            killed.add(target)
        except Exception as e:
            log("停止后端失败 PID=%s：%s" % (target, e))

    # ---- 区块 2：停便携 MySQL（第一轮 + 失败重试一轮） --------------------
    password = read_text(os.path.join(data_dir, "db_credential.txt"))
    ports = candidate_mysql_ports(root, info, 10)
    if not ports:
        log("3307+ 无监听端口，无需停库")
        return []
    log("检测到本包端口候选（第一轮）：%s" % ports)
    for p in ports:
        shutdown_mysql(p, password)
    alive = wait_ports_release(ports, WAIT_FIRST_SEC)
    if not alive:
        log("便携数据库已全部停止")
        return []

    # 第一轮没停干净：放宽端口范围再试一次。客户改过 DB_PORT_START、
    # 或 instance.json 里的 db_port 过期时，第一轮可能压根没扫到真端口。
    log("[重试] 第一轮停库未成功，仍监听：%s；放宽端口范围再试一次" % alive)
    retry_ports = candidate_mysql_ports(root, info, RETRY_PORT_SPAN)
    for p in retry_ports:
        shutdown_mysql(p, password)
    alive = wait_ports_release(retry_ports, WAIT_RETRY_SEC)
    if not alive:
        log("[重试] 便携数据库已全部停止")
        return []

    # 两轮都失败：如实返回，让 main() 用退出码 2 告诉卸载器弹告警。
    log("[警告] 重试后仍有端口未释放：%s（卸载器可能无法删除对应文件）" % alive)
    return alive


def is_reparse(path):
    try:
        attrs = getattr(os.lstat(path), "st_file_attributes", 0)
        return bool(attrs & REPARSE_POINT)
    except OSError:
        return False


def drop_junctions(base):
    """先删目录树里的所有 junction 本身（os.rmdir 不会动目标里的文件）。"""
    n = 0
    for dirpath, dirnames, _files in os.walk(base, topdown=False):
        for d in list(dirnames):
            p = os.path.join(dirpath, d)
            if is_reparse(p):
                try:
                    os.rmdir(p)
                    n += 1
                except OSError as e:
                    log("删 junction 失败 %s：%s" % (p, e))
    return n


def remove_tree(base):
    if not os.path.isdir(base):
        return
    drop_junctions(base)
    shutil.rmtree(base, ignore_errors=True)
    log("已删除目录：%s（仍存在=%s）" % (base, os.path.isdir(base)))


def clean_pycache(root):
    n = 0
    for sub in ("app", "runtime"):
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, _files in os.walk(base, topdown=False):
            for d in list(dirnames):
                if d == "__pycache__":
                    p = os.path.join(dirpath, d)
                    shutil.rmtree(p, ignore_errors=True)
                    if not os.path.isdir(p):
                        n += 1
    log("已清理 __pycache__ 目录 %d 个" % n)
    return n


def clean_logs(root, data_dir):
    names = ("launcher.log", "backend_console.log", "mysqld_console.log",
             "mysql_error.log", "instance.json", "mysql.pid")
    n = 0
    for name in names:
        p = os.path.join(data_dir, name)
        if os.path.isfile(p):
            try:
                os.remove(p)
                n += 1
            except OSError as e:
                log("删日志失败 %s：%s" % (p, e))
    logs_dir = os.path.join(root, "app", "backend", "logs")
    if os.path.isdir(logs_dir):
        for name in os.listdir(logs_dir):
            low = name.lower()
            # app.log 由 TimedRotatingFileHandler 按天滚动，文件名是 app.log.2026-11-14，
            # 只按 .log/.txt 结尾匹配会漏掉它 —— 漏一个文件，app/backend/logs 就非空，
            # 连带 app/backend 与 app 三个目录都删不掉（实测踩过）。
            if low.startswith("app.log") or low.endswith((".log", ".log.1", ".txt")):
                try:
                    os.remove(os.path.join(logs_dir, name))
                    n += 1
                except OSError:
                    pass
    log("已清理日志/状态文件 %d 个" % n)


def empty_dir(base):
    """清空目录内容（目录本身保留），返回 (清理条目数, 释放字节数)。"""
    if not os.path.isdir(base):
        return 0, 0
    items = freed = 0
    for name in os.listdir(base):
        p = os.path.join(base, name)
        try:
            if is_reparse(p):
                os.rmdir(p)          # 只删 junction 链接本身，不进目标
            elif os.path.isdir(p):
                for dirpath, _ds, fs in os.walk(p):
                    for f in fs:
                        try:
                            freed += os.path.getsize(os.path.join(dirpath, f))
                        except OSError:
                            pass
                shutil.rmtree(p, ignore_errors=True)
            else:
                freed += os.path.getsize(p)
                os.remove(p)
        except OSError as e:
            log("清空失败 %s：%s" % (p, e))
            continue
        if not os.path.exists(p):
            items += 1
    return items, freed


def purge_run_artifacts(root):
    """--purge：清空 app 下的运行期数据（目录本身留着，随后由卸载器删除）。

    只删 data 目录是不够的：检测原图/结果图/视频/框数据、反馈附件、训练数据集、
    训练产物、报告、日志全在 app 下，且都是运行期生成的 —— 不在 Inno 的卸载清单里。
    客户勾了「清除所有数据」，这些东西却还躺在硬盘上，既不符合语义，也有数据外泄风险。
    """
    targets = [
        ("app", "backend", "uploads", "images"),
        ("app", "backend", "uploads", "videos"),
        ("app", "backend", "uploads", "boxes"),
        ("app", "backend", "uploads", "tmp"),
        ("app", "backend", "uploads", "feedback"),
        ("app", "backend", "uploads", "avatars"),
        ("app", "backend", "logs"),
        ("app", "datasets"),
        ("app", "runs"),
        ("app", "reports"),
    ]
    total = freed = 0
    for parts in targets:
        base = os.path.join(root, *parts)
        n, b = empty_dir(base)
        if n:
            log("已清空目录 %s（%d 项，%d 字节）" % (base, n, b))
        total += n
        freed += b
    log("--purge：清空 app 运行期数据 %d 项（%d 字节）" % (total, freed))


def clean_ascii_cache(root, all_tags):
    drive = os.environ.get("SystemDrive", "C:")
    base = os.path.join(drive + os.sep, "ProgramData", "YOLO-Detection")
    if not os.path.isdir(base):
        log("无 ProgramData 缓存目录")
        return
    seed = os.path.normcase(os.path.abspath(root))
    own_tag = hashlib.md5(seed.encode("utf-8")).hexdigest()[:10]
    for name in os.listdir(base):
        p = os.path.join(base, name)
        if not os.path.isdir(p) or is_reparse(p):
            continue
        link = os.path.join(p, "mysql-home")
        orphan = False
        if is_reparse(link):
            try:
                target = os.path.realpath(link)
                orphan = bool(target) and not os.path.exists(target)
            except OSError:
                orphan = True
        if all_tags or name == own_tag or orphan:
            log("清理缓存 %s（本实例=%s 孤儿=%s 强制=%s）"
                % (name, name == own_tag, orphan, all_tags))
            remove_tree(p)
    try:
        if not os.listdir(base):
            os.rmdir(base)
            log("已删除空的 %s" % base)
    except OSError:
        pass



def navicat_desktop_dirs():
    out = [os.path.join(os.environ.get("PUBLIC") or r"C:\Users\Public", "Desktop"),
           os.path.join(os.path.expanduser("~"), "Desktop")]
    one = os.environ.get("OneDrive")
    if one:
        out.append(os.path.join(one, "Desktop"))
    return [d for d in dict.fromkeys(out) if os.path.isdir(d)]


def remove_bundled_navicat(root):
    """卸载「随本平台安装」的 Navicat Premium Lite（只在 --root 内操作）。

    Navicat 是安装向导在运行期装进 {app}/Navicat-Premium-Lite 的，不在 Inno
    主卸载清单里；不清掉会导致整个 {app} 目录卸不干净。先调用它自带的 Inno
    卸载器（清注册表/开始菜单/快捷方式），再兜底删残留目录。
    只认本平台固定的目录名，绝不碰用户自己单独安装的 Navicat。
    """
    target = os.path.join(root, "Navicat-Premium-Lite")
    if not os.path.isdir(target):
        log("未发现随本平台安装的 Navicat 目录，跳过")
        return
    log("开始卸载随本平台安装的 Navicat：%s" % target)
    unins = os.path.join(target, "unins000.exe")
    if os.path.isfile(unins):
        try:
            r = subprocess.run(
                [unins, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                capture_output=True, text=True, errors="replace",
                timeout=240, creationflags=CREATE_NO_WINDOW)
            log("Navicat 自带卸载器退出码=%s" % r.returncode)
        except Exception as e:
            log("Navicat 卸载器执行失败（继续兜底清理）：%s" % e)
    else:
        log("未找到 Navicat 自带卸载器，直接兜底清理目录")
    remove_tree(target)
    # 兜底清理桌面快捷方式（只删本平台可能创建的那一个名字）
    for d in navicat_desktop_dirs():
        p = os.path.join(d, "Navicat Premium Lite.lnk")
        if os.path.isfile(p):
            try:
                os.remove(p)
                log("已删除 Navicat 桌面快捷方式：%s" % p)
            except OSError as e:
                log("删除快捷方式失败：%s" % e)
    # 清理安装辅助产物（保留数据模式下也不该残留）
    data_dir = os.path.join(root, "data")
    for name in ("navicat_setup.log", "navicat_setup.progress",
                 "navicat_setup.status", "navicat_setup.ok"):
        p = os.path.join(data_dir, name)
        if os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass
    log("Navicat 卸载清理完成（目录仍存在=%s）" % os.path.isdir(target))


def main():
    root, purge, all_tags, want_navicat = parse_args(sys.argv[1:])
    data_dir = os.path.join(root, "data")
    log("=" * 60)
    log("卸载清理开始 root=%s purge=%s all_tags=%s navicat=%s" %
        (root, purge, all_tags, want_navicat))
    if not os.path.isdir(root):
        log("[错误] root 不存在，跳过")
        return 0

    # 停库结果先存着：后面的清理照常做（能删多少删多少），但最后要用退出码
    # 把「没停干净」这件事传给卸载器，让它在完成页弹窗，不能静默当成成功。
    alive_ports = []
    stop_ok = False
    try:
        alive_ports = stop_services(root, data_dir)
        stop_ok = True   # 停库这一步走完了（返回空列表才算真停干净）
        clean_pycache(root)
        clean_logs(root, data_dir)
        if purge:
            log("--purge：删除整个 data 目录（数据库/凭据/密钥/日志）")
            remove_tree(data_dir)
            purge_run_artifacts(root)
        clean_ascii_cache(root, all_tags)
        if want_navicat:
            remove_bundled_navicat(root)
        log("清理完成")
    except Exception as e:
        import traceback
        log("[异常] %s\n%s" % (e, traceback.format_exc()))

    # 停库没走完（抛异常）或端口还活着，都按「没停干净」处理，别静默当成功。
    if (not stop_ok) or alive_ports:
        detail = ("仍在监听端口 %s" % alive_ports) if alive_ports else "停库过程出错"
        log("[告警] 便携数据库未停止（%s）；卸载后 data\\mysql 等文件可能残留，"
            "请手动结束对应 mysqld 进程后删除残留目录。" % detail)
        return EXIT_STOP_FAILED
    return 0


if __name__ == "__main__":
    sys.exit(main())
