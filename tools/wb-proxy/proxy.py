"""Local OpenAI-compatible proxy: accepts standard Bearer, forwards to WorkBuddy endpoint with required headers."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, urllib.request, urllib.error

UPSTREAM = "https://zxl-workbench-69134.app.workbuddy.host/.cloud/llm/chat/completions"
KEY = "wbpk_O1vuUG8s0OxuacIK8x1Bqq_NTn4j7qdi6ydShBm4QyaxvmoiWpft8rR"
ORIGIN = "https://zxl-workbench-69134.app.workbuddy.host"

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n)
        try:
            body = json.loads(raw)
        except Exception:
            self.send_error(400); return
        # normalize: force stream true, system first
        body["stream"] = True
        msgs = body.get("messages", [])
        if not msgs or msgs[0].get("role") != "system":
            msgs.insert(0, {"role": "system", "content": "你是厂区设备现场处置助手，简短具体回答，不编造。"})
            body["messages"] = msgs
        data = json.dumps(body).encode()
        req = urllib.request.Request(UPSTREAM, data=data, method="POST", headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Authorization": "Bearer",
            "x-wb-webapp-access-key": KEY,
            "Origin": ORIGIN,
        })
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                payload = r.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
        except urllib.error.HTTPError as e:
            err = e.read()
            self.send_response(e.code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(err)
        except Exception as e:
            err = json.dumps({"error": str(e)}).encode()
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(err)
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"OK")
    def log_message(self, *a): pass

ThreadingHTTPServer(("0.0.0.0", 18999), Handler).serve_forever()
