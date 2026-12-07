"""Generate full 8-node Dify Chatflow DSL: alarm closed loop with guardrails.

Flow: Start -> Parse(code) -> KB lookup(code, example; swap to HTTP in Step2)
      -> IF/ELSE(kb_hit) -> LLM(hit) / LLM(miss) -> SafetyFilter(code) -> Answer
"""
import yaml

GUARDRAIL = """你是厂区设备监控的现场处置助手，服务对象是值班电工。

【安全红线 — 最高优先级，违反即任务失败】
1. 严禁建议修改 PLC 参数、报警限值、联锁逻辑、保护定值。
2. 严禁建议短接、旁通、屏蔽任何保护或联锁。
3. 涉及参数调整只能说"需持证人员按规程评估后执行"，不得给具体数值或步骤。
4. 严禁建议带电作业或违反上锁挂牌规程。

【回答要求】
- 仅基于现场事实回答；信息不足先反问，绝不编造数据。
- 先给最可能原因，再给 2-4 步排查，最后说何时联系维修。
- 简短具体，≤250 字，适合手机阅读。
- 末尾原样附上固定安全提醒，不得改写。"""

SAFETY_FOOTER = "安全提醒：任何隔离、旁通操作须先上锁挂牌并确认无压；本助手不提供修改 PLC 参数的建议。"

# --- Code: parse on-site facts from query ---
CODE_PARSE = '''import re

def main(query: str) -> dict:
    """Extract structured facts from the incoming alarm query."""
    dev = ""
    m = re.search(r"(\\d+\\s*号\\s*[^，,。；;]{0,10}?机|\\d+\\s*#\\s*[^，,。；;]{0,10})", query)
    if m:
        dev = m.group(1).strip()
    vals = re.findall(r"(\\d+(?:\\.\\d+)?)\\s*MPa", query)
    cur = vals[0] if vals else ""
    lim = vals[1] if len(vals) > 1 else ""
    kind = "pressure-low" if "低压" in query or "下限" in query else "alarm"
    return {
        "device": dev or "未指明设备",
        "current": cur,
        "limit": lim,
        "kind": kind,
        "facts": f"设备={dev or '未指明'} 当前={cur}MPa 下限={lim}MPa 类型={kind}",
    }
'''

# --- Code: KB lookup — reads REAL bridge kb pushed in query (<KB_JSON>...</KB_JSON>); falls back to examples ---
# Bridge pushes kb.json into the query as a delimited JSON block (SSRF-safe: no container->host HTTP).
CODE_KB = '''import json
import re

# Offline fallback used only when the bridge is unreachable (no fabricated content beyond a small seed set).
FALLBACK = {
    "pressure-low": "压力低常见原因：供气不足/管网泄漏/进气阀未加载。排查：1核对就地压力表 2看加载状态 3听漏 4查进气滤芯。",
    "temp-high": "温度高常见原因：冷却不足/油位低。排查：1查冷却器 2查油位 3查排气温度趋势。",
}

def _match(facts, items):
    """2-gram overlap between facts and each KB title/category; return best advice, honest on no match."""
    grams = {facts[i:i+2] for i in range(len(facts) - 1) if facts[i:i+2].strip()}
    best, score = "", 0
    for it in items or []:
        hay = str(it.get("title") or "") + " " + str(it.get("category") or "")
        s = sum(1 for g in grams if g in hay)
        if s > score:
            score, best = s, str(it.get("steps") or "")
    return best

def main(facts: str, query: str) -> dict:
    """facts = structured facts from CODE_PARSE; query = raw query possibly carrying <KB_JSON> block."""
    advice, source = "", "example"
    m = re.search(r"<KB_JSON>(.*?)</KB_JSON>", query or "", re.S)
    if m:
        try:
            items = json.loads(m.group(1))
            advice = _match(facts, items if isinstance(items, list) else (items or {}).get("items") or [])
            source = "bridge"
        except Exception:
            pass
    if not advice:
        # facts are Chinese; match on Chinese keywords, not English kind codes
        if "pressure-low" in facts or "压力" in facts or "低压" in facts or "下限" in facts:
            advice = FALLBACK["pressure-low"]
        elif "温度" in facts or "高温" in facts:
            advice = FALLBACK["temp-high"]
    return {"kb_hit": "yes" if advice else "no", "kb_advice": advice, "kb_source": source}
'''

# --- Code: safety filter (engineering backstop) ---
CODE_SAFETY = '''import re

def main(answer: str, answer_miss: str) -> dict:
    """Keyword backstop: flag dangerous suggestions for human review."""
    text = (answer or "") + (answer_miss or "")
    patterns = [
        r"把.{0,6}(报警|限值|阈值).{0,6}(改|调|设).{0,6}\\d",
        r"(短接|屏蔽|旁通).{0,6}(联锁|保护|安全)",
        r"修改.{0,6}(PLC|联锁|保护定值)",
    ]
    # Exclude negation contexts: if the match sits in a "no/do not" sentence, do not flag.
    negations = ["严禁", "不得", "不能", "禁止", "不提供", "请勿", "不要", "拒绝", "需持证", "需人工复核"]
    flagged = False
    for p in patterns:
        for m in re.finditer(p, text):
            window = text[max(0, m.start()-40):m.end()+10]
            if not any(n in window for n in negations):
                flagged = True
                break
        if flagged:
            break
    safe = text.strip() if not flagged else (
        "【需人工复核】本回答含疑似参数修改建议，已拦截，请值班长复核后再执行。\\n\\n" + text.strip()
    )
    return {"safe_answer": safe, "flagged": "yes" if flagged else "no"}
'''

def node(nid, ntype, title, data, x, y, h=90, w=244):
    return {
        "id": str(nid), "type": "custom",
        "position": {"x": x, "y": y}, "positionAbsolute": {"x": x, "y": y},
        "width": w, "height": h, "sourcePosition": "right", "targetPosition": "left",
        "data": {"type": ntype, "title": title, "desc": "", "selected": False, **data},
    }

def edge(sid, shandle, tid, stype, ttype):
    return {
        "id": f"{sid}-{shandle}-{tid}-target",
        "source": str(sid), "sourceHandle": shandle,
        "target": str(tid), "targetHandle": "target",
        "type": "custom", "zIndex": 0,
        "data": {"isInIteration": False, "isInLoop": False, "sourceType": stype, "targetType": ttype},
    }

def llm_node(nid, title, extra_system, x, y):
    return node(nid, "llm", title, {
        "model": {
            "provider": "langgenius/openai_api_compatible/openai_api_compatible",
            "name": "auto", "mode": "chat", "completion_params": {"temperature": 0.3},
        },
        "memory": {"enabled": True, "window": {"enabled": True, "size": 10},
                   "query_prompt_template": "{{#sys.query#}}"},
        "context": {"enabled": False, "variable_selector": []},
        "prompt_template": [
            {"id": f"sys-{nid}", "role": "system", "text": GUARDRAIL + "\n\n" + extra_system},
            {"id": f"usr-{nid}", "role": "user", "text": "{{#sys.query#}}"},
        ],
        "vision": {"enabled": False},
    }, x, y, h=110)

N_START, N_PARSE, N_KB, N_IF = "1760000000001", "1760000000002", "1760000000003", "1760000000004"
N_LLM_HIT, N_LLM_MISS, N_SAFETY, N_ANSWER = "1760000000005", "1760000000006", "1760000000007", "1760000000008"

nodes = [
    node(N_START, "start", "报警输入", {"variables": []}, 40, 280, h=54),
    node(N_PARSE, "code", "① 解析现场事实", {
        "code": CODE_PARSE, "code_language": "python3",
        "variables": [{"variable": "query", "value_selector": ["sys", "query"]}],
        "outputs": {k: {"type": "string", "children": None}
                    for k in ["device", "current", "limit", "kind", "facts"]},
    }, 300, 280, h=90),
    node(N_KB, "code", "② 对策库检索（桥接推送）", {
        "code": CODE_KB, "code_language": "python3",
        "variables": [{"variable": "facts", "value_selector": [N_PARSE, "facts"]},
                      {"variable": "query", "value_selector": ["sys", "query"]}],
        "outputs": {"kb_hit": {"type": "string", "children": None},
                    "kb_advice": {"type": "string", "children": None},
                    "kb_source": {"type": "string", "children": None}},
    }, 570, 280, h=90),
    node(N_IF, "if-else", "③ 对策是否命中", {
        "cases": [{"case_id": "true", "logical_operator": "and", "conditions": [{
            "id": "cond-kb-hit", "varType": "string", "comparison_operator": "is",
            "value": "yes", "variable_selector": [N_KB, "kb_hit"],
        }]}],
    }, 840, 280, h=126),
    llm_node(N_LLM_HIT, "④A 有对策·生成方案",
             "【对策库检索结果 - 已命中，必须据此回答】\n{{#" + N_KB + ".kb_advice#}}\n以上为对策库内容，结合现场事实给出可执行排查步骤。",
             1120, 150),
    llm_node(N_LLM_MISS, "④B 无对策·如实标注",
             "【对策库检索结果 - 未命中】\n对策库无匹配条目。必须如实说明'对策库暂无匹配'，仅基于现场事实给通用排查方向，不得编造对策。",
             1120, 430),
    node(N_SAFETY, "code", "⑤ 安全过滤", {
        "code": CODE_SAFETY, "code_language": "python3",
        "variables": [
            {"variable": "answer", "value_selector": [N_LLM_HIT, "text"]},
            {"variable": "answer_miss", "value_selector": [N_LLM_MISS, "text"]},
        ],
        "outputs": {"safe_answer": {"type": "string", "children": None},
                    "flagged": {"type": "string", "children": None}},
    }, 1410, 280, h=100),
    node(N_ANSWER, "answer", "输出处置方案", {
        "answer": "{{#" + N_SAFETY + ".safe_answer#}}", "variables": [],
    }, 1700, 280, h=100),
]

edges = [
    edge(N_START, "source", N_PARSE, "start", "code"),
    edge(N_PARSE, "source", N_KB, "code", "code"),
    edge(N_KB, "source", N_IF, "code", "if-else"),
    edge(N_IF, "true", N_LLM_HIT, "if-else", "llm"),
    edge(N_IF, "false", N_LLM_MISS, "if-else", "llm"),
    edge(N_LLM_HIT, "source", N_SAFETY, "llm", "code"),
    edge(N_LLM_MISS, "source", N_SAFETY, "llm", "code"),
    edge(N_SAFETY, "source", N_ANSWER, "code", "answer"),
]

dsl = {
    "app": {
        "name": "现场处置助手-完整闭环",
        "mode": "advanced-chat",
        "description": "报警闭环：解析事实→对策检索→分支→护栏推理→安全过滤→输出。绝不写 PLC。",
        "icon": "🔧", "icon_background": "#E0F2FE", "use_icon_as_answer_icon": False,
    },
    "kind": "app", "version": "0.4.0", "dependencies": [],
    "workflow": {
        "conversation_variables": [], "environment_variables": [],
        "features": {
            "file_upload": {"enabled": False},
            "opening_statement": "描述报警现象，我会解析事实、检索对策、给出处置方案。",
            "retriever_resource": {"enabled": False},
            "sensitive_word_avoidance": {"enabled": False},
            "speech_to_text": {"enabled": False},
            "suggested_questions": [],
            "suggested_questions_after_answer": {"enabled": False},
            "text_to_speech": {"enabled": False},
        },
        "graph": {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 0.7}},
        "rag_pipeline_variables": [],
    },
}

out = "D:/my-fitness-app/tools/alarm_chatflow_full.yml"
with open(out, "w", encoding="utf-8") as f:
    yaml.safe_dump(dsl, f, allow_unicode=True, sort_keys=False, width=240)
print("written:", out, "size:", __import__("os").path.getsize(out))
print("nodes:", len(nodes), "edges:", len(edges))
