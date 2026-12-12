# -*- coding: utf-8 -*-
"""母版冒烟测试：完整跑一遍「首次启动 -> 初始化数据库 -> 建表 -> Web 可访问 -> 停止」。

用 YOLO_DATA_DIR 把测试数据放到独立的纯英文临时目录，不污染交付母版。
安装路径本身含中文，因此这个测试同时验证了 junction 路径兼容方案。
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

BUILD = os.path.dirname(os.path.abspath(__file__))
STAGE = os.path.join(BUILD, "dist", "YOLO-Detection")
PY = os.path.join(STAGE, "runtime", "python.exe")
LAUNCHER = os.path.join(STAGE, "launcher_portable.py")
LOG = os.path.join(BUILD, "smoke_run.log")
CREATE_NEW_PROCESS_GROUP = 0x00000200


def port_open(port, timeout=0.4):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex(("127.0.0.1", int(port))) == 0


def http_get(port, path, timeout=8):
    # 显式禁用代理，避免构建机注入的 http_proxy 把 127.0.0.1 请求转走
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open("http://127.0.0.1:%d%s" % (int(port), path), timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def read_log():
    try:
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            return f.read()[-5000:]
    except OSError:
        return ""


def main():
    global STAGE, PY, LAUNCHER
    if "--stage" in sys.argv:
        STAGE = sys.argv[sys.argv.index("--stage") + 1]
        PY = os.path.join(STAGE, "runtime", "python.exe")
        LAUNCHER = os.path.join(STAGE, "launcher_portable.py")
    if not os.path.isfile(PY) or not os.path.isfile(LAUNCHER):
        print("母版不存在，请先执行 build_portable.py --step stage")
        return 1

    data_dir = tempfile.mkdtemp(prefix="yolo_smoke_")
    print("[环境] 测试用数据目录：%s" % data_dir)
    print("[环境] 安装路径含中文：%s" % any(ord(c) > 127 for c in STAGE))

    cfg_path = os.path.join(STAGE, "config.env")
    with open(cfg_path, "r", encoding="utf-8") as f:
        original_cfg = f.read()
    with open(cfg_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(original_cfg.replace("OPEN_BROWSER=1", "OPEN_BROWSER=0"))

    env = os.environ.copy()
    env["YOLO_DATA_DIR"] = data_dir
    # 中文安装路径下 mysqld 的 datadir 位于 C:\ProgramData 的固定哈希目录，
    # 不隔离会复用历次测试留下的旧库，导致「首次安装」验证失真。
    env["YOLO_MYSQL_WORK_TAG"] = os.path.basename(data_dir)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = None
    try:
        with open(LOG, "w", encoding="utf-8") as lf:
            proc = subprocess.Popen([PY, LAUNCHER], cwd=STAGE, stdout=lf,
                                    stderr=subprocess.STDOUT, env=env,
                                    creationflags=CREATE_NEW_PROCESS_GROUP)
        print("[启动] 启动器 PID = %d（首次初始化约 20~40 秒）" % proc.pid)

        instance_file = os.path.join(data_dir, "instance.json")
        deadline = time.time() + 300
        while time.time() < deadline:
            web = None
            if os.path.isfile(instance_file):
                try:
                    with open(instance_file, "r", encoding="utf-8") as f:
                        web = json.load(f).get("web_port")
                except (OSError, ValueError):
                    pass
            if web and port_open(web):
                break
            if proc.poll() is not None:
                print("[失败] 启动器提前退出：\n" + read_log())
                return 1
            time.sleep(1)
        else:
            print("[失败] 300 秒内服务未就绪：\n" + read_log())
            return 1

        with open(instance_file, "r", encoding="utf-8") as f:
            info = json.load(f)
        web_port, db_port = info["web_port"], info["db_port"]
        print("[就绪] Web=%s  便携数据库=%s（模式 %s）" % (web_port, db_port, info["db_mode"]))
        for line in read_log().splitlines():
            if "默认模型" in line or "管理员手机号" in line:
                print("[启动器] " + line.strip())

        try:
            status, body = http_get(web_port, "/api/version")
            print("[接口] GET /api/version -> %s %s" % (status, body[:160]))
        except Exception as e:  # noqa: BLE001
            print("[接口] /api/version 不可用（非致命）：%s" % e)

        status, html = http_get(web_port, "/")
        print("[页面] GET / -> %s，%d 字节，标题含 YOLO: %s"
              % (status, len(html), "YOLO" in html))
        if status != 200 or len(html) < 10000:
            raise RuntimeError("首页返回异常")

        with open(os.path.join(data_dir, "db_credential.txt"), "r", encoding="utf-8") as f:
            password = f.read().strip()
        # 用交付 runtime 的 python（PY）做数据库校验：与后端同环境，且不受本机验证
        # 环境是否装有 pymysql 影响（此前在本脚本进程直接 import pymysql，本机未激活
        # yolo26 时会误报 No module named 'pymysql'）。密码经环境变量传入，避免注入。
        probe_env = dict(os.environ)
        probe_env["YOLO_DB_PW"] = password
        probe_env["YOLO_DB_PORT"] = str(int(db_port))
        probe_code = (
            "import os, json, time, pymysql\n"
            "pw=os.environ['YOLO_DB_PW']; port=int(os.environ['YOLO_DB_PORT'])\n"
            "conn=pymysql.connect(host='127.0.0.1',port=port,user='root',password=pw,"
            "database='yolo_console',connect_timeout=5,autocommit=True)\n"
            "try:\n"
            "  with conn.cursor() as cur:\n"
            "    cur.execute('SHOW TABLES'); tables=[r[0] for r in cur.fetchall()]\n"
            "    cur.execute('SELECT COUNT(*) FROM models WHERE is_current=1'); cc=cur.fetchone()[0]\n"
            "    cur.execute('SELECT file_name FROM models WHERE is_current=1'); cm=cur.fetchone()\n"
            "    admin=None\n"
            "    for _ in range(40):\n"
            "      with conn.cursor() as c2:\n"
            "        c2.execute('SELECT username,phone,user_code FROM users ORDER BY id LIMIT 1'); admin=c2.fetchone()\n"
            "      if admin and (admin[1] or ''): break\n"
            "      time.sleep(1)\n"
            "  print(json.dumps({'tables':tables,'cc':cc,'cm':cm[0] if cm else None,'admin':list(admin) if admin else None},ensure_ascii=False))\n"
            "finally:\n"
            "  conn.close()\n"
        )
        rp = subprocess.run([PY, "-c", probe_code], capture_output=True, text=True,
                            timeout=90, env=probe_env)
        if rp.returncode != 0:
            raise RuntimeError("数据库校验失败：\n" + (rp.stderr or rp.stdout or "")[-1500:])
        out = json.loads(rp.stdout.strip().splitlines()[-1])
        tables = out["tables"]
        current_count = out["cc"]
        current_model = (out["cm"],) if out["cm"] is not None else None

        expected_phone = ""
        expected_model = ""
        for line in original_cfg.splitlines():
            line = line.strip()
            if line.startswith("ADMIN_PHONE="):
                expected_phone = line.split("=", 1)[1].strip()
            elif line.startswith("DEFAULT_MODEL="):
                expected_model = line.split("=", 1)[1].strip()
        # 启动器是在 Web 端口就绪之后才写入手机号的，子进程内已轮询等待，避免竞态
        admin_row = out["admin"]
        actual_phone = (admin_row[1] if admin_row else None) or ""
        print("[手机号] 管理员 %s 的 phone = %r（config.env 配置 %r）"
              % (admin_row[0] if admin_row else "?", actual_phone, expected_phone))
        if expected_phone and actual_phone != expected_phone:
            raise RuntimeError("ADMIN_PHONE 预置失败：期望 %s，实际 %r"
                               % (expected_phone, actual_phone))
        # 管理员 user_code（8 位用户编号）必须在首启即写入，否则前端个人资料页
        # 只显示「ID: 1」、用户列表显示「—」，属显示不全（2026-11-12 修复）。
        actual_code = (admin_row[2] if admin_row else None) or ""
        code_ok = len(actual_code) == 8 and actual_code.isdigit() and actual_code[0] != "0"
        print("[用户编号] 管理员 %s 的 user_code = %r（8 位数字=%s）"
              % (admin_row[0] if admin_row else "?", actual_code, code_ok))
        if not code_ok:
            raise RuntimeError("管理员 user_code 缺失或非法：%r（首启必须预置 8 位数字编号）"
                               % actual_code)
        print("[模型] 首次默认当前模型 = %s（config.env 配置 %r，is_current=1 共 %s 行）"
              % (current_model[0] if current_model else "无",
                 expected_model, current_count))
        if expected_model and (not current_model
                               or current_model[0] != expected_model):
            raise RuntimeError("DEFAULT_MODEL 预置失败：期望 %s，实际 %r"
                               % (expected_model,
                                  current_model[0] if current_model else None))
        if current_count != 1:
            raise RuntimeError("is_current=1 的行数应为 1，实际 %s" % current_count)

        print("[隔离] 3306 端口：%s ｜ 便携版实际使用 %s，未占用 3306"
              % ("被系统占用" if port_open(3306) else "空闲", db_port))
        print()
        print("=== 冒烟测试通过：母版可脱离 Conda 独立运行 ===")
        return 0
    except Exception as e:  # noqa: BLE001
        print("[失败] %s" % e)
        print("\n--- 启动器日志 ---\n" + read_log())
        return 1
    finally:
        try:
            subprocess.run([PY, LAUNCHER, "--stop"], cwd=STAGE, env=env,
                           capture_output=True, timeout=60)
        except Exception:
            pass
        if proc and proc.poll() is None:
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
        with open(cfg_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(original_cfg)
        print("[清理] 已还原 config.env；测试数据保留在 %s（不进入交付包）" % data_dir)


if __name__ == "__main__":
    sys.exit(main())
