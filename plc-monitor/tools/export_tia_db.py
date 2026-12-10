"""从运行中的 TIA Portal 导出 PLC 数据块（DB）与变量表，供 devices.json 对照。

原理：通过 TIA Openness MCP 宿主（stdio）调用 ExportPlcBlock，把块的 SimaticML XML
导出到宿主自己的 exports 目录，再复制到本项目。全程只读，不写 PLC、不改工程。

用法：
    python tools/export_tia_db.py --block 数据块_1 --pid 19508
    python tools/export_tia_db.py --list            # 只列工程树与块清单

前置条件：
    1. TIA Portal 已打开目标工程（本脚本不负责启动 TIA）；
    2. 当前用户属于 Windows 组 "Siemens TIA Openness"；
    3. 宿主路径见下方常量，版本升级后需同步。

注意：MCP 宿主的 outputRoot 之外的目录需要交互确认，脚本因此先导出到 outputRoot
再复制，避免卡在 CONFIRMATION_REQUIRED。
"""
from __future__ import annotations

import argparse
import json
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

EXE = r"D:\TiaMcp4\package\TIA_MCP_v4.0.1_20261127\runtime\v20\TiaMcp.FoundationHost.exe"
BUNDLE = r"D:\TiaMcp4\package\TIA_MCP_v4.0.1_20261127"
PORTAL = r"D:\TIAV20\1\Portal V20"
DEFAULT_PROJECT = r"D:\BOTUCHENGXU\SHIYAN\SHIYAN.ap20"
OUT_DIR = Path(__file__).resolve().parent.parent / "exports" / "tia"


class McpClient:
    """最小 MCP stdio 客户端：只实现 initialize / tools.call。"""

    def __init__(self):
        self.proc = subprocess.Popen(
            [EXE, "--release-key", "20", "--bundle-root", BUNDLE,
             "--tia-portal-location", PORTAL],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0,
        )
        self._lines: queue.Queue = queue.Queue()
        self._stderr: list[str] = []
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        self._next_id = 0

    def _read_stdout(self):
        for raw in iter(self.proc.stdout.readline, b""):
            self._lines.put(raw)
        self._lines.put(None)

    def _read_stderr(self):
        for raw in iter(self.proc.stderr.readline, b""):
            self._stderr.append(raw.decode("utf-8", "replace").rstrip())

    def _send(self, payload: dict):
        self.proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def request(self, method: str, params: dict | None = None, timeout: int = 300):
        self._next_id += 1
        rid = self._next_id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        while True:
            try:
                raw = self._lines.get(timeout=timeout)
            except queue.Empty:
                raise TimeoutError(f"{method} 超时 {timeout}s")
            if raw is None:
                raise RuntimeError("MCP 宿主已退出")
            text = raw.decode("utf-8", "replace").strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == rid:
                return msg

    def notify(self, method: str, params: dict | None = None):
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def call(self, name: str, args: dict | None = None, timeout: int = 300):
        resp = self.request("tools/call", {"name": name, "arguments": args or {}}, timeout)
        return unwrap(resp)

    def close(self):
        for closer in (self.proc.stdin.close, self.proc.terminate):
            try:
                closer()
            except Exception:
                pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


def unwrap(resp) -> tuple[dict | None, str]:
    """把 tools/call 结果拆成 (解析后的 JSON, 原始文本)。"""
    if resp is None:
        return None, "<无响应>"
    if "error" in resp:
        return None, "ERROR " + json.dumps(resp["error"], ensure_ascii=False)
    texts = [i.get("text", "") for i in resp.get("result", {}).get("content", [])
             if i.get("type") == "text"]
    text = "\n".join(texts)
    try:
        return json.loads(text), text
    except json.JSONDecodeError:
        return None, text


def connect(client: McpClient, pid: int, project: str) -> str:
    """连接进程 + 绑定工程，返回 softwarePath。"""
    client.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                  "clientInfo": {"name": "plc-monitor", "version": "1.0"}})
    client.notify("notifications/initialized")

    data, raw = client.call("ConnectPortal", {"processId": pid, "takeOver": True})
    if not (data or {}).get("ok"):
        raise RuntimeError(f"ConnectPortal 失败：{raw[:300]}")

    data, raw = client.call("AttachOpenProject", {
        "projectName": Path(project).stem, "expectedProjectFile": project})
    if not (data or {}).get("ok"):
        raise RuntimeError(f"AttachOpenProject 失败：{raw[:300]}")

    data, raw = client.call("GetProjectTree", {})
    text = (data or {}).get("data", {}).get("value") or raw
    for line in text.splitlines():
        if "softwarePath=" in line:
            return line.split("softwarePath=")[1].rstrip("]").strip()
    raise RuntimeError("工程树里没找到 softwarePath")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从 TIA Portal 导出 DB 定义（只读）")
    ap.add_argument("--pid", type=int, default=0, help="TIA Portal 进程 ID（--list 时必填）")
    ap.add_argument("--project", default=DEFAULT_PROJECT, help="工程文件绝对路径")
    ap.add_argument("--block", default="", help="要导出的块名，如 数据块_1")
    ap.add_argument("--out", default=str(OUT_DIR), help="导出文件存放目录")
    ap.add_argument("--list", action="store_true", help="只列出块清单，不导出")
    args = ap.parse_args(argv)

    if not args.pid:
        ap.error("必须提供 --pid（可用 PowerShell: Get-Process Siemens.Automation.Portal 查）")

    client = McpClient()
    try:
        soft = connect(client, args.pid, args.project)
        print(f"[ok] softwarePath = {soft}", flush=True)

        if args.list or not args.block:
            data, raw = client.call("ListPlcBlocks", {"softwarePath": soft, "limit": 100})
            items = (data or {}).get("data", {}).get("items", [])
            print(f"[ok] 块清单 {len(items)} 条：")
            for it in items:
                num = next((a["value"] for a in it.get("attributes", [])
                            if a.get("name") == "Number"), "?")
                print(f"  {it.get('typeName'):4s} No.{num:<4} {it.get('path')}")
            return 0

        # 宿主 outputRoot 之外的目录需要交互确认，先导到 outputRoot 再复制
        state, _ = client.call("GetSessionState", {})
        out_root = (state or {}).get("data", {}).get("outputRoot")
        stage_dir = Path(out_root) if out_root else Path(args.out)
        stage_dir.mkdir(parents=True, exist_ok=True)
        print(f"[dbg] out_root={out_root!r} stage={stage_dir} exists={stage_dir.is_dir()}", flush=True)

        # 宿主从不覆盖同名文件，且文件名由块名决定 —— 每次用带时间戳的子目录
        stamp = time.strftime("%Y%m%d_%H%M%S")
        stage_dir = stage_dir / f"exp_{stamp}"
        stage_dir.mkdir(parents=True, exist_ok=True)
        data, raw = client.call("ExportPlcBlock", {
            "softwarePath": soft, "blockPath": args.block,
            "exportDirectory": str(stage_dir),
            "dryRun": False, "confirm": True,
            "stripVolatile": True, "expectedProjectFile": args.project,
        })
        if not (data or {}).get("ok"):
            print(f"[fail] {raw[:2000]}")
            return 1

        produced = (data.get("data") or {}).get("outputFile")
        if not produced:
            print(f"[fail] 未返回 outputFile：{raw[:300]}")
            return 1
        target = Path(args.out)
        target.mkdir(parents=True, exist_ok=True)
        dest = target / Path(produced).name
        shutil.copy2(produced, dest)
        print(f"[ok] 已导出 {dest}（{dest.stat().st_size} 字节）")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
