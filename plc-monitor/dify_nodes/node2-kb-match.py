import json
import re

def _strip(query):
    """去掉桥接附带的 <KB_JSON> 段，只留真实提问正文。"""
    return re.sub(r"<KB_JSON>.*?</KB_JSON>", " ", query or "", flags=re.S)

def _grams(text):
    t = re.sub(r"\s+", "", str(text or ""))
    return [t[i:i + 2] for i in range(len(t) - 1)]

def _var_name(body):
    m = re.search(r"变量\s*([^\s；;，,。]+)", body)
    return m.group(1) if m else ""

def _by_name(name, items):
    """按变量名兜底：名字的每个 2-gram 必须都出现在某一条的标题/分类里，且只能命中一条。
    命中多条视为歧义，宁可返回未命中——给错对策比说「暂无」危害大得多。"""
    if len(name) < 3:            # 2 字名（如「气压」）2-gram 只有 1 个，没有区分度
        return None
    grams = _grams(name)
    hits = []
    for it in items:
        hay = re.sub(r"\s+", "", str(it.get("title") or "") + str(it.get("category") or ""))
        if all(g in hay for g in grams):
            hits.append(it)
    return hits[0] if len(hits) == 1 else None

def main(facts: str, query: str) -> dict:
    """对策库检索，三级优先：
    ① 提问里的「对策主题 <id>」——变量上绑定的主对策，命中即用（唯一权威信号）；
    ② 变量名兜底（无绑定或绑定失效时）；
    ③ 都不中 → kb_hit=no，交给 ④B 如实说明，不编造。
    """
    body = _strip(query)
    items = []
    m = re.search(r"<KB_JSON>(.*?)</KB_JSON>", query or "", re.S)
    if m:
        try:
            data = json.loads(m.group(1))
            items = data if isinstance(data, list) else (data or {}).get("items") or []
        except Exception:
            items = []
    if not items:
        return {"kb_hit": "no", "kb_advice": "", "kb_source": "empty"}

    by_id = {str(it.get("id") or ""): it for it in items}
    hit, source = None, ""

    mt = re.search(r"对策主题\s*([A-Za-z0-9_\-]+)", body)
    if mt and mt.group(1) in by_id:
        hit, source = by_id[mt.group(1)], "bridge:kbId"
    else:
        hit = _by_name(_var_name(body), items)
        if hit is not None:
            source = "bridge:name"

    if hit is None:
        return {"kb_hit": "no", "kb_advice": "", "kb_source": "bridge"}

    title = str(hit.get("title") or "").strip()
    cat = str(hit.get("category") or "").strip()
    advice = "【对策库条目】" + title + (f"（分类：{cat}）" if cat else "")
    advice += "\n" + str(hit.get("steps") or "").strip()
    return {"kb_hit": "yes", "kb_advice": advice, "kb_source": source}
