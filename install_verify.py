# -*- coding: utf-8 -*-
"""安装包闭环验证：静默安装 -> 检查文件 -> 从安装目录跑冒烟测试 -> 静默卸载。

验证的是用户真正拿到的那个 setup.exe，而不是构建母版。
"""
import os
import subprocess
import sys

BUILD = os.path.dirname(os.path.abspath(__file__))
SETUP = os.path.join(BUILD, "dist", "YOLO-Detection-Setup.exe")
TARGET = r"D:\YOLO-Detection-Test"
LOG = r"D:\inno_install_test.log"

REQUIRED = [
    "启动.bat", "停止.bat", "config.env", "使用说明.txt", "launcher_portable.py",
    "bootstrap_defaults.py", "uninstall_cleanup.py",
    r"app\index.html", r"app\backend\entry.pyc",
    r"app\models_lib", r"app\pretrained_models",
    r"runtime\python.exe", r"runtime\mysql\bin\mysqld.exe",
]


def main():
    if not os.path.isfile(SETUP):
        print("缺少安装包：%s" % SETUP)
        return 1
    print("[1/4] 静默安装 %.1f GB 的安装包（约 2-5 分钟）..."
          % (os.path.getsize(SETUP) / 1024 ** 3), flush=True)
    try:
        r = subprocess.run(
            [SETUP, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-",
             "/DIR=" + TARGET, "/LOG=" + LOG],
            capture_output=True, text=True, errors="replace", timeout=1800)
        print("      安装程序退出码 = %s" % r.returncode, flush=True)
        if r.returncode != 0:
            print((r.stdout or "")[-1500:], (r.stderr or "")[-1500:])
    except subprocess.TimeoutExpired:
        print("      安装超时")
        return 1

    installed = None
    for c in (TARGET, r"D:\YOLO-Detection", r"C:\YOLO-Detection"):
        if os.path.isfile(os.path.join(c, "启动.bat")):
            installed = c
            break
    if not installed:
        print("      找不到安装后的启动器。安装日志尾部：")
        try:
            with open(LOG, "r", encoding="utf-8", errors="replace") as f:
                print(f.read()[-2500:])
        except OSError:
            pass
        return 1
    print("      实际安装目录：%s" % installed, flush=True)

    print("[2/4] 检查关键文件", flush=True)
    missing = [p for p in REQUIRED if not os.path.exists(os.path.join(installed, p))]
    if missing:
        print("      缺失：%s" % missing)
        return 1
    print("      %d 个关键文件/目录齐全" % len(REQUIRED), flush=True)

    ok = False
    print("[3/4] 从安装目录启动完整冒烟测试", flush=True)
    try:
        r = subprocess.run([sys.executable, os.path.join(BUILD, "smoke_test.py"),
                            "--stage", installed],
                           capture_output=True, text=True, errors="replace", timeout=900)
        print(r.stdout[-4000:], flush=True)
        if r.returncode != 0:
            print("      冒烟测试失败：\n" + (r.stderr or "")[-2000:], flush=True)
        else:
            ok = True
    except subprocess.TimeoutExpired:
        print("      冒烟测试超时", flush=True)

    print("[4/4] 静默卸载 + 卸载残留检查", flush=True)
    import shutil
    # 冒烟测试把数据写到临时目录，这里放一个探针文件模拟用户真实运行数据，
    # 才能真正验证「保留数据」策略不会误删。
    probe = os.path.join(installed, "data", "_verify_probe.txt")
    os.makedirs(os.path.dirname(probe), exist_ok=True)
    with open(probe, "w", encoding="utf-8") as f:
        f.write("keep me\n")
    unins = os.path.join(installed, "unins000.exe")
    if os.path.isfile(unins):
        try:
            subprocess.run([unins, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                           capture_output=True, timeout=900)
            print("      卸载程序已执行", flush=True)
        except subprocess.TimeoutExpired:
            print("      卸载超时", flush=True)
    else:
        print("      未找到卸载程序 %s" % unins, flush=True)

    # 静默卸载按「保留数据」处理：安装文件清空，运行期缓存/日志清掉，
    # data\ 必须留下供下次重装复用。
    data_dir = os.path.join(installed, "data")
    pyc = []
    for base in (os.path.join(installed, "app"),
                 os.path.join(installed, "runtime")):
        if os.path.isdir(base):
            for dirpath, _dirnames, _files in os.walk(base):
                if os.path.basename(dirpath) == "__pycache__":
                    pyc.append(dirpath)
    logs = [os.path.join(data_dir, n) for n in
            ("launcher.log", "backend_console.log", "mysqld_console.log",
             "instance.json")]
    checks = [
        ("安装文件已删除", not os.path.isfile(os.path.join(installed, "启动.bat"))),
        ("data 目录已保留", os.path.isdir(data_dir)),
        ("用户数据探针仍在", os.path.isfile(probe)),
        ("__pycache__ 已清理", not pyc),
        ("运行日志/状态已清理", not any(os.path.isfile(p) for p in logs)),
    ]
    for name, good in checks:
        print("      %-22s %s" % (name, "OK" if good else "FAIL"), flush=True)
    uninstall_ok = all(g for _n, g in checks)

    # 「清除所有数据」分支：等价于用户在选项窗口勾选第二项后执行的清理
    helper = os.path.join(BUILD, "assets", "uninstall_cleanup.py")
    if os.path.isfile(helper):
        subprocess.run([sys.executable, helper, "--root", installed, "--purge"],
                       capture_output=True, text=True, errors="replace", timeout=180)
        purge_ok = not os.path.isdir(data_dir)
        print("      %-22s %s" % ("清除数据分支", "OK" if purge_ok else "FAIL"),
              flush=True)
        uninstall_ok = uninstall_ok and purge_ok
        # 只清自己创建的测试目录，绝不碰真实安装路径
        if os.path.basename(installed).endswith("-Test"):
            shutil.rmtree(installed, ignore_errors=True)

    print()
    if ok and uninstall_ok:
        print("=== 安装包闭环验证通过：安装即可运行，卸载干净且数据策略正确 ===")
        return 0
    print("=== 验证未通过（运行=%s 卸载=%s），请检查上方日志 ===" % (ok, uninstall_ok))
    return 1


if __name__ == "__main__":
    sys.exit(main())
