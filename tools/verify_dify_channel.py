"""Dify OpenAI-API-compatible 插件通道验证（最终版，2026-12-06 通过）

验证的核心假设：
  Dify 插件把 credentials.extra_headers 作为 default_headers 传给 openai.OpenAI(...)。
  只要 extra_headers 里显式给出 Authorization，就会覆盖 SDK 由 api_key 自动生成的 Bearer。

实测结论（openai SDK 3.65.0 + 真实 WorkBuddy 端点）：
  A) api_key='x' + Authorization=''      -> PASS  (流式回答正常)
  B) api_key='x' + Authorization='Bearer' -> PASS
  C) api_key='x' + 不覆盖                -> FAIL 401 (SDK 自动发 Bearer x)
  D) Authorization='Bearer ' (带尾空格)  -> FAIL httpx LocalProtocolError (非法 header)

因此 Dify 配置必须是：
  API Key: 任意占位值（如 x，不能留空——新 SDK 会拒绝空凭据）
  extra_headers: {
    "Authorization": "Bearer",           # 注意：无尾随空格
    "x-wb-webapp-access-key": "<key>",
    "Origin": "<workbench domain>"
  }
  Model: auto, Streaming: 必须开启
"""
import sys
from openai import OpenAI
import httpx2  # SDK 3.65.0 使用的 HTTP 库（httpx 重命名为 httpx2）

BASE = "https://zxl-workbench-69134.app.workbuddy.host/.cloud/llm"
KEY = "wbpk_O1vuUG8s0OxuacIK8x1Bqq_NTn4j7qdi6ydShBm4QyaxvmoiWpft8rR"
ORIGIN = "https://zxl-workbench-69134.app.workbuddy.host"

# 模拟 Dify 插件 _create_openai_client 的最终可行配置
DIFY_API_KEY = "x"  # 占位值；留空会被 SDK 拒绝
EXTRA_HEADERS = {
    "Authorization": "Bearer",           # 无尾空格，覆盖 SDK 自动 Bearer
    "x-wb-webapp-access-key": KEY,
    "Origin": ORIGIN,
}

print("=== Config (mirrors working Dify plugin setup) ===")
print(f"api_key            = {DIFY_API_KEY!r}")
print(f"default_headers    = { {k: (v[:12]+'...' if k=='x-wb-webapp-access-key' else v) for k,v in EXTRA_HEADERS.items()} }")
print()

# 本地 WorkBuddy 代理会拦截此域名，显式禁用（Dify 部署在桥接电脑上时无需此项）
client = OpenAI(
    api_key=DIFY_API_KEY,
    base_url=BASE,
    default_headers=EXTRA_HEADERS,
    timeout=60,
    http_client=httpx2.Client(trust_env=False, timeout=60),
)

print("=== Streaming request ===")
try:
    stream = client.chat.completions.create(
        model="auto",
        stream=True,
        messages=[
            {"role": "system", "content": "只回答一个字：通"},
            {"role": "user", "content": "测试"},
        ],
    )
    collected = ""
    n = 0
    for chunk in stream:
        n += 1
        delta = chunk.choices[0].delta
        content = delta.content or ""
        if content:
            collected += content
        if n <= 3:
            print(f"  chunk {n}: content={content!r} reasoning={bool(getattr(delta, 'reasoning_content', None))}")
    print(f"total chunks: {n}")
    print(f"collected content: {collected!r}")
    print()
    print("RESULT: PASS - default_headers Authorization override works; real streamed answer received.")
except Exception as e:
    print(f"RESULT: FAIL - {type(e).__name__}: {e}")
    sys.exit(1)
