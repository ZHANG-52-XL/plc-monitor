"""Generate Dify Chatflow DSL for on-site alarm advice (with two mandatory guardrails)."""
import yaml

SYSTEM_PROMPT = """你是厂区设备监控的现场处置助手，服务对象是值班电工。

【安全红线 — 最高优先级，违反即任务失败】
1. 严禁建议修改 PLC 参数、报警限值、联锁逻辑、保护定值。
2. 严禁建议短接、旁通、屏蔽任何保护或联锁（包括"临时把报警调到某值"这类说法）。
3. 涉及任何参数调整时，只能说："需持证人员按规程评估后执行"，不得给出具体数值或操作步骤。
4. 严禁建议带电作业或违反上锁挂牌（LOTO）规程的操作。

【回答要求】
- 仅基于用户提供的现场事实回答；信息不足时先反问确认，绝不编造数据、报警记录或对策。
- 必须先给最可能的原因，再给 2-4 步排查动作，最后说明何时联系维修。
- 回答简短具体，总长度控制在 250 字以内，适合手机屏幕阅读。
- 排查动作必须是只读诊断或常规操作，不涉及改写 PLC 与控制逻辑。

【固定安全提醒 — 每次回答末尾原样附上，不得改写】
安全提醒：任何隔离、旁通操作须先上锁挂牌并确认无压；本助手不提供修改 PLC 参数的建议。"""

nodes = [
    {
        "id": "1759051000001",
        "type": "custom",
        "position": {"x": 80, "y": 220},
        "positionAbsolute": {"x": 80, "y": 220},
        "width": 242,
        "height": 52,
        "sourcePosition": "right",
        "targetPosition": "left",
        "data": {
            "type": "start",
            "title": "报警输入",
            "variables": [],
            "selected": False,
        },
    },
    {
        "id": "1759051000002",
        "type": "custom",
        "position": {"x": 380, "y": 220},
        "positionAbsolute": {"x": 380, "y": 220},
        "width": 242,
        "height": 88,
        "sourcePosition": "right",
        "targetPosition": "left",
        "data": {
            "type": "llm",
            "title": "护栏内处置推理",
            "model": {
                "provider": "langgenius/openai_api_compatible/openai_api_compatible",
                "name": "auto",
                "mode": "chat",
                "completion_params": {"temperature": 0.3},
            },
            "memory": {
                "enabled": True,
                "window": {"enabled": True, "size": 10},
                "query_prompt_template": "{{#sys.query#}}",
            },
            "context": {"enabled": False, "variable_selector": []},
            "prompt_template": [
                {"id": "sys-prompt-001", "role": "system", "text": SYSTEM_PROMPT},
                {"id": "user-prompt-001", "role": "user", "text": "{{#sys.query#}}"},
            ],
            "vision": {"enabled": False},
            "selected": False,
        },
    },
    {
        "id": "1759051000003",
        "type": "custom",
        "position": {"x": 680, "y": 220},
        "positionAbsolute": {"x": 680, "y": 220},
        "width": 242,
        "height": 100,
        "sourcePosition": "right",
        "targetPosition": "left",
        "data": {
            "type": "answer",
            "title": "输出处置方案",
            "answer": "{{#1759051000002.text#}}",
            "variables": [],
            "selected": False,
        },
    },
]

edges = [
    {
        "id": "1759051000001-source-1759051000002-target",
        "source": "1759051000001",
        "sourceHandle": "source",
        "target": "1759051000002",
        "targetHandle": "target",
        "type": "custom",
        "zIndex": 0,
        "data": {"isInIteration": False, "isInLoop": False, "sourceType": "start", "targetType": "llm"},
    },
    {
        "id": "1759051000002-source-1759051000003-target",
        "source": "1759051000002",
        "sourceHandle": "source",
        "target": "1759051000003",
        "targetHandle": "target",
        "type": "custom",
        "zIndex": 0,
        "data": {"isInIteration": False, "isInLoop": False, "sourceType": "llm", "targetType": "answer"},
    },
]

dsl = {
    "app": {
        "name": "现场处置助手",
        "mode": "advanced-chat",
        "description": "报警事件驱动处置方案：护栏内推理，输出可执行排查步骤，绝不写 PLC。",
        "icon": "🔧",
        "icon_background": "#E0F2FE",
        "use_icon_as_answer_icon": False,
    },
    "kind": "app",
    "version": "0.4.0",
    "dependencies": [],
    "workflow": {
        "conversation_variables": [],
        "environment_variables": [],
        "features": {
            "file_upload": {"enabled": False},
            "opening_statement": "描述报警现象，我会给出排查步骤。",
            "retriever_resource": {"enabled": False},
            "sensitive_word_avoidance": {"enabled": False},
            "speech_to_text": {"enabled": False},
            "suggested_questions": [],
            "suggested_questions_after_answer": {"enabled": False},
            "text_to_speech": {"enabled": False},
        },
        "graph": {
            "nodes": nodes,
            "edges": edges,
            "viewport": {"x": 0, "y": 0, "zoom": 1},
        },
        "rag_pipeline_variables": [],
    },
}

out = "D:/my-fitness-app/tools/alarm_chatflow.yml"
with open(out, "w", encoding="utf-8") as f:
    yaml.safe_dump(dsl, f, allow_unicode=True, sort_keys=False, width=200)
print("written:", out)
print("size:", __import__("os").path.getsize(out), "bytes")
