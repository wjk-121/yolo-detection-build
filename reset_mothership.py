# -*- coding: utf-8 -*-
"""一键把母版重置为「干净绿色打包源」

无论母版被怎么污染过，运行本脚本都能还原成：
  - app/          从开发目录(yolo-detection-console)按白名单重新取【最新】代码（彻底干净，
                  models_lib 只取 PRESET_MODELS 预装权重，pretrained_models 保持空目录）
  - 部署层文件    从 build/assets/ 重新覆盖（launcher_portable.py / config.env / 启动.bat ...）
  - data/         重置为纯净空库（删 mysql/、凭据、日志、instance.json，只留占位 txt）
  - app 占位目录  重新建好空 uploads/logs/runs/datasets/reports/pretrained_models

本脚本只重置「母版(打包源)」本身；是否重新编译 exe 由 --rebuild-exe 控制。

用法：
  python reset_mothership.py                  # 快速重置（重取代码 + 重置 data，不动 runtime/mysql）
  python reset_mothership.py --full           # 核选项：连 runtime(约4GB)/mysql 也整体重建
  python reset_mothership.py --rebuild-exe    # 重置后顺带重新编译 YOLO-Detection-Setup.exe
  python reset_mothership.py --rebuild-exe --version 1.0.2
  python reset_mothership.py --src 其他开发目录  # 指定源码（默认构建目录同级 yolo-detection-console）

设计要点（与启动器同一条安全边界）：
  - 停库只对 instance.json 记录的本包端口发 SHUTDOWN，绝不按 PID 强杀，避免误伤系统 3306。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

BUILD_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BUILD_DIR)
import build_portable as b

PLACEHOLDER = "请勿删除本目录.txt"


def log(msg=""):
    print(msg, flush=True)


# ---------------------------------------------------------------- 安全停库
def stop_bundled_mysql(stage_dir):
    """只对母版 instance.json 记录的本包端口发 SHUTDOWN，绝不按 PID 强杀。"""
    data_dir = os.path.join(stage_dir, "data")
    instance_file = os.path.join(data_dir, "instance.json")
    if not os.path.isfile(instance_file):
        return
    try:
        with open(instance_file, encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return
    if info.get("db_mode") != "bundled":
        return
    port = info.get("db_port")
    if not port:
        return
    pw = ""
    pw_file = os.path.join(data_dir, "db_credential.txt")
    if os.path.isfile(pw_file):
        try:
            pw = open(pw_file, encoding="utf-8").read().strip()
        except OSError:
            pass
    py = os.path.join(stage_dir, "runtime", "python.exe")
    if os.path.isfile(py):
        code = (
            "import pymysql,sys\n"
            "try:\n"
            "  c=pymysql.connect(host='127.0.0.1',port=%d,user='root',password=%r,connect_timeout=3)\n"
            "  c.cursor().execute('SHUTDOWN'); c.close(); print('SHUTDOWN_OK')\n"
            "except Exception as e:\n"
            "  print('SHUTDOWN_FAIL', repr(e))\n"
        ) % (int(port), pw)
        try:
            r = subprocess.run([py, "-c", code], capture_output=True, text=True,
                               errors="replace", timeout=20)
            for line in (r.stdout or "").splitlines():
                if "SHUTDOWN" in line:
                    log("      %s" % line)
        except Exception as e:
            log("      [提示] SHUTDOWN 子进程异常：%s" % e)
    for _ in range(20):
        try:
            import socket
            s = socket.socket()
            s.settimeout(0.3)
            s.connect(("127.0.0.1", int(port)))
            s.close()
        except OSError:
            return
        time.sleep(0.5)
    log("      [提示] 端口 %s 仍有进程未退出，删除 data/ 时若被锁请先手动点「停止.bat」" % port)


# ---------------------------------------------------------------- 重置 data
def reset_data(stage_dir):
    data_dir = os.path.join(stage_dir, "data")
    os.makedirs(data_dir, exist_ok=True)
    log("[1/3] 重置 data/ 为纯净空库")
    stop_bundled_mysql(stage_dir)
    for name in os.listdir(data_dir):
        if name == PLACEHOLDER:
            continue
        p = os.path.join(data_dir, name)
        try:
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.remove(p)
            log("      删除 %s" % name)
        except OSError as e:
            log("      [警告] 无法删除 %s：%s（可能被锁，请先停止数据库再运行本脚本）" % (name, e))
    with open(os.path.join(data_dir, PLACEHOLDER), "w", encoding="utf-8") as f:
        f.write("本目录存放数据库、上传文件和会话密钥。\n升级或重装程序时请保留此目录，否则数据会丢失。\n")
    log("      仅保留占位 %s" % PLACEHOLDER)


# ---------------------------------------------------------------- 重取代码
def repull_app(stage_dir, src):
    app_dir = os.path.join(stage_dir, "app")
    log("[2/3] 从开发目录重新取最新代码 -> app/（白名单，先清空旧 app/）")
    if os.path.isdir(app_dir):
        shutil.rmtree(app_dir, ignore_errors=True)
    os.makedirs(app_dir, exist_ok=True)
    include = list(b.SRC_WHITELIST) + list(b.SRC_EXTRA_INCLUDE)
    for entry in include:
        s = os.path.join(src, entry)
        if not os.path.exists(s):
            log("      ⚠ 取码条目缺失，跳过：%s" % entry)
            continue
        d = os.path.join(app_dir, entry)
        if os.path.isdir(s):
            if entry == "backend":
                b.robocopy(s, d, xd=b.BACKEND_XD, xf=b.BACKEND_XF)
            elif entry == "models_lib":
                # 只取预装权重，开发机上其它 .pt 不随包（与 build_portable.step_stage 同口径）
                b.robocopy(s, d, files=b.PRESET_MODELS)
            else:
                b.robocopy(s, d, xd=["__pycache__"], xf=["*.pyc", "*.pyo", ".secret_key"])
        else:
            b.robocopy(src, app_dir, files=[entry])
    n = b.purge_runtime_artifacts(app_dir)
    if n:
        log("      兜底清理运行时产物 %d 项" % n)
    # 权重收敛：确保 models_lib 只有 PRESET_MODELS、pretrained_models 保持空目录
    n_rm, n_cp = b.sync_preset_weights(app_dir)
    log("      [权重] 清理 %d 项、补拷 %d 项；预装 %s｜pretrained_models：%s"
        % (n_rm, n_cp, "、".join(b.PRESET_MODELS) or "（无）",
           "空目录（不随包）" if not b.INCLUDE_PRETRAINED else "随包"))
    # 重建运行期空占位目录 + 清 backend 历史日志
    for sub in ("images", "videos", "boxes", "tmp"):
        os.makedirs(os.path.join(app_dir, "backend", "uploads", sub), exist_ok=True)
    for sub in ("logs", "runs"):
        os.makedirs(os.path.join(app_dir, "backend", sub), exist_ok=True)
    for sub in ("datasets", "runs", "reports", "pretrained_models"):
        os.makedirs(os.path.join(app_dir, sub), exist_ok=True)
    logs_dir = os.path.join(app_dir, "backend", "logs")
    if os.path.isdir(logs_dir):
        for name in os.listdir(logs_dir):
            if name.lower().endswith(".log"):
                try:
                    os.remove(os.path.join(logs_dir, name))
                except OSError:
                    pass
    log("      app/ 已重置为开发目录最新代码（%s）" % b.human(b.dir_size(app_dir)))


# ---------------------------------------------------------------- 还原部署层
def recopy_assets(stage_dir):
    log("[3/3] 从 build/assets/ 覆盖部署层文件（launcher_portable.py/config.env/启动.bat...）")
    for name in os.listdir(b.ASSETS_DIR):
        src = os.path.join(b.ASSETS_DIR, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(stage_dir, name))
    log("      部署层已还原为正版")


def read_last_version():
    iss = os.path.join(BUILD_DIR, "installer.iss")
    if os.path.isfile(iss):
        try:
            for line in open(iss, encoding="utf-8-sig"):
                if line.startswith("AppVersion="):
                    return line.split("=", 1)[1].strip()
        except OSError:
            pass
    return b.DEFAULT_VERSION


def main():
    ap = argparse.ArgumentParser(description="一键把母版重置为干净绿色打包源")
    ap.add_argument("--src", default=b.DEFAULT_SRC,
                    help="源码（开发测试目录）根路径；默认 %(default)s")
    ap.add_argument("--full", action="store_true",
                    help="核选项：连 runtime(约4GB)/mysql 也整体重建（默认只重取代码+重置 data）")
    ap.add_argument("--rebuild-exe", action="store_true",
                    help="重置后顺带重新编译 YOLO-Detection-Setup.exe")
    ap.add_argument("--version", default=None,
                    help="配合 --rebuild-exe 使用；默认读取上次构建版本(installer.iss 的 AppVersion)")
    args = ap.parse_args()

    src = b.resolve_src(args.src)
    b.PROJECT_DIR = src
    log("开发目录：%s" % src)
    log("母版目录：%s" % b.STAGE_DIR)
    log("=" * 62)

    if args.full:
        log("【--full】核选项：整体重建母版（含 runtime/mysql，约 4GB，请耐心等待）")
        b.step_stage(force=True)
        log("=" * 62)
        # step_stage 不会重置 data/，这里补一刀
        reset_data(b.STAGE_DIR)
    else:
        reset_data(b.STAGE_DIR)        # 先停库 + 清 data
        repull_app(b.STAGE_DIR, src)   # 再重取代码
        recopy_assets(b.STAGE_DIR)     # 后还原部署层

    log("=" * 62)
    log("母版已重置为干净绿色打包源")
    log("  app/     : 开发目录最新代码（白名单干净拷贝，权重仅 PRESET_MODELS）")
    log("  data/    : 纯净空库（仅占位 txt，客户首启自初始化）")
    log("  部署层   : build/assets/ 正版")
    log("注意：母版已干净，但仍需编译才会产出新 exe ——")
    if args.rebuild_exe:
        ver = args.version or read_last_version()
        log("开始编译安装包（版本 %s）..." % ver)
        b.step_installer(version=ver)
        log("=" * 62)
        log("已重新编译：build/dist/YOLO-Detection-Setup.exe")
    else:
        log("  如需出 exe，追加 --rebuild-exe（默认版本 %s）" % read_last_version())
    return 0


if __name__ == "__main__":
    sys.exit(main())
