# -*- coding: utf-8 -*-
"""#14 提示词导出/校验工具：把 ④A / ④B 两段 system 提示词从文档里抠出来，供手工粘贴到 Dify。

为什么是「导出 + 校验」而不是直接改 Dify：
    改 Dify 工作流等于改生产配置，走 API 需要 console 管理员 token（我们刻意不落盘），
    而一旦改出问题，回滚要回到 backups/dify 的快照。手工粘贴 + 导出一致性校验更安全。

唯一数据源：`plc-monitor/提示词_#14_v1.md`（改文案只改这个 md，本脚本不另存副本，避免两处漂移）。

用法：
    python tools/prompt_14.py              # 列出两段提示词的长度与校验结果
    python tools/prompt_14.py --save       # 导出 exports/prompt-4A.txt、prompt-4B.txt
    python tools/prompt_14.py --show 4A    # 控制台打印 4A 原文（终端里可直接全选复制）
    python tools/prompt_14.py --check      # 只校验，失败返回退出码 1（可用于提交前检查）
    python tools/prompt_14.py --diff 4A 从Dify粘回来的.txt   # 与粘贴回来的文本比对（忽略空行/行尾空格）

粘贴要点（脚本会反复提醒）：
    ④A：system 整段替换；user 消息保持 {{#sys.query#}}；kb_advice 变量必须留在 system 里。
    ④B：同样整段替换。
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # plc-monitor/
DOC = ROOT / "提示词_#14_v1.md"
OUT_DIR = ROOT / "exports"

KB_VAR = "{{#1760000000003.kb_advice#}}"
QUERY_VAR = "{{#sys.query#}}"

COMMON_REQUIRED = [
    "安全红线", "严禁建议修改 PLC 参数", "严禁建议短接",
    "判断：", "排除：①", "处置：1)", "升级：", "提醒：",
    "[依据: 变量=值]", "无法判断：", "需要：", "反例",
    "【事实边界", "上一轮的数值不得当成本轮事实", "必须按上面的格式给判断",
    "写依据时换成真实的变量名和数值",
    "≤300 字",
]
TAIL_REMIND = "提醒：涉及停电"      # 用作定位的完整行首，避免误匹配正文里的「提醒」二字

SPEC = {
    "4A": {
        "title": "④A 有对策·生成方案",
        "required": ["[对策库: 条目标题]", KB_VAR, "按这五行排列"],
        "forbidden": ["暂无匹配条目", "按这六行排列"],
        # 格式块五行必须按序出现（顺序错了模型会照错的顺序输出）
        "order": ["判断：", "排除：①", "处置：1)", "升级：", TAIL_REMIND],
        "paste": "粘贴到 Dify ④A 节点的 system 消息；user 消息保持 {{#sys.query#}}；"
                 "kb_advice 变量不能删，否则对策库内容进不来。",
    },
    "4B": {
        "title": "④B 无对策·如实标注",
        "required": ["按这六行排列", "对策库：暂无匹配条目", "不得编造对策库条目标题"],
        "forbidden": [KB_VAR, "按这五行排列"],
        "order": ["判断：", "对策库：暂无匹配条目", "排除：①", "处置：1)", "升级：", TAIL_REMIND],
        "paste": "粘贴到 Dify ④B 节点的 system 消息；user 消息保持 {{#sys.query#}}。",
    },
}
MAX_CHARS = 1800     # 超过视为异常（提示词膨胀会挤掉模型对上下文的注意力）。
# 2026-12-10 由 1500 上调：新增【事实边界】与反例 5 是实跑缺陷驱动（跨轮挪用数值、# 有数据也跳到「无法判断」），两段各多约 150 字，仍在一屏内。


def load_prompts(doc=DOC):
    """从文档里取 ④A / ④B 的代码块。返回 {"4A": str, "4B": str}。"""
    if not doc.exists():
        raise SystemExit(f"找不到提示词文档：{doc}")
    lines = doc.read_text(encoding="utf-8").splitlines()
    out = {}
    for key, pattern in (("4A", r"^##\s*一、.*④A"), ("4B", r"^##\s*二、.*④B")):
        start = next((i for i, ln in enumerate(lines) if re.match(pattern, ln)), None)
        if start is None:
            raise SystemExit(f"文档里找不到 {key} 小节（期望标题形如「## 一、④A …」）")
        fence_start = next((i for i in range(start + 1, len(lines))
                            if lines[i].strip().startswith("```")), None)
        if fence_start is None:
            raise SystemExit(f"{key} 小节里没有代码块")
        fence_end = next((i for i in range(fence_start + 1, len(lines))
                          if lines[i].strip().startswith("```")), None)
        if fence_end is None:
            raise SystemExit(f"{key} 代码块没有结束标记 ```")
        out[key] = "\n".join(lines[fence_start + 1:fence_end]).rstrip() + "\n"
    return out


def validate(key, text):
    """返回 (错误列表, 提示列表)。错误=必须修，提示=看看就好。"""
    problems, notes = [], []
    for token in COMMON_REQUIRED + SPEC[key]["required"]:
        if token not in text:
            problems.append(f"缺少必备内容：{token}")
    for token in SPEC[key]["forbidden"]:
        if token in text:
            problems.append(f"出现不该有的内容：{token}")
    order = SPEC[key].get("order") or []
    idx = [(token, text.find(token)) for token in order]
    missing = [t for t, i in idx if i < 0]
    if not missing:                      # 有缺失时由上面的必填检查报，避免重复噪音
        pos = [i for _, i in idx]
        if pos != sorted(pos):
            problems.append("格式块行序不对：" + " → ".join(t[:8] for t, _ in
                                                        sorted(idx, key=lambda x: x[1])))
    if "```" in text:
        problems.append("正文里混入了代码块标记 ```（粘贴时会带进 Dify）")
    if QUERY_VAR in text:
        problems.append(f"正文里出现 {QUERY_VAR}（user 消息才用它，system 里不要写）")
    if len(text) > MAX_CHARS:
        notes.append(f"长度 {len(text)} 字，超过 {MAX_CHARS}：确认是否误粘了别的内容")
    if "\t" in text:
        notes.append("含制表符，Dify 里可能显示为跳动缩进，建议换空格")
    return problems, notes


def cmd_list(prompts):
    ok = True
    for key in ("4A", "4B"):
        text = prompts[key]
        problems, notes = validate(key, text)
        ok = ok and not problems
        print(f"\n{key} · {SPEC[key]['title']}")
        print(f"  长度 {len(text)} 字 / {len(text.splitlines())} 行")
        print(f"  粘贴位置：{SPEC[key]['paste']}")
        if problems:
            for p in problems:
                print(f"  ✗ {p}")
        else:
            print("  ✓ 结构校验通过")
        for n in notes:
            print(f"  ! {n}")
    print("\n数据源：" + str(DOC.relative_to(ROOT.parent)))
    return ok


def cmd_show(prompts, key):
    sys.stdout.write(prompts[key])
    return True


def cmd_save(prompts):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ok = True
    for key in ("4A", "4B"):
        text = prompts[key]
        problems, _ = validate(key, text)
        ok = ok and not problems
        path = OUT_DIR / f"prompt-{key}.txt"
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"已导出 {path}（{len(text)} 字）")
    print("\n打开方式：记事本 → Ctrl+A → Ctrl+C → 粘到 Dify 对应节点")
    print("提醒：④A 的 user 消息保持 {{#sys.query#}}，system 里的 kb_advice 变量不要删。")
    return ok


def _normalize(text):
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return [ln for ln in lines if ln.strip()]


def cmd_diff(prompts, key, path):
    target = Path(path)
    if not target.exists():
        raise SystemExit(f"找不到文件：{target}")
    want = _normalize(prompts[key])
    got = _normalize(target.read_text(encoding="utf-8", errors="replace"))
    if want == got:
        print(f"{key} 与文档完全一致（忽略空行与行尾空格），可以放心用。")
        return True
    print(f"{key} 与文档不一致：文档 {len(want)} 行 / 粘贴内容 {len(got)} 行")
    for i, (a, b) in enumerate(zip(want, got)):
        if a != b:
            print(f"  首个差异在第 {i + 1} 行：")
            print(f"    期望：{a[:120]}")
            print(f"    实际：{b[:120]}")
            break
    else:
        longer = want if len(want) > len(got) else got
        side = "文档" if len(want) > len(got) else "粘贴内容"
        print(f"  前 {min(len(want), len(got))} 行相同，{side}多出第 {min(len(want), len(got)) + 1} 行："
              f"{longer[min(len(want), len(got))][:120]}")
    return False


def main():
    ap = argparse.ArgumentParser(description="导出/校验 #14 提示词（④A / ④B）")
    ap.add_argument("--show", choices=["4A", "4B"], help="打印指定提示词原文")
    ap.add_argument("--save", action="store_true", help="导出到 exports/prompt-4A.txt / prompt-4B.txt")
    ap.add_argument("--check", action="store_true", help="只校验，失败退出码 1")
    ap.add_argument("--diff", nargs=2, metavar=("4A|4B", "FILE"),
                    help="与粘贴回来的文本比对（忽略空行与行尾空格）")
    args = ap.parse_args()

    prompts = load_prompts()
    if args.show:
        ok = cmd_show(prompts, args.show)
    elif args.save:
        ok = cmd_list(prompts) and cmd_save(prompts)
    elif args.diff:
        key = args.diff[0]
        if key not in SPEC:
            raise SystemExit("第一个参数只能是 4A 或 4B")
        ok = cmd_diff(prompts, key, args.diff[1])
    else:
        ok = cmd_list(prompts)
        if args.check:
            ok = ok and all(not validate(k, prompts[k])[0] for k in ("4A", "4B"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
