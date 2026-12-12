# -*- coding: utf-8 -*-
r"""增量更新包·文件清单工具
================================================================================
【要解决什么问题】
老的增量包写死只打「前端 + 后端 .pyd」，每次发版都要人工判断哪些文件变了，
而且启动脚本、说明、图标这些文件改了根本带不进增量包。这个模块把过程自动化：

    出全量包时 → 给每个「该随包走的文件」算一个内容指纹，存成基线快照
    出增量包时 → 再算一次指纹，和基线比：
                   变了/新增的 → 打进这次增量包
                   基线里有、现在没了的 → 生成「删除清单」，安装时删掉客户机上的旧文件

这样每次增量包只带真正改动过的文件，既全面又小。客户就算落后好几个版本没升，
因为基线始终锚在「上一次全量包」，装最新一个增量包也能一次追平。

【两个必须分清的概念（最容易搞错的地方）】
1. 判定源 vs 取材源：
   - 判定「改没改」看的是【源码目录】(yolo-detection-console/ 与 build/assets/)，
     因为后端源码编译成 .pyd、前端源码被混淆压缩，直接比对编译产物会因为
     编译时间戳每次都变而误判成「全改了」。
   - 真正「打进包」的文件取自【母版目录】(dist/YOLO-Detection/)，因为客户机上
     跑的就是编译混淆后的形态，增量覆盖过去必须同形态。
   一句话：拿源码判断，拿母版打包。

2. 基线锚在哪：
   基线固定锚在「最近一次全量包」，不锚在上一个增量包。这样客户落后 N 个版本，
   装最新一个增量包也能追平（它包含自全量包以来所有改动）。

【基线文件放哪】
build/update_baseline.json —— 只在构建机本地，不进安装包、不进客户机。
首次运行没有基线 → 退化成「全打」（安全，只是包大一点），打完顺便建好基线。
换机器打包基线丢了 → 同样退化成「全打」，不会出错。

【绝对不能进包的东西（白名单硬边界）】
runtime/（6GB 环境）、data/（数据库/凭据）、config.env（客户自己改过的配置）、
app/backend/uploads|logs|runs/、app/datasets|runs|reports/（客户运行数据）。
这些既不进「改动清单」，也绝不进「删除清单」——尤其删除清单，误删客户数据是大事故。
"""
import hashlib
import json
import os
import time

# 基线快照文件：构建机本地，不进任何包
BASELINE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "update_baseline.json")

# ---------------------------------------------------------------------------
# 区块：可随增量包更新的文件集合（白名单）
# 每一项是一个「可更新单元」，用正斜杠相对路径表示，分两类：
#   judge（判定源）：判定改没改时读哪个源码文件/目录
#   stage（取材源）：打包时从母版取哪个成品文件/目录
# 两者常常同名但根目录不同（源码根 vs 母版根），拆开写是为了上面的「判定/取材分离」。
#
# 特别说明：
# - update_helper.py 走 Inno 的 dontcopy 临时通道，每次都随包，不参与改动扫描，故不在表内。
# - config.env 用 onlyifdoesntexist 保护客户配置，绝不覆盖，故不在表内。
# - 部署层脚本（启动.bat 等）也在表内——这正是本次改造要补的能力：脚本/图标/说明都能发版。
# ---------------------------------------------------------------------------

# 前端：判定看源码、取材看母版（母版里是混淆压缩后的形态）
FRONTEND_UNITS = [
    # (相对路径, 是目录吗)
    ("index.html", False),
    ("js", True),
    ("css", True),
    ("assets", True),
    # 控制台样式表：源码在根目录、打包后落在 app/ 根，属于"源码直传"，
    # 和前端一样按单文件判定/取材。不改这条，改控制台颜色就进不了增量包。
    ("console_ui.py", False),
]

# 后端编译单元：源码 .py → 母版 .pyd/.pyc。8 个核心模块 + entry.pyc + 2 个运维脚本。
BACKEND_UNITS = [
    ("app", "app.py"),
    ("config", "config.py"),
    ("db", "db.py"),
    ("detector", "detector.py"),
    ("trainer", "trainer.py"),
    ("action_group", "action_group.py"),
    ("arm_controller", "arm_controller.py"),
    ("sorter", "sorter.py"),
]

# 部署层文件：判定源和取材源都在根目录（build/assets 与母版根），原样拷贝无编译。
# include 的文件才进增量包；每一项都必须同时存在于 build/assets 与母版根。
DEPLOY_UNITS = [
    "启动.bat",
    "停止.bat",
    "launcher_portable.py",
    "version.json",
    "bootstrap_defaults.py",
    "uninstall_cleanup.py",
    "navicat_setup.py",
    "使用说明.txt",
    "YOLO.ico",
]

# 删除清单的硬边界：只有落在这些前缀下的路径才允许被「删除」。
# 这是最后一道保险——即便基线或清单被意外污染，也删不到 runtime/data/客户数据。
DELETE_SAFE_PREFIXES = (
    "app/index.html",
    "app/js/",
    "app/css/",
    "app/assets/",
    "app/backend/",
    "启动.bat", "停止.bat", "launcher_portable.py", "version.json", "bootstrap_defaults.py",
    "uninstall_cleanup.py", "navicat_setup.py", "使用说明.txt", "YOLO.ico",
)


def _is_safe_delete_path(rel):
    """校验一个相对路径是否允许进删除清单（防误删客户数据）。"""
    r = rel.replace("\\", "/").lstrip("/")
    # 路径穿越、绝对路径一律拒绝
    if ".." in r.split("/") or ":" in r:
        return False
    return any(r == p.rstrip("/") or r.startswith(p) for p in DELETE_SAFE_PREFIXES)


def _file_hash(path):
    """算单个文件的 SHA-256。读不出来返回 None（调用方当作「不存在」处理）。"""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _tree_hash(path):
    """算整个目录的指纹：按相对路径排序逐个文件算哈希再汇总，保证顺序稳定。
    只有内容或文件名变化才会改指纹；单纯的复制/时间戳变化不影响。"""
    h = hashlib.sha256()
    try:
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames.sort()
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, path).replace("\\", "/")
                h.update(rel.encode("utf-8"))
                fh = _file_hash(full)
                h.update((fh or "<unreadable>").encode("ascii"))
    except OSError:
        return None
    return h.hexdigest()


def _hash_of(path, is_dir):
    return _tree_hash(path) if is_dir else _file_hash(path)


def collect_units(src_dir, assets_dir, stage_dir):
    """列出所有「可更新单元」，每个单元是一个字典：
        key      唯一标识（正斜杠相对母版根的路径，用于基线比对）
        judge    判定源文件/目录绝对路径（源码侧）
        stage    取材成品文件/目录绝对路径（母版侧）
        src_rel  取材文件相对母版根的路径（真正写进 Inno Source 的那一列）
        is_dir   是否目录
        dest     客户机上的目标相对路径（{app} 下，通常与 key 相同）

    为什么要单独存 src_rel：后端 .pyd 的真实文件名带 ABI 后缀
    （如 app.cp312-win_amd64.pyd），而 key 是稳定的逻辑名 app/backend/app.pyd。
    基线比对必须用逻辑名，取文件却必须用真实名，两者不能混用。
    以前只有"增量改动"时恰好没碰到后端文件，首次全打才暴露这个问题。
    判定源缺失（比如某文件源码还没建）时该单元跳过，不影响其它文件。
    """
    units = []

    def add(key, judge, stage_path, is_dir, dest=None):
        # 判定源必须在；取材源缺失则告警式跳过（母版不完整时宁可不打，出包前有必需校验兜底）
        if not os.path.exists(judge) or not os.path.exists(stage_path):
            return
        units.append({
            "key": key.replace("\\", "/"),
            "judge": judge,
            "stage": stage_path,
            # 取材路径必须按母版里的真实名字写，不能用逻辑 key：
            # 后端 .pyd 实际带 ABI 后缀（app.cp312-win_amd64.pyd），
            # 用 app.pyd 去 Source 会在首次全打时"文件不存在"编译失败。
            "src_rel": os.path.relpath(stage_path, stage_dir).replace("\\", "/"),
            "is_dir": is_dir,
            "dest": (dest or key).replace("\\", "/"),
        })

    # 前端：源码根 src_dir 判定，母版 app/ 取材。
    # 目录（js/css/assets）必须【展开到文件级】而不是整棵目录当一个单元：
    # 只有文件级才能精确算出「某个文件这次被删了」——整棵目录指纹变了只能整体覆盖，
    # 而 Inno 的覆盖不会删掉客户机上多出来的旧文件，删文件就漏了。
    for rel, is_dir in FRONTEND_UNITS:
        judge_root = os.path.join(src_dir, rel)
        stage_root = os.path.join(stage_dir, "app", rel)
        if not is_dir:
            add("app/" + rel, judge_root, stage_root, False)
            continue
        # 目录展开：遍历源码侧每个文件，逐一映射到母版同名成品。
        # 前端混淆是逐文件处理、文件名保持不变，所以 1:1 对应成立。
        if not (os.path.isdir(judge_root) and os.path.isdir(stage_root)):
            continue
        for dirpath, _dirs, filenames in os.walk(judge_root):
            for name in filenames:
                judge_file = os.path.join(dirpath, name)
                sub = os.path.relpath(judge_file, judge_root).replace("\\", "/")
                stage_file = os.path.join(stage_root, sub.replace("/", os.sep))
                add("app/" + rel + "/" + sub, judge_file, stage_file, False)

    # 后端核心模块：源码 backend/*.py 判定，母版 backend/*.pyd 取材。
    # .pyd 名字带 ABI 后缀（如 app.cp312-win_amd64.pyd），用 glob 找实际文件而非拼固定名。
    import glob as _glob
    for mod, src_name in BACKEND_UNITS:
        hits = _glob.glob(os.path.join(stage_dir, "app", "backend", mod + ".*.pyd"))
        if not hits:
            hits = _glob.glob(os.path.join(stage_dir, "app", "backend", mod + ".pyd"))
        stage_pyd = hits[0] if hits else os.path.join(stage_dir, "app", "backend", mod + ".pyd")
        add("app/backend/" + mod + ".pyd",
            os.path.join(src_dir, "backend", src_name), stage_pyd, False)

    # .pyc 单元：entry.pyc 内容固定（就是 import app; app.main()），
    # 所以用 app.py 判定——app.py 一变入口就该重编。两个运维脚本各自对应同名源码。
    # 判定源都在开发 backend/，取材都是母版 backend/*.pyc。
    pyc_units = (
        ("entry", "app.py"),
        ("db_export", "db_export.py"),
        ("db_reset", "db_reset.py"),
    )
    for stem, src_name in pyc_units:
        add("app/backend/" + stem + ".pyc",
            os.path.join(src_dir, "backend", src_name),
            os.path.join(stage_dir, "app", "backend", stem + ".pyc"), False)

    # 部署层：判定源 build/assets，取材源母版根，同名
    for name in DEPLOY_UNITS:
        add(name, os.path.join(assets_dir, name), os.path.join(stage_dir, name), False)

    return units


def scan_fingerprints(units):
    """给每个可更新单元算当前指纹，返回 {key: sha256}。
    判定源读不出来（None）的单元跳过——下次源文件补上后自然会被判成新增。"""
    result = {}
    for u in units:
        fp = _hash_of(u["judge"], u["is_dir"])
        if fp:
            result[u["key"]] = fp
    return result


def load_baseline():
    """读基线快照。文件不存在/损坏返回 None——调用方据此退化成「全打」。"""
    try:
        with open(BASELINE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data.get("fingerprints"), dict):
            return None
        return data
    except (OSError, ValueError):
        return None


def freeze_baseline(units, version):
    """出全量包后调用：把当前所有可更新单元的指纹冻结成新基线。
    返回写出的文件路径。基线只记指纹，不记文件内容/路径之外的东西。"""
    data = {
        "frozen_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "version": version,
        "note": "基线锚定最近一次全量包；增量包与本快照比对，不依赖 git/时间戳。",
        "fingerprints": scan_fingerprints(units),
    }
    with open(BASELINE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return BASELINE_FILE


def diff_units(units, baseline, current):
    """算出本次要覆盖和删除的单元列表。
    - 没有基线 → 全打（current 里的全部），删除清单为空
    - 有基线   → 变化/新增 = 打；基线有而当前无 = 删（且必须过安全边界校验）
    返回 (to_update, to_delete)，元素都是 unit 字典（删除的是补出来的最小 unit）。"""
    if baseline is None:
        by_key = {u["key"]: u for u in units}
        return [by_key[k] for k in current if k in by_key], []

    old = baseline.get("fingerprints", {})
    by_key = {u["key"]: u for u in units}

    to_update = []
    for key, fp in current.items():
        u = by_key.get(key)
        if u is not None and (key not in old or old[key] != fp):
            to_update.append(u)

    to_delete = []
    # 「基线里有、当前没有了」的文件就是这次要删的。注意：当前单元列表 by_key 里
    # 已经没有这个文件了（不然它会在 current 里），所以不能依赖 by_key 取信息——
    # 直接用基线里的 key 造一个最小单元。is_dir=False：清单已展开到文件级，删的都是文件。
    for key in old:
        if key not in current and _is_safe_delete_path(key):
            to_delete.append({"key": key, "dest": key, "is_dir": False,
                              "judge": "", "stage": ""})
    return to_update, to_delete


def to_inno_path(rel):
    """正斜杠相对路径 → Inno 用的反斜杠路径。"""
    return rel.replace("/", "\\")


def inno_files_lines(to_update):
    """把要覆盖的单元渲染成 Inno [Files] 行。
    目录用通配 + recursesubdirs；文件直接单行。@@STAGE@@ 由调用方后续替换。"""
    lines = []
    for u in to_update:
        # 注意：Source 用真实取材路径 src_rel，不用逻辑 key。
        # 后端 .pyd 的真实文件名带 ABI 后缀，混用会在首次全打时找不到文件。
        src = "@@STAGE@@\\" + to_inno_path(u.get("src_rel") or u["key"])
        dest_dir = "{app}"
        parent = u["dest"].rsplit("/", 1)
        if len(parent) == 2:
            dest_dir = "{app}\\" + to_inno_path(parent[0])
        if u["is_dir"]:
            lines.append('Source: "%s\\*"; DestDir: "%s"; Flags: ignoreversion recursesubdirs createallsubdirs'
                         % (src, dest_dir))
        else:
            lines.append('Source: "%s"; DestDir: "%s"; Flags: ignoreversion' % (src, dest_dir))
    return lines


def inno_delete_lines(to_delete):
    """把要删除的单元渲染成 Inno [InstallDelete] 行。
    文件用 Type: files 精确删；目录用 filesandordirs 删整棵（已过安全边界）。"""
    lines = []
    for u in to_delete:
        target = "{app}\\" + to_inno_path(u["dest"])
        # 清单已展开到文件级，删的都是单个文件，用 Type: files 精确删除即可。
        # 不用 filesandordirs——那会连客户机上可能存在的同名目录一起删，风险过高。
        lines.append('Type: files; Name: "%s"' % target)
    return lines
