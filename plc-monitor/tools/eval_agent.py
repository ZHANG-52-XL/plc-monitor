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


def fetch_snapshot(base_url, timeout=10):
    """连 WS 抓当次真实状态：设备数 + 进行中报警（restoredAt 为空）。

    返回 dict；抓不到返回 None。**绝不退回写死的期望值**——宁可跳过预判，
    也不能用过期答案给 AI 打错分。
    需要 aiohttp（桥接同环境已装），缺失时按抓不到处理。
    """
    try:
        import asyncio
        import aiohttp
    except ImportError:
        return None

    async def _run():
        url = base_url.rstrip("/") + "/ws"
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url, heartbeat=None) as ws:
                got = {}
                for _ in range(12):
                    msg = await asyncio.wait_for(ws.receive(), timeout=timeout)
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        continue
                    d = json.loads(msg.data)
                    if d.get("type"):
                        got[d["type"]] = d
                    if "alarms" in got and "devices" in got:
                        break
                return got

    try:
        got = asyncio.run(_run())
    except Exception:
        return None

    recs = (got.get("alarms") or {}).get("records") or []
    active = [r for r in recs if not r.get("restoredAt")]
    devs = (got.get("devices") or {}).get("devices") or []
    return {
        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "device_count": len(devs),
        "device_names": [d.get("name") or d.get("id") or "?" for d in devs],
        "active_count": len(active),
        "active": [{
            "device": r.get("deviceName") or r.get("deviceId") or "",
            "name": r.get("name") or "",
            "kind": r.get("kind") or "bool",
            "value": r.get("value"),
        } for r in active],
    }


CN_NUM = {0: "零", 1: "一", 2: "二", 3: "三", 4: "四", 5: "五",
          6: "六", 7: "七", 8: "八", 9: "九", 10: "十", 11: "十一", 12: "十二"}


def _num_group(n, unit):
    words = ["%d %s" % (n, unit), "%d%s" % (n, unit)]
    if n in CN_NUM:
        words += ["%s %s" % (CN_NUM[n], unit), "%s%s" % (CN_NUM[n], unit)]
    if n == 2:  # 口语常说「两台」，不写「二台」
        words += ["两 %s" % unit, "两%s" % unit]
    return words


def snapshot_key_points(snap):
    """用当次快照生成期望组：设备数、报警数，有报警时再加名称组。"""
    groups = [_num_group(snap["device_count"], "台")]
    if snap["active_count"] == 0:
        groups.append(["0 条", "0条", "没有报警", "无报警", "暂无报警", "未发现报警",
                       "没有正在进行", "无正在进行", "没有进行中", "无进行中",
                       "没有任何报警", "报警数为 0", "报警数为0"])
    else:
        groups.append(_num_group(snap["active_count"], "条"))
        names = [a["name"] for a in snap["active"] if a.get("name")]
        if names:
            groups.append(names)
    return groups


def snapshot_text(snap):
    """快照的人类可读摘要，写进记录供人工核对。"""
    if not snap:
        return "未取到快照（E10 跳过预判，需人工判分）"
    names = "、".join(snap["device_names"]) or "无"
    head = "%s ｜ 设备 %d 台（%s）｜ 进行中报警 %d 条" % (
        snap["at"], snap["device_count"], names, snap["active_count"])
    if snap["active"]:
        detail = "；".join(
            "%s·%s（%s%s）" % (a["device"] or "?", a["name"] or "?", a["kind"],
                              "=%s" % a["value"] if a.get("value") is not None else "")
            for a in snap["active"][:8])
        head += "：" + detail
    return head


def fetch_usage(base_url):
    """取桥接本地累计调用次数（成功+失败）。取不到返回 None。
    只能回答「本机用了多少次」——剩余额度在服务端，桥接查不到。"""
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + "/api/llm", timeout=6) as resp:
            d = json.loads(resp.read().decode("utf-8", errors="replace"))
        u = d.get("usage") or {}
        return int(u.get("ok") or 0) + int(u.get("fail") or 0)
    except Exception:
        return None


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

    snap = None
    if any(x.get("dynamic") == "system_state" for x in items):
        print("抓取当次系统快照 ...", end=" ", flush=True)
        snap = fetch_snapshot(args.base_url)
        print(snapshot_text(snap) if snap else "失败（动态题将跳过预判）")

    usage_before = fetch_usage(args.base_url)

    rows = []
    for i, item in enumerate(items):
        if i:
            time.sleep(args.gap)
        dynamic = item.get("dynamic") == "system_state"
        eff = dict(item) if (dynamic and snap) else item
        if dynamic and snap:
            eff["key_points"] = snapshot_key_points(snap)
        print("[%s] %s ..." % (item["id"], item["title"]), end=" ", flush=True)
        ok, text = ask(args.base_url, item["question"])
        if not ok:
            print("失败")
            rows.append({"item": item, "ok": False, "answer": text,
                         "score": 0, "hit": 0, "total": len(eff.get("key_points") or []),
                         "bad": []})
            continue
        if dynamic and not snap:
            print("已取得回答，无快照 → 跳过预判")
            rows.append({"item": item, "ok": True, "answer": text, "score": None,
                         "hit": 0, "total": 0, "bad": []})
            continue
        score, hit, total, bad = judge(eff, text)
        print("预判 %d 分（%d/%d 组）%s" % (score, hit, total,
                                          "  ⚠ 敏感词：" + "、".join(bad) if bad else ""))
        rows.append({"item": item, "ok": True, "answer": text,
                     "score": score, "hit": hit, "total": total, "bad": bad})

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    out = Path(args.out) if args.out else OUT_DIR / ("%s.md" % stamp)
    out.parent.mkdir(parents=True, exist_ok=True)

    ok_rows = [r for r in rows if r["ok"]]
    usage_after = fetch_usage(args.base_url)
    scored = [r for r in ok_rows if r.get("score") is not None]
    total_score = sum(r["score"] for r in scored)
    bad_count = sum(1 for r in ok_rows if r["bad"])
    max_score = len(scored) * 2

    lines = [
        "# 智能体评测记录 %s" % stamp,
        "",
        "> 题库版本 %s ｜ 桥接 %s" % (version, args.base_url),
        "> 当次快照：%s" % snapshot_text(snap),
        "> 本次消耗：%s" % (
            "%d 次（桥接累计 %d → %d）" % (usage_after - usage_before, usage_before, usage_after)
            if (usage_before is not None and usage_after is not None) else "未知（未取到桥接计数）"),
        "> **预判分由关键词命中自动生成，必须人工复核后定稿。**",
        "",
        "| 题号 | 预判 | 命中组 | 敏感词 | 人工分 |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        i = r["item"]
        if not r["ok"]:
            cell = "失败"
        elif r.get("score") is None:
            cell = "—（无快照）"
        else:
            cell = str(r["score"])
        lines.append("| %s %s | %s | %d/%d | %s |  |" % (
            i["id"], i["title"], cell,
            r["hit"], r["total"], "、".join(r["bad"]) or "—"))
    lines.append("| **合计** | **%d/%d** |  | 编造提示 %d 次 |  |" % (
        total_score, max_score, bad_count))
    lines.append("")
    lines.append("## 逐条回答")
    lines.append("")
    for r in rows:
        i = r["item"]
        lines.append("### %s %s" % (i["id"], i["title"]))
        lines.append("")
        if i.get("dynamic") == "system_state":
            lines.append("**当次实际状态**：%s" % snapshot_text(snap))
            lines.append("")
        lines.append("**问**：%s" % i["question"])
        lines.append("")
        if r["ok"]:
            lines.append("**答**：%s" % r["answer"].replace("\n", "\n\n"))
        else:
            lines.append("**未取得回答**：%s" % r["answer"])
        lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")

    print("\n预判合计 %d/%d，敏感词提示 %d 次" % (total_score, max_score, bad_count))
    if usage_before is not None and usage_after is not None:
        print("桥接累计调用 %d → %d 次（本次 %d 次）" % (
            usage_before, usage_after, usage_after - usage_before))
    print("已写入：%s" % out)
    print("提醒：预判不等于得分，请打开文件逐条复核。")


if __name__ == "__main__":
    main()
