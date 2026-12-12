# -*- coding: utf-8 -*-
"""YOLO 检测平台 · 启动前默认值预置（部署层脚本，不属于业务代码）

由 launcher_portable.py 在**后端进程启动之前**调用，只做一件事：
把 config.env 的 DEFAULT_MODEL 设成 models 表里的「当前模型」。

为什么必须在后端启动之前？
  app.py 的 init_models_db() 会检查 models 表：
    - 表里已有 is_current=1  -> 只把 detector.current_file 设成该文件名（不会预加载）
    - 表里没有任何当前模型  -> 按配置挑一个（config.DEFAULT_MODEL，其次跳过
      -pose/-seg/-cls/-obb 的常规检测模型）并 set_current() 预加载
  业务侧的挑选规则已经修好（不会再因为 '-' < '.' 误选 yolo26m-pose.pt）；
  这里仍显式预置，是为了让「便携包 config.env 里写的 DEFAULT_MODEL」优先于代码默认值，
  并保证数据库与内存中的 detector 从第一秒起就一致。
  /api/models/switch 带 @admin_required，不适合启动器调用。

建表不复制 DDL：直接调用业务代码自己的 db.init_db()（全部 IF NOT EXISTS，幂等），
避免部署层手写一份表结构、日后与主项目产生结构漂移。
bundle / external 两种数据库模式都由 YOLO_DB_* 环境变量决定连接目标。

用法（由启动器调用，一般不手动运行）：
  python bootstrap_defaults.py <backend目录> <模型权重绝对路径>
输出：单行 JSON，例如 {"ok": true, "action": "set", "file_name": "yolo26n.pt"}
"""
import json
import os
import sys


def main():
    backend_dir, model_path = sys.argv[1], sys.argv[2]
    model_file = os.path.basename(model_path)
    if not os.path.isfile(model_path):
        raise RuntimeError("找不到模型权重：%s" % model_path)

    sys.path.insert(0, backend_dir)
    import pymysql
    from pymysql.cursors import DictCursor
    import config
    import db  # noqa: F401  复用业务自己的建表逻辑，不复制 DDL

    db.init_db()

    cfg = dict(config.DB_CONFIG)
    cfg["database"] = config.DB_NAME
    cfg["cursorclass"] = DictCursor
    conn = pymysql.connect(**cfg)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM models WHERE is_current=1")
            if cur.fetchone()["c"]:
                cur.execute("SELECT file_name FROM models WHERE is_current=1 LIMIT 1")
                row = cur.fetchone()
                print(json.dumps({"ok": True, "action": "keep",
                                  "file_name": row["file_name"] if row else ""}))
                return 0

            cur.execute(
                "INSERT INTO models (name, file_name, size_bytes, status, is_current) "
                "VALUES (%s, %s, %s, 'ready', 1) "
                "ON DUPLICATE KEY UPDATE is_current=1",
                (os.path.splitext(model_file)[0], model_file,
                 os.path.getsize(model_path)),
            )
        conn.commit()
        print(json.dumps({"ok": True, "action": "set", "file_name": model_file}))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - 预置失败绝不能阻断服务启动
        print(json.dumps({"ok": False,
                          "error": "%s: %s" % (type(exc).__name__, exc)},
                         ensure_ascii=False))
        sys.exit(1)
