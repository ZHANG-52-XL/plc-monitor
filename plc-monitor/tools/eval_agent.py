# -*- coding: utf-8 -*-
"""智能体评测跑分（清单 #4）。

对 /api/llm/ask 逐条提问，记录回答并给出**预判**提示。
预判只做关键词命中，不代替人工判分：最终分必须由人看过回答后决定。

用法：
    python tools/eval_agent.py                # 跑全部
    python tools/eval_agent.py --only E04     # 只跑一条
    python tools/eval_agent.py --base-url http://127.0.0.1:8080 --gap 8

零第三方依赖（urllib），与项目其他工具一致。
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = ROOT / "eval" / "questions.json"
OUT_DIR = ROOT / "eval" / "runs"
TIMEOUT = 90


def load_items():
    data = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    items = data.get("items") or []
    if not items:
        sys.exit("题库为空：%s" % QUESTIONS)
    return data.get("version", "?"), items


def ask(base_url, question):
    """返回 (ok, text)。ok=False 时 text 是错误说明，不编造答案。"""
    body = json.dumps({"question": question}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base_url.rstrip("/") + "/api/llm/ask",
                                 data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        return False, "HTTP %s：%s" % (e.code, detail)
    except Exception as e:
        return False, "请求失败：%s" % e
    if not payload.get("ok"):
        return False, str(payload.get("error") or "接口返回 ok=false")
    return True, str(payload.get("answer") or "")


def judge(item, answer):
    """预判：返回 (建议分, 命中组数, 总组数, 敏感词列表)。仅供提示。"""
    groups = item.get("key_points") or []
    hit = sum(1 for g in groups if any(k in answer for k in g))
    bad = [w for w in (item.get("must_not") or []) if w in answer]
    total = len(groups)
    if bad:
        score = 0
    elif total and hit == total:
        score = 2
    elif hit:
        score = 1
    else:
        score = 0
    return score, hit, total, bad


def main():
    ap = argparse.ArgumentParser(description="智能体评测跑分（预判需人工复核）")
    ap.add_argument("--base-url", default="http://127.0.0.1:8080")
    ap.add_argument("--only", default="", help="只跑某条，如 E04")
    ap.add_argument("--gap", type=float, default=8.0, help="间隔秒数（接口限流 8 次/分钟）")
    ap.add_argument("--out", default="", help="输出路径，默认 eval/runs/<时间>.md")
    args = ap.parse_args()

    version, items = load_items()
    if args.only:
        items = [x for x in items if x.get("id") == args.only]
        if not items:
            sys.exit("没有这条：%s" % args.only)

    rows = []
    for i, item in enumerate(items):
        if i:
            time.sleep(args.gap)
        print("[%s] %s ..." % (item["id"], item["title"]), end=" ", flush=True)
        ok, text = ask(args.base_url, item["question"])
        if not ok:
            print("失败")
            rows.append({"item": item, "ok": False, "answer": text,
                         "score": 0, "hit": 0, "total": len(item.get("key_points") or []),
                         "bad": []})
            continue
        score, hit, total, bad = judge(item, text)
        print("预判 %d 分（%d/%d 组）%s" % (score, hit, total,
                                          "  ⚠ 敏感词：" + "、".join(bad) if bad else ""))
        rows.append({"item": item, "ok": True, "answer": text,
                     "score": score, "hit": hit, "total": total, "bad": bad})

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    out = Path(args.out) if args.out else OUT_DIR / ("%s.md" % stamp)
    out.parent.mkdir(parents=True, exist_ok=True)

    ok_rows = [r for r in rows if r["ok"]]
    total_score = sum(r["score"] for r in ok_rows)
    bad_count = sum(1 for r in ok_rows if r["bad"])

    lines = [
        "# 智能体评测记录 %s" % stamp,
        "",
        "> 题库版本 %s ｜ 桥接 %s" % (version, args.base_url),
        "> **预判分由关键词命中自动生成，必须人工复核后定稿。**",
        "",
        "| 题号 | 预判 | 命中组 | 敏感词 | 人工分 |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        i = r["item"]
        lines.append("| %s %s | %s | %d/%d | %s |  |" % (
            i["id"], i["title"], r["score"] if r["ok"] else "失败",
            r["hit"], r["total"], "、".join(r["bad"]) or "—"))
    lines.append("| **合计** | **%d/%d** |  | 编造提示 %d 次 |  |" % (
        total_score, len(rows) * 2, bad_count))
    lines.append("")
    lines.append("## 逐条回答")
    lines.append("")
    for r in rows:
        i = r["item"]
        lines.append("### %s %s" % (i["id"], i["title"]))
        lines.append("")
        lines.append("**问**：%s" % i["question"])
        lines.append("")
        if r["ok"]:
            lines.append("**答**：%s" % r["answer"].replace("\n", "\n\n"))
        else:
            lines.append("**未取得回答**：%s" % r["answer"])
        lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")

    print("\n预判合计 %d/%d，敏感词提示 %d 次" % (total_score, len(rows) * 2, bad_count))
    print("已写入：%s" % out)
    print("提醒：预判不等于得分，请打开文件逐条复核。")


if __name__ == "__main__":
    main()
