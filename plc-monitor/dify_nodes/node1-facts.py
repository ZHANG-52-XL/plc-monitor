import re

# 桥接把现场事实写成「设备；键 值；键 值」的定长句，这里只做结构化还原，不做任何推断。
FIELDS = ("变量", "类型", "当前值", "限值", "对策主题", "已持续")

def main(query: str) -> dict:
    body = re.sub(r"<KB_JSON>.*?</KB_JSON>", " ", query or "", flags=re.S)
    body = body.split("请给出最可能原因")[0]
    has_dev = "：" in body
    seg = body.split("：", 1)[1] if has_dev else body

    parts = [p.strip() for p in re.split(r"[；;]", seg) if p.strip()]
    dev = "未指明设备"
    # 只有桥接的定长句才把「：」后第一段当设备名；自由提问不乱猜
    if has_dev and parts and not any(parts[0].startswith(f + " ") for f in FIELDS):
        dev, parts = parts[0], parts[1:]
    elif not has_dev:
        parts = []

    facts = {}
    for part in parts:
        key, _, val = part.partition(" ")
        if key in FIELDS and val.strip():
            facts[key] = val.strip().rstrip("。")

    return {
        "device": dev,
        "current": facts.get("当前值", ""),
        "limit": facts.get("限值", ""),
        "kind": facts.get("类型", ""),
        "facts": " ".join(f"{k}={v}" for k, v in facts.items()) or "无结构化事实",
    }
