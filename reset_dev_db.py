# -*- coding: utf-8 -*-
"""
reset_dev_db.py — 一键清理「开发机」系统 3306 的 yolo_console 测试库
====================================================================

用途
----
开发自测时会在系统 MySQL(3306) 的 yolo_console 库里堆大量检测记录 / 用户 / 模型
等测试数据，并且 MySQL 8.0 的自增计数器是持久化的——光用 DELETE 删不掉 "大数字"
(自增 id 仍停在曾达到过的最大值+1)。本脚本用 DROP + CREATE 把整库重建，让自增计数
器归零，并自动重建表结构 + arm_config 单行种子，回到干净初始态。

同时清理「跟着库一起失效的磁盘文件」
------------------------------------
检测原图/原视频/框数据、反馈图、用户头像、训练输出与训练报告，都是靠数据库记录
才能被页面找到的。库一删，这些文件立刻变成孤儿（页面看不见、却还占着磁盘），
只能等下次启动的「开机孤儿回收」慢慢补删；头像更特殊——开机回收压根不扫 avatars
目录，不清就永远留着。后端日志（backend/logs）不靠数据库记录引用，但属于本次测试的
运行痕迹，一并清掉才能让开发机彻底回到干净态。所以本脚本在删库之后会把它们一并
清空——**一次重置 = 库和文件一起回到干净态**，不用再等开机回收。想保留文件请加
--keep-files。

⚠ 重要区分
----------
- 本脚本只动 **开发机系统 3306** 的 yolo_console 库，与「打包用的随包 3307 便携库」
  完全隔离，绝不碰 3307，更不碰系统其他数据库。
- 不是客户机/打包库的重置工具；客户机数据重置请用安装程序卸载时的「清除数据」选项。
- 默认连接参数 127.0.0.1:3306 / root / root，与 yolo-detection-console/backend/config.py
  的默认值一致。若你的开发库密码不同，用 --password 覆盖。

安全机制
--------
- DROP DATABASE 是破坏性操作，默认**只打印将要做什么、并不真正执行**；必须显式传
  --yes 才会真删。预演会同时列出将被清理的文件数量与占用空间。
- 文件清理只发生在下列固定目录内部（不会碰 models_lib / pretrained_models / datasets）：
  backend/uploads/{images,videos,boxes,tmp,feedback,avatars}、backend/logs/、runs/、reports/。
- 库名做白名单校验（只允许 [A-Za-z0-9_]），杜绝 SQL 标识符注入。

用法
----
    python reset_dev_db.py              # 预演：打印将清理的库与文件，不动手
    python reset_dev_db.py --yes        # 真正清理（库 + 运行期文件）
    python reset_dev_db.py --yes --keep-files   # 只清库，保留磁盘文件
    python reset_dev_db.py --yes --port 3307    # (不推荐) 仅示范：指向别的端口

说明：本脚本会自动挑选一个带 pymysql 的解释器（优先 build/dist/YOLO-Detection/
runtime/python.exe，其次 conda 的 yolo26 环境），所以你无需手动激活任何环境。
"""
import os
import sys
import shutil
import argparse
import subprocess

BUILD_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.normpath(
    os.path.join(BUILD_DIR, "..", "yolo-detection-console", "backend")
)
PROJECT_DIR = os.path.dirname(BACKEND_DIR)

# 候选解释器：优先随包 runtime（必带 pymysql），其次开发用的 conda yolo26 环境。
PY_CANDIDATES = [
    os.path.join(BUILD_DIR, "dist", "YOLO-Detection", "runtime", "python.exe"),
    r"C:\Users\WJK-PC\anaconda3\envs\yolo26\python.exe",
]

# 与数据库记录一一对应的运行期产物（删库后没有任何记录再引用它们）。
# 只清目录内容、保留目录本身；models_lib / pretrained_models / datasets 绝不在此列。
#
# 【头像为什么必须在这里】
# 头像文件是 u{用户id}.png/jpeg，路径记在 users.avatar_url 里。库一删，
# avatar_url 全部消失，头像文件就成孤儿了。而后端「开机孤儿回收」只扫
# images/videos/boxes/feedback，不扫 avatars，所以这些头像靠后端永远清不掉。
# 正常删号会走 _purge_user_private_data() 顺手删头像，但清库脚本是直接 DROP
# DATABASE，根本不走删号逻辑，所以必须在这里显式把 avatars 一起清掉。
FILE_TARGETS = [
    ("检测原图", os.path.join(BACKEND_DIR, "uploads", "images")),
    ("检测原视频", os.path.join(BACKEND_DIR, "uploads", "videos")),
    ("框数据", os.path.join(BACKEND_DIR, "uploads", "boxes")),
    ("下载临时产物", os.path.join(BACKEND_DIR, "uploads", "tmp")),
    ("反馈截图", os.path.join(BACKEND_DIR, "uploads", "feedback")),
    ("用户头像", os.path.join(BACKEND_DIR, "uploads", "avatars")),
    ("后端日志", os.path.join(BACKEND_DIR, "logs")),
    ("训练输出", os.path.join(PROJECT_DIR, "runs")),
    ("训练报告", os.path.join(PROJECT_DIR, "reports")),
]


def _best_python():
    for p in PY_CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def _reexec_with_best_python():
    """若当前解释器不是「带 pymysql 的最佳解释器」，用子进程重跑自身并继承本进程环境。"""
    best = _best_python()
    if best and os.path.normcase(os.path.abspath(best)) != os.path.normcase(
        os.path.abspath(sys.executable)
    ):
        # 当前进程已设好的 os.environ(YOLO_DB_*) 会被子进程继承
        cmd = [best, os.path.abspath(__file__)] + sys.argv[1:]
        proc = subprocess.run(cmd)
        sys.exit(proc.returncode)


def _sanitize_db_name(name):
    if not all(c.isalnum() or c == "_" for c in name):
        sys.exit("[致命] 库名只能含字母/数字/下划线：%r" % name)


def _assert_inside_project(path):
    """兜底防护：只允许清 PROJECT_DIR 内部的目录，防止路径被改成别处。"""
    rp = os.path.realpath(path)
    base = os.path.realpath(PROJECT_DIR)
    if not (rp == base or rp.startswith(base + os.sep)):
        sys.exit("[致命] 拒绝清理项目目录之外的路径：%s" % path)


def _scan_dir(path):
    """统计目录内文件数与总字节（递归）。"""
    files = 0
    total = 0
    if not os.path.isdir(path):
        return files, total
    for root, _dirs, names in os.walk(path):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(root, n))
                files += 1
            except OSError:
                pass
    return files, total


def _clear_dir(path):
    """清空目录内容（目录本身保留）。

    返回 (删除文件数, 释放字节, 失败数, 失败样例)。
    子目录（如 uploads/feedback/<用户id>/、runs/<任务名>/）整体递归删除。
    """
    deleted = freed = failed = 0
    samples = []
    if not os.path.isdir(path):
        return deleted, freed, failed, samples
    for name in os.listdir(path):
        p = os.path.join(path, name)
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                n, size = _scan_dir(p)
                shutil.rmtree(p)
                deleted += n
                freed += size
            else:
                size = os.path.getsize(p)
                os.remove(p)
                deleted += 1
                freed += size
        except Exception as e:  # noqa: BLE001 - 单个文件失败不影响其余文件
            failed += 1
            if len(samples) < 3:
                samples.append("%s(%s)" % (name, type(e).__name__))
    return deleted, freed, failed, samples


def _mb(n):
    return "%.1f MB" % (n / 1024 / 1024)


def main():
    parser = argparse.ArgumentParser(
        description="一键清理开发机系统 3306 的 yolo_console 测试库（自增归零 + 清孤儿文件）"
    )
    parser.add_argument("--host", default="127.0.0.1", help="MySQL 主机，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=3306, help="MySQL 端口，默认 3306（开发库）")
    parser.add_argument("--user", default="root", help="MySQL 用户，默认 root")
    parser.add_argument("--password", default="root", help="MySQL 密码，默认 root")
    parser.add_argument("--db", default="yolo_console", help="数据库名，默认 yolo_console")
    parser.add_argument(
        "--keep-files",
        action="store_true",
        help="只删库，保留 uploads/runs/reports 里的磁盘文件（默认一并清理）",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="确认执行 DROP DATABASE（不加此参数只预演、不真正删除）",
    )
    args = parser.parse_args()

    _sanitize_db_name(args.db)

    # 必须在 import config/db 之前把连接参数注入环境变量，否则 config 在导入期就定死了默认值
    os.environ["YOLO_DB_HOST"] = args.host
    os.environ["YOLO_DB_PORT"] = str(args.port)
    os.environ["YOLO_DB_USER"] = args.user
    os.environ["YOLO_DB_PASSWORD"] = args.password
    # 库名也要注入：init_db() 建表用的是 config.DB_NAME，不注入会出现
    # 「DROP 了 --db 指定的库，却把空库建回 yolo_console」的两处不一致。
    os.environ["YOLO_DB_NAME"] = args.db

    # 确保运行在带 pymysql 的解释器上
    try:
        import pymysql  # noqa: F401
    except ImportError:
        _reexec_with_best_python()
        sys.exit("[致命] 找不到带 pymysql 的 Python 解释器，请确认 build/dist 已构建或 conda yolo26 存在")

    print("=" * 64)
    print("  开发机测试库清理工具")
    print("  目标：%s:%d / 用户 %s / 库 %s" % (args.host, args.port, args.user, args.db))
    print("  注意：本脚本只动开发机 MySQL(默认3306)，与打包 3307 便携库隔离")
    print("=" * 64)

    # 0) 先统计要清的文件（只读，预演与执行都要用）
    file_stats = []
    total_files = total_bytes = 0
    for label, path in FILE_TARGETS:
        _assert_inside_project(path)
        n, size = _scan_dir(path)
        file_stats.append((label, path, n, size))
        total_files += n
        total_bytes += size

    # 1) 连管理端口（不指定库），确认库存在并准备 DROP
    try:
        conn = pymysql.connect(
            host=args.host, port=args.port, user=args.user,
            password=args.password, connect_timeout=10,
        )
    except Exception as e:
        sys.exit("[致命] 无法连接 MySQL(%s:%d)：%s —— 确认 mysqld 已启动且账号密码正确"
                 % (args.host, args.port, e))

    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s",
                (args.db,),
            )
            exists = cur.fetchone() is not None
            if not exists:
                print("[提示] 库 %s 不存在，无需清理；将继续确保库与表结构存在。" % args.db)
            elif not args.yes:
                print("[预演] 将 DROP DATABASE `%s`（连同所有测试数据与自增计数）。"
                      % args.db)
            else:
                print("[执行] DROP DATABASE IF EXISTS `%s` ..." % args.db)
                cur.execute("DROP DATABASE IF EXISTS `%s`" % args.db)
                conn.commit()
                print("[执行] 已删除。")

    finally:
        # 注意：只在这里关一次。以前在预演分支里先 conn.close() 再走 finally，
        # 会触发 pymysql 的 "Already closed" 异常（不带 --yes 直接报错的原因）。
        conn.close()

    if not args.yes:
        # 预演：把「会跟着一起清掉的文件」也列清楚，方便判断是否要加 --keep-files
        if args.keep_files:
            print("[预演] 磁盘文件：--keep-files 已指定，将全部保留。")
        elif total_files:
            print("[预演] 同时清理下列「随库一起失效」的运行期文件：")
            for label, _path, n, size in file_stats:
                if n:
                    print("       %-12s %6d 个 / %s" % (label, n, _mb(size)))
            print("       %-12s %6d 个 / %s" % ("合计", total_files, _mb(total_bytes)))
            print("       models_lib / pretrained_models / datasets 不动，无需担心权重和数据集。")
        else:
            print("[预演] 磁盘上没有需要清理的运行期文件。")
        print("[预演] 加 --yes 才会真正执行。未做任何改动，安全退出。")
        return

    # 2) 清磁盘：库已经删除，这些文件不会再被任何记录引用
    if args.keep_files:
        print("[执行] 磁盘文件：--keep-files 已指定，跳过清理。")
    else:
        print("[执行] 清理运行期文件 ...")
        done_files = done_bytes = failed_all = 0
        for label, path, n, size in file_stats:
            if not n:
                continue
            d, freed, failed, samples = _clear_dir(path)
            done_files += d
            done_bytes += freed
            failed_all += failed
            line = "       %-12s 删除 %d 个 / %s" % (label, d, _mb(freed))
            if failed:
                line += "，失败 %d 个（如 %s）" % (failed, "、".join(samples))
            print(line)
        print("[执行] 文件清理完成：共删除 %d 个 / %s，失败 %d 个。"
              % (done_files, _mb(done_bytes), failed_all))

    # 3) 重建库 + 表结构 + arm_config 单行种子（复用后端 init_db，保证与生产一致）
    if BACKEND_DIR not in sys.path:
        sys.path.insert(0, BACKEND_DIR)
    import db  # noqa: E402  (此时 YOLO_DB_* 已注入)

    print("[执行] 调用 init_db() 重建库与表结构 + arm_config 种子 ...")
    db.init_db()
    print("[执行] 完成。")

    # 4) 校验：列出各表行数与自增当前值（干净种子态证据）
    conn = pymysql.connect(
        host=args.host, port=args.port, user=args.user,
        password=args.password, database=args.db, connect_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT TABLE_NAME FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME",
                (args.db,),
            )
            tables = [r[0] for r in cur.fetchall()]
            print("")
            print("[校验] 共 %d 张表：" % len(tables))
            for t in tables:
                cur.execute("SELECT COUNT(*) FROM `%s`" % t)
                cnt = cur.fetchone()[0]
                cur.execute(
                    "SELECT AUTO_INCREMENT FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s",
                    (args.db, t),
                )
                ai = cur.fetchone()[0]
                flag = "  <- 种子" if cnt else ""
                print("   %-20s 行数=%-4s 下一个id将分配=%s%s"
                      % (t, cnt, ai, flag))
    finally:
        conn.close()

    print("")
    print("[完成] 开发机 3306 的 %s 已回到干净初始态（自增归零、孤儿文件已清）。" % args.db)
    print("[提示] 下次启动 yolo-detection-console/启动后端.bat 时，")
    print("        init_models_db() 会自动补回默认模型（config.DEFAULT_MODEL）；")
    print("        管理员账号不再自动创建，首次打开网页时按初始化页提示自己填写手机号和密码。")
    print("        若后端此刻还开着，请先关掉再重启 —— 它手里的连接指向已删除的旧库。")
    print("        客户端/打包库不受影响；若只想清库保留文件，用 --keep-files。")


if __name__ == "__main__":
    main()
