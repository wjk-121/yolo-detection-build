# -*- coding: utf-8 -*-
"""
版本号统一管理脚本 —— 「一个地方定义，五处自动同步」
================================================================================
【为什么要有这个脚本】
系统里有 5 处写着同一个版本号（现在是 20261213a1），分布在 3 个文件：
  1. backend/app.py     的 APP_VERSION —— 后端吐给前端比对用
  2. js/app.js          的 APP_VERSION —— 前端自己写死的号
  3. index.html 里 js/app.js?v=... —— 破浏览器缓存的查询串
  4. index.html 侧栏 #side-version 的 data-ver 属性
  5. index.html 侧栏 #side-version 的显示文字（JS 会用 APP_VERSION 重新渲染）
注意：CSS 不带 ?v= 版本戳（index.html 里是裸引用），靠后端 no-cache 回源，
      不在这五处里；js/data.js 的 ?v= 是更早的固定戳，也不要动。
以前改版本要手工改这 5 处，漏一处就会出问题：后端说新版本、前端还是旧号 →
页面每 5 秒自动硬刷新一次，永远停不下来（版本自检机制，见 app.js 的 _dlVersionCheck）。

现在的规矩：唯一真源是 <源码根>/VERSION 这个文件，里面就一行版本号。
要发新版，只改这一个文件，然后跑本脚本把号同步到那 5 处；打包前也会自动
校验 5 处是否一致，不一致直接拦下来不许出包。

【怎么用】
  python bump_version.py --check                 只检查 5 处是否和 VERSION 一致（不改文件）
  python bump_version.py --apply                 把 VERSION 的值写进 5 处
  python bump_version.py --set 20261213a1        一步到位：改 VERSION + 同步 5 处
  python bump_version.py --check --src <路径>     指定源码根目录（默认取同级 yolo-detection-console）

【注意】
- data.js?v=20261025z1c 是另一套号（数据文件自己的），不属于这 4 处，别动它。
- css/style.css 没带版本号查询串，也不在这 4 处里。
- 脚本用精确正则定位，每处必须改且只能改 1 个，否则报错退出，绝不用模糊替换。
================================================================================
"""
import os
import re
import sys
import argparse

# 构建目录 / 源码根目录（和 build_portable.py 同一套定位口径，不写死盘符）
BUILD_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SRC = os.path.normpath(os.path.join(BUILD_DIR, "..", "yolo-detection-console"))

# 版本真源文件名（放在源码根目录）
VERSION_FILE = "VERSION"

# -----------------------------------------------------------------------------
# 5 处版本号的定位规则（区块说明）
# 每一处用「正则」精确锁定，正则里用一个捕获组 (?P<v>...) 套住「版本号本身」，
# 替换时只换这个捕获组的内容、其他字符（前缀后缀）原样保留。
#   file  : 相对源码根的文件路径
#   name  : 人话说明，报错时告诉你哪处没对上
#   regex : 定位正则，必须恰好匹配 1 次，且必须含 (?P<v>...) 捕获组
# -----------------------------------------------------------------------------
VERSION_PATCHES = [
    {
        "file": "backend/app.py",
        "name": "后端 APP_VERSION 常量",
        # 形如：APP_VERSION = "20261124a5"（等号前后可能有空格）
        "regex": r'(APP_VERSION\s*=\s*")(?P<v>[^"]*)(")',
    },
    {
        "file": "js/app.js",
        "name": "前端 APP_VERSION 变量",
        # 形如：var APP_VERSION = "20261124a5";
        "regex": r'(var\s+APP_VERSION\s*=\s*")(?P<v>[^"]*)(")',
    },
    {
        "file": "index.html",
        "name": "index.html 里 app.js 的 ?v= 查询串",
        # 形如：<script src="js/app.js?v=20261124a5"></script>
        # 只认 app.js 这一条，绝不碰 data.js?v=20261025z1c
        "regex": r'(js/app\.js\?v=)(?P<v>[^"<]+)(")',
    },
    {
        "file": "index.html",
        "name": "侧栏 #side-version 的 data-ver 属性",
        # 形如：id="side-version" data-ver="20261124a5"
        "regex": r'(id="side-version"[^>]*?data-ver=")(?P<v>[^"]*)(")',
    },
    {
        "file": "index.html",
        "name": "侧栏 #side-version 的显示文字",
        # 形如：YOLO Console · 20261124a5</div>
        # 「·」是中点符号，前后有空格
        "regex": r'(YOLO Console\s*·\s*)(?P<v>[^<]*)(</div>)',
    },
]


def read_version_file(src):
    """读 VERSION 真源文件，返回去掉首尾空白的版本号字符串。
    文件不存在或内容为空都直接报错——没有真源就没法往下走。"""
    path = os.path.join(src, VERSION_FILE)
    if not os.path.isfile(path):
        raise RuntimeError("找不到版本真源文件：%s" % path)
    with open(path, "r", encoding="utf-8") as f:
        value = f.read().strip()
    if not value:
        raise RuntimeError("版本真源文件是空的：%s" % path)
    return value


def write_version_file(src, version):
    """把新版本号写回 VERSION 真源文件（覆盖写，只有一行）。"""
    path = os.path.join(src, VERSION_FILE)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(version.strip() + "\n")


def _read_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _write_text(path, text):
    # newline="" 保证不改动原文件已有的换行符风格（Windows 下通常是 \r\n）
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def check(src, verbose=True):
    """校验 5 处版本号是否都和 VERSION 一致。
    返回 (是否全部一致: bool, 问题列表: list[str])。
    只检查不改文件；任何一处对不上、找不到、或匹配到多处，都算不一致。"""
    expected = read_version_file(src)
    problems = []
    for p in VERSION_PATCHES:
        path = os.path.join(src, p["file"])
        if not os.path.isfile(path):
            problems.append("[%s] 文件不存在：%s" % (p["name"], path))
            continue
        text = _read_text(path)
        found = list(re.finditer(p["regex"], text))
        if len(found) != 1:
            problems.append("[%s] 期望匹配 1 处，实际 %d 处：" % (p["name"], len(found)))
            for m in found[:5]:
                problems.append("      " + m.group(0).strip()[:100])
            continue
        actual = found[0].group("v")
        if actual != expected:
            problems.append("[%s] 当前是 %r，应该是 %r" % (p["name"], actual, expected))
    ok = not problems
    if verbose:
        if ok:
            print("[版本校验] %d 条规则全部一致，版本号都是 %s" % (len(VERSION_PATCHES), expected))
        else:
            print("[版本校验] 发现 %d 处不一致：" % len(problems))
            for line in problems:
                print("  " + line)
    return ok, problems


def apply(src, version=None, verbose=True):
    """把 VERSION（或传入的 version）写进那 5 处。
    每处必须恰好匹配 1 次才替换，否则报错。返回实际改动处数。"""
    target = (version or read_version_file(src)).strip()
    changed = 0
    for p in VERSION_PATCHES:
        path = os.path.join(src, p["file"])
        if not os.path.isfile(path):
            raise RuntimeError("[%s] 文件不存在：%s" % (p["name"], path))
        text = _read_text(path)
        found = list(re.finditer(p["regex"], text))
        if len(found) != 1:
            raise RuntimeError("[%s] 期望匹配 1 处，实际 %d 处，已跳过不写" % (p["name"], len(found)))

        m = found[0]
        # 只替换捕获组 v 的内容，保留前后缀。用切片精确拼，避免 re.sub 的转义坑。
        start, end = m.span("v")
        new_text = text[:start] + target + text[end:]
        if new_text != text:
            _write_text(path, new_text)
            changed += 1
            if verbose:
                print("[版本注入] %s → %s" % (p["name"], target))
        elif verbose:
            print("[版本注入] %s 已是 %s，跳过" % (p["name"], target))
    return changed


def main():
    ap = argparse.ArgumentParser(description="版本号统一管理：一个真源，五处同步")
    ap.add_argument("--src", default=DEFAULT_SRC, help="源码根目录（默认同级 yolo-detection-console）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="只校验 5 处是否一致，不改文件")
    g.add_argument("--apply", action="store_true", help="把 VERSION 的值写进 5 处")
    g.add_argument("--set", dest="set_version", metavar="VER",
                   help="一步到位：先改 VERSION，再同步 5 处（例：20261213a1）")
    args = ap.parse_args()

    src = os.path.abspath(args.src)
    try:
        if args.check:
            ok, _ = check(src)
            return 0 if ok else 1
        if args.apply:
            apply(src)
            ok, _ = check(src)
            return 0 if ok else 1
        if args.set_version:
            write_version_file(src, args.set_version)
            print("[版本真源] VERSION → %s" % args.set_version.strip())
            apply(src, args.set_version)
            ok, _ = check(src)
            return 0 if ok else 1
    except Exception as e:  # noqa: BLE001
        print("[失败] %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
