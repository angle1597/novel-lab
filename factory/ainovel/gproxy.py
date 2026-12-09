#!/usr/bin/env python3
"""本地小中转（2026-12-09 第7轮）：ainovel-cli → 127.0.0.1 → Gemini OpenAI 兼容端点。
解决三个坑：
1. Gemini 3 多轮工具调用要回传 thought_signature，ainovel-cli v0.7.10 不回传 → 400。
   中转把响应里的真签名按 tool_call id 记下，下次请求原样补回；记不到的补 Google 文档给的跳过值
   "skip_thought_signature_validator"（ai.google.dev/gemini-api/docs/thought-signatures FAQ）。
2. 同一会话跨厂商带进来的 reasoning_content / reasoning 字段，Gemini 不认 → 发出前删掉。
3. 免费档 429：同一请求在 (key, 模型) 候选里依次换，都是 Gemini 同格式，会话不坏；全都 429 才把 429 交回引擎。
引擎只看见一个模型名（ROUTE_MODEL），真实模型由候选表决定。密钥只从环境变量读，不打印。
用法：GEMINI_API_KEY=.. GEMINI_API_KEY_2=.. GPROXY_MODELS="gemini-3.5-flash-lite,gemini-2.5-flash-lite" python3 gproxy.py 8787
"""
import json, os, sys, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UP = os.getenv("GPROXY_UP", "https://generativelanguage.googleapis.com/v1beta/openai")
SKIP = "skip_thought_signature_validator"
KEYS = [k for k in (os.getenv("GEMINI_API_KEY", "").strip(), os.getenv("GEMINI_API_KEY_2", "").strip()) if k]
MODELS = [m.strip() for m in os.getenv("GPROXY_MODELS", "").split(",") if m.strip()]
if not KEYS or not MODELS: sys.exit("gproxy: 缺 GEMINI_API_KEY 或 GPROXY_MODELS")
# 候选：先同模型换 key，再换下一个模型
CANDS = [(ki, m) for m in MODELS for ki in range(len(KEYS))]
SIGS, LOCK = {}, threading.Lock()
cool = {}  # (ki, m) -> 冷却到的时间戳
STATS = {"req": 0, "429": 0, "sig_real": 0, "sig_skip": 0}

def log(*a): print(time.strftime("%H:%M:%S"), *a, file=sys.stderr, flush=True)

def remember(tc):
    sig = ((tc.get("extra_content") or {}).get("google") or {}).get("thought_signature")
    if sig and tc.get("id"):
        with LOCK: SIGS[tc["id"]] = sig

def fix_body(body):
    for msg in body.get("messages", []):
        for k in ("reasoning_content", "reasoning", "reasoning_details", "thinking"):
            msg.pop(k, None)
        if msg.get("role") != "assistant": continue
        for tc in msg.get("tool_calls") or []:
            g = tc.setdefault("extra_content", {}).setdefault("google", {})
            if g.get("thought_signature"): continue
            with LOCK: sig = SIGS.get(tc.get("id"))
            g["thought_signature"] = sig or SKIP
            STATS["sig_real" if sig else "sig_skip"] += 1
    body.pop("reasoning_effort", None)
    return body

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass

    def _send(self, code, data, ctype="application/json"):
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            ids = [os.getenv("ROUTE_MODEL", "auto-lite")] + MODELS
            return self._send(200, json.dumps({"object": "list", "data": [{"id": i, "object": "model"} for i in ids]}).encode())
        self._send(404, b'{"error":"not found"}')

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        sub = self.path.split("/v1", 1)[-1] if "/v1" in self.path else self.path
        if sub.startswith("beta/openai"): sub = sub[len("beta/openai"):]
        try: body = fix_body(json.loads(raw))
        except Exception: return self._send(400, b'{"error":"bad json"}')
        stream = bool(body.get("stream"))
        STATS["req"] += 1
        last = None
        for attempt in range(8):
            for ki, m in CANDS:
                if cool.get((ki, m), 0) > time.time(): continue
                body["model"] = m
                req = urllib.request.Request(UP + sub, data=json.dumps(body).encode(), method="POST", headers={
                    "Content-Type": "application/json", "Authorization": "Bearer " + KEYS[ki], "User-Agent": "novel-lab-gproxy/1.0"})
                try:
                    r = urllib.request.urlopen(req, timeout=600)
                except urllib.error.HTTPError as e:
                    data = e.read()
                    if e.code in (404, 429, 500, 503):
                        STATS["429"] += e.code == 429
                        txt = data.decode("utf-8", "replace")
                        # 404=模型对本 key 不可用（如 2.5 系“no longer available to new users”）→ 整轮不再试；每日额度用完冷却 1 小时
                        sec = 86400 if e.code == 404 else 3600 if (e.code == 429 and "PerDay" in txt) else 60 if e.code == 429 else 15
                        cool[(ki, m)] = time.time() + sec
                        q = [w for w in ("PerDay", "PerMinute") if w in txt]
                        log(f"key{ki+1}/{m} HTTP {e.code}{'(' + q[0] + ')' if q else ''}，冷却{sec}秒，换下一个候选"); last = (e.code, data); continue
                    log(f"key{ki+1}/{m} HTTP {e.code}: {data[:300]!r}")
                    return self._send(e.code, data)
                except Exception as e:
                    log(f"key{ki+1}/{m} 连接错误 {type(e).__name__}"); last = (502, b'{"error":"upstream"}'); continue
                STATS[m] = STATS.get(m, 0) + 1
                return self._relay(r, stream, ki, m)
            wait = max(5, min(60, min(cool.values(), default=time.time()) - time.time()))
            log(f"全部候选不可用，等 {int(wait)} 秒（第{attempt+1}次）"); time.sleep(wait)
        code, data = last or (429, b'{"error":"all candidates exhausted"}')
        if code == 404: code = 429  # 让引擎按限流重试，而不是当成致命错误暂停
        self._send(code, data)

    def _relay(self, r, stream, ki, m):
        if not stream:
            data = r.read()
            try:
                d = json.loads(data)
                for ch in d.get("choices", []):
                    for tc in (ch.get("message") or {}).get("tool_calls") or []: remember(tc)
            except Exception: pass
            return self._send(200, data)
        self.send_response(200); self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache"); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
        ids = {}  # 流式里 tool_call 的 index -> id
        for line in r:
            s = line.strip()
            if s.startswith(b"data:") and s[5:].strip() not in (b"", b"[DONE]"):
                try:
                    d = json.loads(s[5:])
                    for ch in d.get("choices", []):
                        for tc in (ch.get("delta") or {}).get("tool_calls") or []:
                            if tc.get("id"): ids[tc.get("index", 0)] = tc["id"]
                            elif tc.get("index", 0) in ids: tc = {**tc, "id": ids[tc["index"]]}
                            remember(tc)
                except Exception: pass
            try:
                self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line)); self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                log(f"key{ki+1}/{m} 引擎提前断开流"); return
        try:
            self.wfile.write(b"0\r\n\r\n"); self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError): pass

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8787
    log(f"gproxy 监听 127.0.0.1:{port}，{len(KEYS)} 个 key，候选模型 {MODELS}")
    def stats():
        while True:
            time.sleep(600); log("统计", json.dumps(STATS))
    threading.Thread(target=stats, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
