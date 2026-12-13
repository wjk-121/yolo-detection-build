# -*- coding: utf-8 -*-
"""YOLO 检测平台 · 便携版启动器

由包根目录的「启动.bat」调用 runtime\\python.exe 执行，目标机上不需要：
  - Anaconda / Conda / 系统 Python
  - 预装 MySQL
  - 联网下载任何依赖

设计要点（与旧版 launcher.py 的关键差异）：
  1. 所有路径都相对本文件所在的包根目录，绝不写死任何机器上的绝对路径。
  2. 便携 MySQL 使用 3307+ 独立端口 + 独立 datadir + --no-defaults，
     不读取系统 my.ini、不注册 Windows 服务、不碰用户已有 3306 的正式 MySQL。
  3. 支持 config.env 里 DB_MODE=external 主动复用外部 MySQL（此时完全不启动便携 mysqld）。
  4. 通过 YOLO_DB_* / YOLO_PORT / YOLO_SECRET 环境变量把配置注入后端，
     backend/config.py 原生支持，业务代码零改动。
  5. 单实例锁、健康检查、优雅关停（SHUTDOWN 而非强杀 mysqld）。
  6. config.env 的 ADMIN_PHONE 经 YOLO_ADMIN_PHONE 注入后端，由后端 init_admin()
     在创建/补写管理员时写入手机号；本脚本的 apply_admin_phone() 仅作为冗余安全网。
     （仅当 phone 为空时写，不覆盖用户后来在页面上改过的号码）。
  7. config.env 的 DEFAULT_MODEL 会在**后端启动之前**预置为当前模型
     （仅在 models 表没有任何 is_current=1 时写，躲开业务代码按字典序
      选中 yolo26m-pose.pt 姿态模型的默认行为，详见 bootstrap_defaults.py）。

⚠ Windows 版 MySQL 8.0.x 已知坑：basedir/datadir 含非 ASCII 字符时，启动阶段会把
  路径截断成盘符根（报 Can't find ... errmsg.sys / Failed to set datadir）。
  因此安装路径含中文时，自动用「纯英文目录联接(junction)」映射 basedir，
  并把 datadir/日志放到纯英文缓存目录，零复制、零额外磁盘占用。

用法：
  python launcher_portable.py            正常启动
  python launcher_portable.py --stop    停止本包已启动的实例
  python launcher_portable.py --check   只做环境自检，不启动服务
"""
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(ROOT, "app")
BACKEND_DIR = os.path.join(APP_DIR, "backend")

# 控制台样式与开发版共用同一份定义（构建时由 SRC_EXTRA_INCLUDE 带进 app/）
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
import console_ui as ui  # noqa: E402
RUNTIME_PY = os.path.join(ROOT, "runtime", "python.exe")
MYSQL_HOME = os.path.join(ROOT, "runtime", "mysql")
MYSQLD = os.path.join(MYSQL_HOME, "bin", "mysqld.exe")
CONFIG_FILE = os.path.join(ROOT, "config.env")
BOOTSTRAP = os.path.join(ROOT, "bootstrap_defaults.py")
LOCK_PORT = 47831
# 更新握手标记：增量更新助手停后端前会写 data/update_stop.flag（内容是时间戳）。
# 主循环发现后端退出时若读到新鲜标记，就认定是「更新器正常停机」，不当崩溃、
# 不判失败也不 pause，窗口干净关闭。超过 TTL 视为过期残留，忽略并删除。
UPDATE_STOP_FLAG = "update_stop.flag"
UPDATE_STOP_TTL_SEC = 600
# 后端使用的库名：与 backend/config.py 的 DEFAULT_DB_NAME 保持一致
DB_NAME = "yolo_console"

CREATE_NO_WINDOW = 0x08000000

DEFAULTS = {
    "DB_MODE": "bundled",       # bundled | external
    "DB_HOST": "127.0.0.1",
    "DB_PORT": "3306",
    "DB_USER": "root",
    "DB_PASSWORD": "",
    "DB_PORT_START": "3307",    # 便携实例起始端口，绝不占用 3306
    "WEB_PORT": "5000",
    "OPEN_BROWSER": "1",
    "ADMIN_PHONE": "",      # 留空 = 不预置；在 config.env 里填 11 位手机号
    "DEFAULT_MODEL": "yolo26n.pt",  # 发布包唯一预装权重；留空 = 沿用业务代码默认
}


_LOG_FILE = None


def log(msg=""):
    # 控制台显示带颜色的版本；写文件时必须先把 ANSI 颜色码去掉，
    # 否则 launcher.log 里会混进一堆转义字符，用记事本打开全是乱码。
    text = str(msg)
    print(text, flush=True)
    if _LOG_FILE:
        try:
            with open(_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(ui.strip_color(text) + "\n")
        except OSError:
            pass


# 共享输出模块的所有文字改走 log()，保证控制台显示与 launcher.log 同步落盘。
ui.set_sink(log)


def load_version_info():
    """读取安装目录里的版本信息文件，让启动器开机就能显示两个版本号。

    这个文件由打包器在出包时生成，放在安装根目录 version.json。
    读不到时返回占位文字，绝不因为一个显示用的文件导致启动失败；
    也不去调后端接口——欢迎语打印时后端还没起来，调不到。
    """
    info = {"system_version": "(未记录)", "installer_version": "(未记录)"}
    path = os.path.join(ROOT, "version.json")
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        for key in info:
            if data.get(key):
                info[key] = str(data[key])
    except (OSError, ValueError):
        pass
    return info


def set_console_title():
    """用宽字符 API 设置中文窗口标题。

    启动.bat 刻意保持纯 ASCII、且不调用 chcp 65001：cmd.exe 在 65001 代码页下
    解析含中文的 UTF-8 批处理（尤其括号块）会错位，把中文片段当命令执行。
    中文提示统一由本启动器输出，标题则用 SetConsoleTitleW，跨语言 Windows 都不乱码。
    """
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("YOLO 智能检测平台")
        except Exception:
            pass


def wpath(p):
    """传给 mysqld 的路径统一成正斜杠，避免 Windows 反斜杠被当转义符。"""
    return os.path.abspath(p).replace("\\", "/")


def has_nonascii(p):
    try:
        p.encode("ascii")
        return False
    except UnicodeEncodeError:
        return True


def _writable(p):
    try:
        os.makedirs(p, exist_ok=True)
        probe = os.path.join(p, ".write_test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def _read_config_text(path):
    """读 config.env：优先 UTF-8（含 BOM），失败退 GBK。

    客户常用记事本改配置，老版本记事本会存成 ANSI（中文环境即 GBK）。
    旧实现固定按 utf-8-sig 读，中文注释处会抛 UnicodeDecodeError，
    表现为「双击启动.bat 什么都没发生 / 直接报错退出」。
    """
    last = None
    for enc in ("utf-8-sig", "gbk"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, UnicodeError) as e:
            last = e
    raise RuntimeError("config.env 编码无法识别（既不是 UTF-8 也不是 GBK）：%s" % last)


def _clean_value(v):
    """清洗配置值：去空白、剥成对引号、剥行内注释。

    1) 成对引号：客户写 DB_PASSWORD="abc" 时，引号本身不是密码的一部分，
       整串带引号会导致连不上外部库。引号内内容原样保留（可含 # 与空格）。
    2) 行内注释：客户常写 `DB_MODE=external  # 用外部库`。旧实现把整串当值，
       DB_MODE 不等于 external，表现为「改了配置没生效」。这里按 ini 惯例
       只认「前面有空白的 #」为注释起点，因此密码里的 a#b 不会被截断。
    """
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        return v[1:-1]
    for i, ch in enumerate(v):
        if ch == "#" and i > 0 and v[i - 1] in " \t":
            return v[:i].rstrip()
    return v


def load_config():
    cfg = dict(DEFAULTS)
    if os.path.isfile(CONFIG_FILE):
        for raw in _read_config_text(CONFIG_FILE).splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith(";") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip().upper()] = _clean_value(v)
    return cfg


def resolve_data_dir():
    """优先用包内 data/；不可写（例如装到 Program Files）时退回 LOCALAPPDATA。"""
    candidates = []
    override = os.environ.get("YOLO_DATA_DIR")
    if override:
        candidates.append(override)
    candidates.append(os.path.join(ROOT, "data"))
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    candidates.append(os.path.join(local, "YOLO-Detection"))
    for p in candidates:
        if _writable(p):
            return p
    raise RuntimeError("找不到可写的数据目录。请设置环境变量 YOLO_DATA_DIR 指向一个可写文件夹。")


def load_or_create(path, generator):
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                v = f.read().strip()
            if v:
                return v
        except OSError:
            pass
    v = generator()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(v)
    return v


def pid_alive(pid):
    """核对 instance.json 里记录的后端进程是否真的还在。

    单实例锁端口或 Web 端口可能被别的软件占用，仅凭端口会误判成
    「本程序已在运行」，从而直接 return 0 让窗口一闪而过。
    """
    if not pid:
        return False
    try:
        r = subprocess.run(["tasklist", "/FI", "PID eq %d" % int(pid), "/NH"],
                           capture_output=True, text=True, errors="replace",
                           timeout=8, creationflags=CREATE_NO_WINDOW)
        return str(int(pid)) in (r.stdout or "")
    except Exception:
        return False


def get_lan_ip():
    """取本机局域网 IP：UDP connect 只选出口网卡、不实际发包。"""
    ip = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass
    return ip if ip and not ip.startswith("127.") else None


def port_in_use(port, timeout=0.25):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex(("127.0.0.1", int(port))) == 0


def pick_free_port(start, count=40):
    for p in range(int(start), int(start) + count):
        if not port_in_use(p):
            return p
    raise RuntimeError("在 %d~%d 范围内找不到空闲端口" % (int(start), int(start) + count - 1))


def wait_port(port, timeout=60, proc=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if port_in_use(port):
            return True
        if proc is not None and proc.poll() is not None:
            return False
        time.sleep(0.5)
    return False


def tail_text(path, limit=2500):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - limit))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


class InstanceLock:
    """绑定一个本地端口做单实例锁，比 pid 文件可靠（进程崩溃后自动释放）。"""

    def __init__(self, port=LOCK_PORT):
        self.port = port
        self.sock = None

    def acquire(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", self.port))
            s.listen(1)
            self.sock = s
            return True
        except OSError:
            s.close()
            return False

    def release(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


def preflight():
    problems = []
    for label, path in (
        ("内嵌 Python", RUNTIME_PY),
        ("后端入口", os.path.join(BACKEND_DIR, "entry.pyc")),
        ("控制台样式", os.path.join(APP_DIR, "console_ui.py")),
        ("前端页面", os.path.join(APP_DIR, "index.html")),
        ("默认模型预置脚本", BOOTSTRAP),
        ("预装模型", os.path.join(APP_DIR, "models_lib", "yolo26n.pt")),
    ):
        if not os.path.isfile(path):
            problems.append("  [缺失] %s: %s" % (label, path))

    # 前端三件套 + 后端目录：不光要在，还得非空
    # （防止目录在、里面被清空——这正是源码版之前漏掉的那类问题）。
    # 注意 uploads/avatars 这类运行期目录故意不查：没人传头像时它就是空的，
    # 把它列成"必须非空"会导致全新安装直接报错。功能代码在 app.py，已被上面覆盖。
    for label, rel in (
        ("脚本目录", "js"),
        ("样式目录", "css"),
        ("资源目录", "assets"),
        ("后端目录", "backend"),
    ):
        d = os.path.join(APP_DIR, rel)
        if not os.path.isdir(d):
            problems.append("  [缺失] %s: %s" % (label, d))
        elif not os.listdir(d):
            problems.append("  [为空] %s: %s" % (label, d))

    if not os.path.isfile(MYSQLD):
        problems.append("  [缺失] 便携 MySQL: %s" % MYSQLD)
    return problems


# ---------------------------------------------------------------- MySQL 路径兼容

def ascii_cache_root():
    """找一个纯 ASCII 且可写的目录，供 mysqld 使用。"""
    drive = os.environ.get("SystemDrive", "C:")
    candidates = [os.path.join(drive + os.sep, "ProgramData", "YOLO-Detection")]
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(os.path.join(os.environ["LOCALAPPDATA"], "YOLO-Detection"))
    candidates.append(os.path.join(tempfile.gettempdir(), "YOLO-Detection"))
    for p in candidates:
        if not has_nonascii(p) and _writable(p):
            return p
    raise RuntimeError("找不到纯英文路径的缓存目录，请把本程序安装到不含中文的目录后重试。")


def safe_mysql_paths(data_dir):
    """返回 (basedir, datadir, workdir)，三者都保证是纯 ASCII 路径。

    安装目录本身是英文时原样使用（数据仍留在包内 data/，可整体拷走）。
    含中文时：basedir 用 junction 指向真实 mysql 目录（不复制 445MB 文件），
    datadir / 日志 / pid 放在 C:\\ProgramData\\YOLO-Detection\\<安装目录哈希>\\ 下。
    """
    if not has_nonascii(MYSQL_HOME) and not has_nonascii(data_dir):
        return (MYSQL_HOME, os.path.join(data_dir, "mysql"), data_dir,
                os.path.join(MYSQL_HOME, "bin", "mysqld.exe"))

    seed = os.path.normcase(os.path.abspath(ROOT))
    # 仅测试用：允许为每次运行分配独立的纯英文 datadir，避免多次冒烟测试
    # 复用 C:\ProgramData 下的同一个旧库而把「首次安装」验证成「已有数据」。
    # 未设置该变量时 tag 与原算法完全一致，生产行为零变化。
    work_tag = os.environ.get("YOLO_MYSQL_WORK_TAG", "").strip()
    if work_tag:
        seed += "|" + work_tag
    tag = hashlib.md5(seed.encode("utf-8")).hexdigest()[:10]
    home = os.path.join(ascii_cache_root(), tag)
    os.makedirs(home, exist_ok=True)
    link = os.path.join(home, "mysql-home")
    target = os.path.normcase(os.path.abspath(MYSQL_HOME))

    basedir = None
    if os.path.isdir(link):
        try:
            if os.path.normcase(os.path.realpath(link)) == target:
                basedir = link
            else:
                os.rmdir(link)  # 删 junction 不会动目标目录里的任何文件
        except OSError:
            basedir = link if os.path.isfile(os.path.join(link, "bin", "mysqld.exe")) else None
    if basedir is None:
        r = subprocess.run(["cmd", "/c", "mklink", "/J", link, MYSQL_HOME],
                           capture_output=True, creationflags=CREATE_NO_WINDOW)
        if r.returncode != 0 or not os.path.isfile(os.path.join(link, "bin", "mysqld.exe")):
            raise RuntimeError(
                "安装路径含中文，且无法建立英文路径映射。请把程序安装到纯英文目录"
                "（例如 D:\\YOLO-Detection）后重试。"
            )
        basedir = link

    work = os.path.join(home, "data")
    os.makedirs(work, exist_ok=True)
    return (basedir, os.path.join(work, "mysql"), work,
            os.path.join(basedir, "bin", "mysqld.exe"))


# ---------------------------------------------------------------- MySQL

def ensure_mysql_initialized(mysqld, basedir, datadir, errlog):
    """首次运行初始化独立的 MySQL 数据目录（root 初始为空密码，随后由 init-file 设置）。"""
    marker = os.path.join(datadir, "auto.cnf")
    if os.path.isfile(marker):
        return
    if os.path.isdir(datadir) and os.listdir(datadir):
        raise RuntimeError(
            "数据目录非空但缺少 auto.cnf，可能是上次初始化中断：\n  %s\n"
            "请备份后删除该目录再启动（不会影响到系统里已有的 MySQL）。" % datadir
        )
    os.makedirs(datadir, exist_ok=True)
    ui.status(1, 4, "便携数据库", "首次运行，正在初始化（约 20-40 秒）...")
    cmd = [
        mysqld,
        "--no-defaults",
        "--initialize-insecure",
        "--basedir=" + wpath(basedir),
        "--datadir=" + wpath(datadir),
        "--log-error=" + wpath(errlog),
        "--console",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                       creationflags=CREATE_NO_WINDOW)
    if not os.path.isfile(marker):
        detail = (r.stderr or r.stdout or "").strip()[-1500:]
        raise RuntimeError("MySQL 初始化失败：\n%s\n%s" % (detail, tail_text(errlog)))
    ui.ok("初始化完成。")


def write_init_sql(path, password):
    """每次启动都由服务端在鉴权前执行：把 root 密码固定为本包专用随机密码。

    用 mysql_native_password 是为了让 PyMySQL 不依赖 cryptography；
    密码由本包随机生成并持久化，与用户机器上任何已有 MySQL 的密码无关。
    """
    sql = "ALTER USER 'root'@'localhost' IDENTIFIED WITH mysql_native_password BY '%s';\n" % password
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(sql)


def start_mysqld(mysqld, basedir, datadir, errlog, pidfile, initsql, port):
    base = [
        mysqld,
        "--no-defaults",               # 必须是第一个参数：不读系统 my.ini
        "--basedir=" + wpath(basedir),
        "--datadir=" + wpath(datadir),
        "--port=" + str(port),
        "--bind-address=127.0.0.1",    # 只监听本机
        "--socket=YOLO_PORTABLE_MYSQL",  # 与系统 MySQL 的命名管道区分
        "--pid-file=" + wpath(pidfile),
        "--log-error=" + wpath(errlog),
        "--init-file=" + wpath(initsql),
        "--console",
    ]
    # 有些 8.0 小版本不接受 --mysqlx=OFF，逐级降级重试
    extra_sets = [
        ["--mysqlx=OFF", "--innodb_buffer_pool_size=256M",
         "--character-set-server=utf8mb4", "--collation-server=utf8mb4_unicode_ci"],
        ["--innodb_buffer_pool_size=256M"],
        [],
    ]
    console_log = os.path.join(os.path.dirname(errlog), "mysqld_console.log")
    last = ""
    cf = open(console_log, "a", encoding="utf-8", errors="replace")
    try:
        for extra in extra_sets:
            proc = subprocess.Popen(base + extra, stdout=cf, stderr=subprocess.STDOUT,
                                    creationflags=CREATE_NO_WINDOW)
            if wait_port(port, timeout=45, proc=proc):
                return proc
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
            last = tail_text(errlog, 1800) + "\n" + tail_text(console_log, 3000)
    finally:
        cf.close()
    raise RuntimeError("便携 MySQL 启动失败：\n%s" % (last or "（无错误日志）"))


def wait_db_auth(port, password, timeout=60):
    import pymysql
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            conn = pymysql.connect(host="127.0.0.1", port=int(port), user="root",
                                   password=password, connect_timeout=2)
            conn.close()
            return True
        except Exception as e:  # noqa: BLE001 - 启动阶段需要吞掉所有重试异常
            last = str(e)
            time.sleep(1)
    raise RuntimeError("数据库连接校验失败（%s）：%s" % (port, last))


def shutdown_mysql(port, password, proc):
    try:
        import pymysql
        conn = pymysql.connect(host="127.0.0.1", port=int(port), user="root",
                               password=password, connect_timeout=2)
        with conn.cursor() as cur:
            cur.execute("SHUTDOWN")
        conn.close()
    except Exception:
        pass
    if proc and proc.poll() is None:
        try:
            proc.wait(timeout=12)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


def kill_pid(pid):
    if not pid:
        return
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=CREATE_NO_WINDOW, timeout=15)
    except Exception:
        pass


# ---------------------------------------------------------------- 后端

def build_env(cfg, db_port, web_port, secret, db_password):
    env = os.environ.copy()
    # 清掉宿主机器上可能存在的 Python / Conda / 代理变量，避免污染内嵌解释器
    for k in ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE",
              "CONDA_PREFIX", "CONDA_DEFAULT_ENV", "CONDA_PYTHON_EXE"):
        env.pop(k, None)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
              "http_proxy", "https_proxy", "all_proxy", "NO_PROXY", "no_proxy"):
        env.pop(k, None)
    runtime = os.path.join(ROOT, "runtime")
    env["PATH"] = os.pathsep.join([
        runtime,
        os.path.join(runtime, "Library", "bin"),
        os.path.join(runtime, "DLLs"),
        env.get("PATH", ""),
    ])
    env["YOLO_DB_HOST"] = cfg["DB_HOST"] if cfg["DB_MODE"] == "external" else "127.0.0.1"
    env["YOLO_DB_PORT"] = str(db_port)
    env["YOLO_DB_USER"] = cfg["DB_USER"] if cfg["DB_MODE"] == "external" else "root"
    env["YOLO_DB_PASSWORD"] = cfg["DB_PASSWORD"] if cfg["DB_MODE"] == "external" else db_password
    # 库名由启动器统一给出，避免「启动器探库用一个名、后端建表用另一个名」的两处不一致
    env["YOLO_DB_NAME"] = DB_NAME
    env["YOLO_PORT"] = str(web_port)
    env["YOLO_SECRET"] = secret
    # 把 config.env 的 ADMIN_PHONE 注入后端，使后端 config.ADMIN_PHONE 与 config.env 一致；
    # 后端 init_admin() 据此在创建/补写管理员手机号时使用正确的值（含部署时改过的号码）。
    env["YOLO_ADMIN_PHONE"] = cfg.get("ADMIN_PHONE", "")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def start_backend(env, console_log):
    """后端输出实时回显到控制台，同时落盘，窗口关闭后仍可排查。"""
    proc = subprocess.Popen(
        [RUNTIME_PY, "entry.pyc"], cwd=BACKEND_DIR, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1)

    def pump():
        try:
            with open(console_log, "a", encoding="utf-8", errors="replace") as f:
                for line in proc.stdout:
                    sys.stdout.write(line)
                    sys.stdout.flush()
                    f.write(line)
                    f.flush()
        except Exception:
            pass

    threading.Thread(target=pump, daemon=True).start()
    return proc


def apply_admin_phone(cfg, db_port, db_password):
    """后端初始化完成后，把 config.env 的 ADMIN_PHONE 补写给管理员（幂等）。

    必须在 Flask 端口就绪之后调用：users 表和 admin 行都是 app.py 的
    init_db() / init_admin() 建的，提前写会报表不存在。
    只在 phone 为空时写入，绝不覆盖用户后来在页面上改过的号码；
    手机号是验证码登录 / 找回密码的凭据，且有 UNIQUE 约束，因此冲突要单独提示。
    任何失败都只记录、不阻断服务启动。
    """
    phone = (cfg.get("ADMIN_PHONE") or "").strip()
    if not phone:
        return "未配置 ADMIN_PHONE，跳过"
    if len(phone) != 11 or not phone.isdigit() or not phone.startswith("1"):
        return "[警告] ADMIN_PHONE 不是 11 位手机号（%s），已跳过" % phone
    external = cfg["DB_MODE"] == "external"
    host = cfg["DB_HOST"] if external else "127.0.0.1"
    user = cfg["DB_USER"] if external else "root"
    password = cfg["DB_PASSWORD"] if external else db_password
    import pymysql
    last = ""
    for _ in range(6):
        conn = None
        try:
            conn = pymysql.connect(host=host, port=int(db_port), user=user,
                                   password=password, database=DB_NAME,
                                   charset="utf8mb4", connect_timeout=3)
            with conn.cursor() as cur:
                cur.execute("SELECT id, phone FROM users "
                            "WHERE role='admin' ORDER BY id LIMIT 1")
                row = cur.fetchone()
                if not row:
                    raise RuntimeError("管理员账号尚未创建")
                cur.execute("UPDATE users SET phone=%s "
                            "WHERE id=%s AND (phone IS NULL OR phone='')",
                            (phone, row[0]))
                conn.commit()
                if cur.rowcount:
                    return "已预置 %s（users.id=%s）" % (phone, row[0])
                return "已有手机号 %s，保持原值不覆盖" % (row[1] or "空")
        except Exception as e:  # noqa: BLE001 - 不能让配置写入拖垮服务启动
            if e.args and e.args[0] == 1062:
                return "[警告] 手机号 %s 已被其它账号占用，未写入" % phone
            last = str(e)
            time.sleep(1)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    return "[警告] 写入失败：%s" % last


def apply_default_model(cfg, env):
    """在后端进程启动之前，把 config.env 的 DEFAULT_MODEL 预置为当前模型（幂等）。

    必须在 start_backend() 之前调用：init_models_db() 只在「表里没有任何
    is_current=1」时才用 scan_models() 的 files[0]（字典序会选中
    yolo26m-pose.pt 姿态模型）并预加载进内存。提前写好一行，后端就会直接
    把 detector.current_file 设成指定模型，数据库与内存保持一致。
    已经存在当前模型时一律不覆盖（用户可能已在网页上手动切换过）。
    任何失败都只记录、不阻断服务启动。
    """
    name = (cfg.get("DEFAULT_MODEL") or "").strip()
    if not name:
        return "未配置 DEFAULT_MODEL，跳过（沿用业务代码默认选择）"
    if name != os.path.basename(name) or not name.lower().endswith(".pt"):
        return "[警告] DEFAULT_MODEL 不是合法的 .pt 文件名（%s），已跳过" % name
    model_path = os.path.join(APP_DIR, "models_lib", name)
    if not os.path.isfile(model_path):
        return "[警告] models_lib 中找不到 %s，已跳过" % name
    if not os.path.isfile(BOOTSTRAP):
        return "[警告] 缺少 bootstrap_defaults.py，已跳过默认模型预置"
    try:
        r = subprocess.run(
            [RUNTIME_PY, BOOTSTRAP, BACKEND_DIR, model_path],
            cwd=ROOT, env=env, capture_output=True, text=True,
            errors="replace", timeout=180, creationflags=CREATE_NO_WINDOW)
        lines = (r.stdout or "").strip().splitlines()
        info = json.loads(lines[-1]) if lines else {}
        if not info.get("ok"):
            return "[警告] 默认模型预置失败：%s" % (
                info.get("error") or (r.stderr or "")[-300:] or "无返回")
        if info.get("action") == "keep":
            return "已有当前模型 %s，保持不覆盖" % info.get("file_name")
        return "已预置 %s" % info.get("file_name")
    except Exception as e:  # noqa: BLE001 - 不能让配置写入拖垮服务启动
        return "[警告] 默认模型预置异常：%s" % e


# ---------------------------------------------------------------- 主流程

def db_connection_values(cfg, db_port, db_password):
    """返回供 MySQL 客户端（Navicat Premium Lite 等）连接用的字段。

    bundled 模式密码是每台机器首次启动随机生成、存在 db_credential.txt 里的，
    不打印出来用户根本无从得知，可视化数据库工具就连不上。
    external 模式则取 config.env 里填的主机/端口/账号/密码。
    """
    bundled = cfg["DB_MODE"] == "bundled"
    return {
        "host": "127.0.0.1" if bundled else cfg["DB_HOST"],
        "port": db_port,
        "user": "root" if bundled else cfg["DB_USER"],
        "password": (db_password if bundled else cfg["DB_PASSWORD"]) or "",
        "bundled": bundled,
    }


def print_db_connection(cfg, db_port, db_password, data_dir):
    """在启动控制台打印完整连接信息（字段与 Navicat 新建连接表单一一对应）。"""
    v = db_connection_values(cfg, db_port, db_password)
    pwd = v["password"] if v["password"] else "(空密码 / 未设置)"
    log()
    ui.connection_card([
        ("连接名称", "YOLO-Detection 本机库（可任意填写）"),
        ("主机", "%s（也可填 localhost）" % v["host"]),
        ("端口", v["port"]),
        ("用户名", v["user"]),
        ("密码", pwd),
        ("数据库", "%s（可选，连上后可见）" % DB_NAME),
        ("保存密码", "建议勾选"),
    ] + ([("凭据文件", os.path.join(data_dir, "db_credential.txt"))]
         if v["bundled"] else []), note=(
        ["密码为每台机器首次启动时随机生成，重装同目录会复用；",
         "本包数据库只监听 127.0.0.1，不影响系统 MySQL。",
         "以上信息会写入 launcher.log，外发日志前请先删除含密码的行。"]
    ))
    log()


def cleanup_stale_instance(data_dir, instance_file):
    """清理「上次被直接点 X 关掉控制台窗口」留下的 instance.json 与残留 mysqld。

    直接关窗口时 launcher 被强杀，finally 不执行：instance.json 残留，而用
    CREATE_NO_WINDOW 启动的 mysqld 不受控制台关闭影响，会继续占着 data/mysql
    和 3307。下次启动复用同一 datadir 就会失败，且旧版会静默退出（黑窗口一闪而过）。

    安全边界：只用保存的凭据对 **instance.json 里记录的本包端口** 发 SHUTDOWN
    （密码不对会自动失败），绝不按 PID 强杀，避免误伤用户机器上的正式 MySQL。
    """
    if not os.path.isfile(instance_file):
        return
    try:
        with open(instance_file, "r", encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        info = {}
    ui.info("检测到上次未正常关闭的运行记录，正在清理残留数据库进程 ...")
    port = info.get("db_port")
    if info.get("db_mode") == "bundled" and port:
        pw_file = os.path.join(data_dir, "db_credential.txt")
        pw = ""
        if os.path.isfile(pw_file):
            try:
                with open(pw_file, "r", encoding="utf-8") as f:
                    pw = f.read().strip()
            except OSError:
                pass
        shutdown_mysql(port, pw, None)
        for _ in range(10):
            if not port_in_use(port):
                break
            time.sleep(0.5)
        if port_in_use(port):
            ui.warn("端口 %s 上仍有数据库进程未退出，若启动失败请用「停止.bat」清理。" % port)
    try:
        os.remove(instance_file)
    except OSError:
        pass
    ui.ok("清理完成，继续启动。")


def consume_update_stop_flag(data_dir):
    """检查并消费「更新器正常停机」握手标记。
    增量更新助手在停后端前会写 data/update_stop.flag，内容是写入时的 epoch 秒。
    本函数在主循环发现后端退出时调用：
      - 标记存在且在对的时间窗内（不早于 10 分钟前、不晚于当前）→ 认定正常停机，
        返回 True，并删掉标记（一次性消费，防止影响下次启动）。
      - 标记过期/损坏/时间不对 → 当没有标记处理，返回 False，也顺手删掉残留。
    这样屏幕上的窗口就不会因为「后端被更新器停掉」而误判崩溃、弹 [START FAIL] pause。"""
    flag = os.path.join(data_dir, UPDATE_STOP_FLAG)
    if not os.path.isfile(flag):
        return False
    try:
        with open(flag, "r", encoding="ascii") as f:
            ts = int(f.read().strip())
    except (OSError, ValueError):
        ts = None
    # 无论是否有效都删掉，避免残留标记误伤以后某次真正的崩溃排查
    try:
        os.remove(flag)
    except OSError:
        pass
    now = int(time.time())
    if ts is not None and (now - UPDATE_STOP_TTL_SEC) <= ts <= now:
        return True
    return False


def do_stop(data_dir, instance_file):
    if not os.path.isfile(instance_file):
        ui.info("没有找到正在运行的实例记录，无需停止。")
        return
    try:
        with open(instance_file, "r", encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        info = {}
    ui.info("正在停止服务 ...")
    kill_pid(info.get("backend_pid"))
    if info.get("db_mode") == "bundled" and info.get("db_port"):
        pw_file = os.path.join(data_dir, "db_credential.txt")
        pw = ""
        if os.path.isfile(pw_file):
            with open(pw_file, "r", encoding="utf-8") as f:
                pw = f.read().strip()
        shutdown_mysql(info["db_port"], pw, None)
        kill_pid(info.get("mysql_pid"))
    try:
        os.remove(instance_file)
    except OSError:
        pass
    ui.info("已停止。")


def main():
    set_console_title()
    if "--stop" in sys.argv:
        data = resolve_data_dir()
        do_stop(data, os.path.join(data, "instance.json"))
        return 0

    # 版本号在欢迎区就亮出来：系统内核号（前端自检用）+ 安装包版本（客户升级看的号）。
    # 两套号各管各的、容易看混，所以每个都带一句人话注解说明它是干嘛的。
    ver = load_version_info()
    ui.welcome("通用智能检测平台  ·  便携版启动器", [
        ui.meta("系统内核号", ver["system_version"], "（前端自检用，不是发版号）"),
        ui.meta("安装包版本", ver["installer_version"], "（客户升级看这个号）"),
        ui.meta("程序目录", ROOT),
        ui.meta("工作模式", "免环境部署"),
        ui.meta("数据库", "便携 MySQL 独立实例（3307+）"),
    ])
    cfg = load_config()

    problems = preflight()
    if cfg["DB_MODE"] != "bundled":
        problems = [p for p in problems if "便携 MySQL" not in p]
    if problems:
        ui.error("安装包不完整：")
        for p in problems:
            ui.info(p.strip())
        return 1
    if "--check" in sys.argv:
        ui.ok("关键文件齐全。")
        ui.kv("内嵌 Python", RUNTIME_PY)
        ui.kv("数据库模式", cfg["DB_MODE"])
        ui.kv("管理员手机号", cfg.get("ADMIN_PHONE") or "(未配置)")
        ui.kv("默认推理模型", cfg.get("DEFAULT_MODEL") or "(未配置)")
        return 0

    data_dir = resolve_data_dir()
    global _LOG_FILE
    _LOG_FILE = os.path.join(data_dir, "launcher.log")
    ui.kv("运行日志", _LOG_FILE)
    instance_file = os.path.join(data_dir, "instance.json")
    lock = InstanceLock()
    if not lock.acquire():
        # 47831 也可能被别的软件占用，必须核对确实有本程序的实例在跑
        running_port = None
        running_pid = None
        try:
            with open(instance_file, "r", encoding="utf-8") as f:
                _info = json.load(f)
                running_port = _info.get("web_port")
                running_pid = _info.get("backend_pid")
        except (OSError, ValueError):
            pass
        if running_port and port_in_use(running_port) and pid_alive(running_pid):
            ui.info("检测到本程序已经在运行。")
            if cfg["OPEN_BROWSER"] == "1":
                webbrowser.open("http://127.0.0.1:%s/" % running_port)
            return 0
        ui.info("单实例检测端口被其它程序占用，已跳过实例检查。")
    else:
        # 能拿到锁 = 确实没有别的实例在跑，此时残留记录一定是上次强关窗口留下的
        cleanup_stale_instance(data_dir, instance_file)

    mysql_proc = None
    backend_proc = None
    db_port = None
    db_password = ""
    failed = False
    try:
        # ---- 数据库 ----
        if cfg["DB_MODE"] == "external":
            db_port = int(cfg["DB_PORT"])
            ui.status(1, 4, "数据库连接", "外部 MySQL %s:%s（不启动便携库）"
                      % (cfg["DB_HOST"], db_port))
            if not port_in_use(db_port):
                raise RuntimeError("外部 MySQL %s:%s 连不上，请检查 config.env"
                                   % (cfg["DB_HOST"], db_port))
        else:
            basedir, mysqldata, work, mysqld_exe = safe_mysql_paths(data_dir)
            errlog = os.path.join(work, "mysql_error.log")
            pidfile = os.path.join(work, "mysql.pid")
            # --init-file 走纯 ASCII 临时路径：mysqld 用 fopen 读取，中文路径会失败
            initsql = os.path.join(tempfile.gettempdir(),
                                   "yolo_detection_init_%d.sql" % os.getpid())
            db_password = load_or_create(
                os.path.join(data_dir, "db_credential.txt"),
                lambda: secrets.token_urlsafe(18),
            )
            ensure_mysql_initialized(mysqld_exe, basedir, mysqldata, errlog)
            db_port = pick_free_port(cfg["DB_PORT_START"])
            ui.status(2, 4, "启动数据库", "127.0.0.1:%d（独立于系统 MySQL）..." % db_port)
            write_init_sql(initsql, db_password)
            mysql_proc = start_mysqld(mysqld_exe, basedir, mysqldata, errlog,
                                      pidfile, initsql, db_port)
            wait_db_auth(db_port, db_password)
            ui.ok("数据库就绪。")

        # 数据库已可用：把连接信息（含随机 root 密码）完整打印给用户，
        # 否则 Navicat Premium Lite 等可视化工具根本连不上。
        print_db_connection(cfg, db_port, db_password, data_dir)

        # ---- 后端 ----
        web_port = pick_free_port(cfg["WEB_PORT"], count=20)
        secret = load_or_create(os.path.join(data_dir, "session_secret.txt"),
                                lambda: secrets.token_hex(24))
        env = build_env(cfg, db_port, web_port, secret, db_password)
        # 必须在 start_backend() 之前：让 init_models_db() 走「已有当前模型」分支
        ui.info("默认模型：%s" % apply_default_model(cfg, env))
        # 后端原始日志随后会直接刷屏（DeprecationWarning / Flask 红字等）。
        # 先说清楚这些属正常现象，避免用户误以为启动失败来问。
        ui.info("下面开始输出后端调试日志；出现黄色/红色警告属正常，不影响使用。")
        ui.status(3, 4, "启动后端", "服务端口 %d ..." % web_port)
        backend_console_log = os.path.join(data_dir, "backend_console.log")
        backend_proc = start_backend(env, backend_console_log)

        with open(instance_file, "w", encoding="utf-8") as f:
            json.dump({
                "backend_pid": backend_proc.pid,
                "mysql_pid": mysql_proc.pid if mysql_proc else None,
                "db_port": db_port,
                "web_port": web_port,
                "db_mode": cfg["DB_MODE"],
            }, f, ensure_ascii=False, indent=2)

        if wait_port(web_port, timeout=180, proc=backend_proc):
            lan_ip = get_lan_ip()
            ui.status(4, 4, "服务状态", "就绪")
            ui.addresses(
                "http://127.0.0.1:%d/" % web_port,
                "http://%s:%d/" % (lan_ip, web_port) if lan_ip else "未检测到局域网 IP",
                # 此时 app.py 已完成 init_db() / init_admin()，users 表和 admin 行都在
                [("管理员手机号", apply_admin_phone(cfg, db_port, db_password)),
                 ("系统内核号", ver["system_version"]),
                 ("安装包版本", ver["installer_version"]),
                 ("结束方式", "Ctrl+C")],
            )
            # 数据库连接卡片在上方已经完整打印过（含密码），这里不再重复输出，
            # 既减少一屏重复信息，也少一次密码暴露的机会。
            if cfg["OPEN_BROWSER"] == "1":
                try:
                    webbrowser.open("http://127.0.0.1:%d/" % web_port)
                except Exception:
                    pass
        else:
            failed = True
            ui.warn("后端启动超时或已退出，请查看上方日志。")

        if not failed:
            ui.info("服务运行中。按 Ctrl+C 停止，不要直接关窗口。")
        ui.info("配置数据目录：%s" % data_dir)
        ui.info("遇到问题：先看 data\\launcher.log 和 data\\backend_console.log")
        while True:
            if backend_proc.poll() is not None:
                # 后端退出先分两种情况：增量更新器主动停的（有握手标记）→ 正常，
                # 不当崩溃、不判失败，窗口直接干净退出；否则才是真意外退出。
                if consume_update_stop_flag(data_dir):
                    ui.info("检测到增量更新已接管服务，启动器正常退出。")
                    break
                failed = True
                ui.error("后端进程已退出（退出码 %s）。" % backend_proc.returncode)
                ui.kv("完整后端日志", backend_console_log)
                break
            time.sleep(1)
    except KeyboardInterrupt:
        ui.info("正在停止服务 ...")
    except Exception as e:  # noqa: BLE001 - 启动器需要把任何错误完整展示给最终用户
        ui.failure(str(e), suggestions=[
            "查看数据目录下的 launcher.log / backend_console.log / mysql_error.log",
            "确认安装路径不含空格，且当前用户对安装目录有写入权限",
            "若 5000 / 3307 端口被占，程序会自动顺延；也可在 config.env 里改",
        ])
        failed = True
        return 1
    finally:
        if backend_proc and backend_proc.poll() is None:
            backend_proc.terminate()
            try:
                backend_proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                kill_pid(backend_proc.pid)
        if mysql_proc:
            shutdown_mysql(db_port, db_password, mysql_proc)
        try:
            os.remove(instance_file)
        except OSError:
            pass
        lock.release()
        if failed:
            ui.failure("服务未正常运行，窗口会保持打开，请截图上方错误信息。", [
                "启动器   %s" % os.path.join(data_dir, "launcher.log"),
                "后端输出 %s" % os.path.join(data_dir, "backend_console.log"),
                "业务日志 %s" % os.path.join(BACKEND_DIR, "logs", "app.log"),
                "数据库   %s" % os.path.join(data_dir, "mysql_error.log"),
            ])
        ui.goodbye()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
