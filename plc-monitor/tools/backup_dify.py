#!/usr/bin/env python3
"""Dify 配置与工作流备份（待办清单 #7）。

从 Dify 的 Postgres 直接导出应用元信息、全部工作流版本（含未发布的 draft）与数据集清单，
写入 plc-monitor/backups/dify/<YYYY-MM-DD_HHMM>/，并为每个版本生成可被 Dify 导入的 DSL YAML。

设计原则（与清单一致）
- 本地 kb.json 是权威，Dify 知识库只是副本 → 同时快照 kb.json
- 凭据（应用 API Key / 模型供应商密钥）**不写入备份**，只在 README 记「在哪找」
- 只读：仅执行 SELECT，不写 Dify 数据库

用法
    python tools/backup_dify.py                # 备份一次
    python tools/backup_dify.py --keep 30      # 只保留最近 30 份（默认 30）
    python tools/backup_dify.py --list         # 列出已有备份

依赖：本机 docker CLI 可访问容器 docker-db_postgres-1；无需 psycopg2 / PyYAML。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # plc-monitor/
OUT_ROOT = ROOT / "backups" / "dify"
CONTAINER = "docker-db_postgres-1"
DB_USER = "postgres"
DB_NAME = "dify"
DSL_VERSION = "0.7.0"                                  # 实测自 api/constants/dsl_version.py

SQL_APPS = """
select coalesce(json_agg(row_to_json(t)), '[]') from (
  select id, name, mode, description, icon, icon_background, use_icon_as_answer_icon,
         status, enable_api, enable_site, workflow_id,
         to_char(created_at, 'YYYY-MM-DD"T"HH24:MI:SS') as created_at,
         to_char(updated_at, 'YYYY-MM-DD"T"HH24:MI:SS') as updated_at
  from apps
) t;
"""

SQL_WORKFLOWS = """
select coalesce(json_agg(row_to_json(t)), '[]') from (
  select w.id, w.app_id, a.name as app_name, a.mode as app_mode,
         w.version, w.version_number, w.type, w.kind,
         nullif(w.graph, '')::json as graph,
         nullif(w.features, '')::json as features,
         nullif(w.environment_variables, '')::json as environment_variables,
         nullif(w.conversation_variables, '')::json as conversation_variables,
         to_char(w.updated_at, 'YYYY-MM-DD"T"HH24:MI:SS') as updated_at
  from workflows w
  left join apps a on a.id = w.app_id
) t;
"""

SQL_DATASETS = """
select coalesce(json_agg(row_to_json(t)), '[]') from (
  select id, name, description, to_char(created_at, 'YYYY-MM-DD"T"HH24:MI:SS') as created_at
  from datasets
) t;
"""


def psql_json(sql: str):
    """执行只读 SQL，返回解析后的 JSON（无结果时返回空列表）。"""
    cmd = ["docker", "exec", CONTAINER, "psql", "-U", DB_USER, "-d", DB_NAME, "-t", "-A", "-c", sql]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=60)
    except FileNotFoundError:
        raise SystemExit("[error] 找不到 docker 命令。请确认 Docker Desktop 已安装并在 PATH 中。")
    except subprocess.TimeoutExpired:
        raise SystemExit("[error] psql 超时。Docker 可能未运行。")
    if proc.returncode != 0:
        raise SystemExit(f"[error] psql 失败：{proc.stderr.strip()[:400]}")
    out = proc.stdout.strip()
    if not out:
        return []
    return json.loads(out)


def safe_name(text: str, fallback: str = "app") -> str:
    """生成跨平台安全的文件名片段（保留中文）。"""
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (text or "").strip())
    s = s.strip(" .")
    return s or fallback


def version_label(wf: dict) -> str:
    """工作流版本标签：draft / v<version_number> / <version 时间戳>。"""
    ver = (wf.get("version") or "").strip()
    if ver.lower() == "draft":
        return "draft"
    num = wf.get("version_number")
    if num:
        return f"v{num}"
    if ver:
        return safe_name(ver.replace(":", "").replace(" ", "T"))
    return "unknown"


def build_dsl_yaml(app: dict, wf: dict) -> str:
    """生成 Dify 0.7.0 DSL YAML（JSON flow style 嵌入，合法 YAML，可直接导入）。"""
    app_block = {
        "description": app.get("description") or "",
        "icon": app.get("icon") or "🤖",
        "icon_background": app.get("icon_background") or "#FFEAD5",
        "mode": app.get("mode") or "advanced-chat",
        "name": app.get("name") or "",
        "use_icon_as_answer_icon": bool(app.get("use_icon_as_answer_icon")),
    }
    graph = wf.get("graph") or {}
    features = wf.get("features") or {}
    env = wf.get("environment_variables") or []
    conv = wf.get("conversation_variables") or []

    lines = ["app:"]
    for key, val in app_block.items():
        lines.append(f"  {key}: {json.dumps(val, ensure_ascii=False)}")
    lines.append("kind: app")
    lines.append(f"version: {json.dumps(DSL_VERSION)}")
    lines.append("workflow:")
    lines.append(f"  conversation_variables: {json.dumps(conv, ensure_ascii=False)}")
    lines.append(f"  environment_variables: {json.dumps(env, ensure_ascii=False)}")
    lines.append(f"  features: {json.dumps(features, ensure_ascii=False)}")
    lines.append(f"  graph: {json.dumps(graph, ensure_ascii=False)}")
    return "\n".join(lines) + "\n"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def find_kb_sources() -> list[Path]:
    """定位本地对策库权威文件（bridge/data 优先，其次 data-live）。"""
    candidates = [ROOT / "bridge" / "data" / "kb.json", ROOT / "bridge" / "data-live" / "kb.json"]
    return [p for p in candidates if p.is_file()]


def do_backup() -> Path:
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    out_dir = OUT_ROOT / stamp
    if out_dir.exists():
        # 同一分钟重复执行：加序号，不覆盖已有备份
        i = 2
        while (OUT_ROOT / f"{stamp}_{i}").exists():
            i += 1
        out_dir = OUT_ROOT / f"{stamp}_{i}"
    out_dir.mkdir(parents=True, exist_ok=True)

    apps = psql_json(SQL_APPS)
    workflows = psql_json(SQL_WORKFLOWS)
    datasets = psql_json(SQL_DATASETS)

    write_text(out_dir / "apps.json", json.dumps(apps, ensure_ascii=False, indent=2) + "\n")
    write_text(out_dir / "datasets.json", json.dumps(datasets, ensure_ascii=False, indent=2) + "\n")

    app_by_id = {a["id"]: a for a in apps}

    index_rows = []
    for wf in workflows:
        app = app_by_id.get(wf.get("app_id")) or {}
        name = safe_name(app.get("name") or wf.get("app_name") or "app")
        label = version_label(wf)
        base = f"{name}__{label}"

        payload = dict(wf)
        write_text(out_dir / "workflows" / f"{base}.json",
                   json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

        node_count = len(((wf.get("graph") or {}).get("nodes") or []))
        try:
            write_text(out_dir / "workflows" / f"{base}.yml", build_dsl_yaml(app, wf))
        except Exception as exc:                                  # noqa: BLE001
            print(f"[warn] {base}.yml 生成失败：{exc}")

        index_rows.append({
            "app": app.get("name") or wf.get("app_name"),
            "app_id": wf.get("app_id"),
            "app_mode": app.get("mode") or wf.get("app_mode"),
            "version_label": label,
            "version": wf.get("version"),
            "version_number": wf.get("version_number"),
            "nodes": node_count,
            "updated_at": wf.get("updated_at"),
            "files": [f"workflows/{base}.json", f"workflows/{base}.yml"],
        })

    # 版本索引：标出 draft 与最新发布版，方便恢复时选择
    by_app: dict[str, list] = {}
    for row in index_rows:
        by_app.setdefault(row["app_id"], []).append(row)
    for rows in by_app.values():
        published = [r for r in rows if r["version_label"] != "draft"]
        published.sort(key=lambda r: r.get("version_number") or 0, reverse=True)
        for i, r in enumerate(published):
            r["is_latest_published"] = (i == 0)
        for r in rows:
            r["is_draft"] = (r["version_label"] == "draft")

    write_text(out_dir / "workflow-index.json",
               json.dumps({"apps": list(by_app.values())}, ensure_ascii=False, indent=2) + "\n")

    # 本地对策库快照
    kb_files = []
    for src in find_kb_sources():
        dst = out_dir / "kb-snapshot" / f"{src.parent.name}__{src.name}"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        kb_files.append(str(dst.relative_to(out_dir).as_posix()))

    # README（恢复步骤 + 凭据位置，不含任何密钥）
    readme = f"""# Dify 备份 {stamp}

由 `tools/backup_dify.py` 生成。**不含任何凭据。**

## 内容

| 文件 | 说明 |
|---|---|
| `apps.json` | 应用清单（名称/模式/图标/状态/API 开关） |
| `workflows/*.json` | 每个工作流版本的完整 graph + features（保真副本） |
| `workflows/*.yml` | Dify DSL {DSL_VERSION}，可在控制台「导入 DSL 文件」直接导入 |
| `workflow-index.json` | 版本索引，标出 draft 与最新发布版 |
| `datasets.json` | Dify 知识库数据集清单（当前实例为 {len(datasets)} 条） |
| `kb-snapshot/` | 本地对策库快照（**权威副本**） |
| `manifest.json` | 生成时间、DSL 版本、文件 SHA256 |

## 恢复步骤

1. **首选**：控制台 → 工作室 → 导入 DSL 文件 → 选对应的 `workflows/<应用>__<版本>.yml`。
2. 若 YAML 导入失败，用同名 `.json` 对照 `graph` / `features` 字段手工重建，或直接写回数据库。
3. **对策库**：以 `kb-snapshot/` 里的 `kb.json` 为准（本地是权威，Dify 只是副本），恢复时覆盖 `bridge/data/kb.json`。

## 凭据在哪找（本备份刻意不存）

- **应用 API Key**：控制台 → 应用 → 访问 API → API 密钥
- **模型供应商密钥**：控制台 → 设置 → 模型供应商
- 密钥请另行存放在密码管理器中，不要与本备份放在同一目录。
"""
    write_text(out_dir / "README.md", readme)

    # manifest（最后生成，包含所有文件哈希）
    files = []
    for p in sorted(out_dir.rglob("*")):
        if p.is_file() and p.name != "manifest.json":
            files.append({
                "path": p.relative_to(out_dir).as_posix(),
                "bytes": p.stat().st_size,
                "sha256": sha256_of(p),
            })
    manifest = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "dsl_version": DSL_VERSION,
        "source": {"container": CONTAINER, "database": DB_NAME, "readonly": True},
        "counts": {"apps": len(apps), "workflows": len(workflows), "datasets": len(datasets)},
        "kb_snapshots": kb_files,
        "files": files,
        "note": "凭据不在此备份内。API Key 见控制台 应用→访问 API；模型密钥见 设置→模型供应商。",
    }
    write_text(out_dir / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return out_dir


def latest_backup() -> Path | None:
    """返回最新一份备份目录（无则 None）。"""
    if not OUT_ROOT.is_dir():
        return None
    dirs = [d for d in OUT_ROOT.iterdir() if d.is_dir()]
    return max(dirs, key=lambda d: d.stat().st_mtime) if dirs else None


def is_stale(hours: float) -> bool:
    """最新备份距今是否超过 hours 小时（无备份视为过期）。"""
    latest = latest_backup()
    if latest is None:
        return True
    age = datetime.now().timestamp() - latest.stat().st_mtime
    return age > hours * 3600


def prune(keep: int):
    dirs = sorted([d for d in OUT_ROOT.iterdir() if d.is_dir()], reverse=True)
    for old in dirs[keep:]:
        shutil.rmtree(old, ignore_errors=True)
        print(f"[prune] 已删除旧备份 {old.name}")


def list_backups():
    if not OUT_ROOT.is_dir():
        print("尚无备份。")
        return
    dirs = sorted([d for d in OUT_ROOT.iterdir() if d.is_dir()], reverse=True)
    if not dirs:
        print("尚无备份。")
        return
    print(f"共 {len(dirs)} 份备份（{OUT_ROOT}）：")
    for d in dirs:
        mf = d / "manifest.json"
        if mf.is_file():
            try:
                m = json.loads(mf.read_text(encoding="utf-8"))
                c = m.get("counts", {})
                print(f"  {d.name}  应用 {c.get('apps', '?')} / 工作流 {c.get('workflows', '?')} / 数据集 {c.get('datasets', '?')}")
                continue
            except Exception:                                     # noqa: BLE001
                pass
        print(f"  {d.name}  （manifest 缺失）")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Dify 配置与工作流备份")
    ap.add_argument("--keep", type=int, default=30, help="保留最近 N 份备份（默认 30）")
    ap.add_argument("--list", action="store_true", help="列出已有备份")
    ap.add_argument("--no-prune", action="store_true", help="不清理旧备份")
    ap.add_argument("--if-stale", type=float, metavar="HOURS",
                    help="仅当最新备份超过 HOURS 小时才执行（供启动脚本调用）")
    args = ap.parse_args(argv)

    if args.list:
        list_backups()
        return 0

    if args.if_stale is not None and not is_stale(args.if_stale):
        latest = latest_backup()
        print(f"[skip] 最新备份 {latest.name if latest else '-'} 未超过 {args.if_stale:g} 小时，跳过。")
        return 0

    print(f"[1/3] 读取 Dify 数据库（{CONTAINER}/{DB_NAME}，只读）...")
    out_dir = do_backup()
    print(f"[2/3] 已写入 {out_dir}")

    if not args.no_prune:
        prune(max(1, args.keep))
    print("[3/3] 完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
