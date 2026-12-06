#!/usr/bin/env python3
"""多家免费模型轮换：Gemini → Groq → OpenRouter(:free)。遇 429/5xx/超时自动换下一家。
用法: python3 work/llm.py prompt.txt > out.md  ；密钥来自环境变量，绝不打印。"""
import sys, os, json, time, urllib.request, urllib.error
prompt = open(sys.argv[1], encoding="utf-8").read() if len(sys.argv) > 1 else sys.stdin.read()
G, Q, O, Z = os.getenv("GEMINI_API_KEY"), os.getenv("GROQ_API_KEY"), os.getenv("OPENROUTER_API_KEY"), os.getenv("ZAI_API_KEY")

def post(url, body, headers, timeout=600):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
    return json.load(urllib.request.urlopen(req, timeout=timeout))

def gemini(m):
    d = post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
             {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 1.0, "maxOutputTokens": 16384}},
             {"x-goog-api-key": G})
    return "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])

def oai(base, key, m, extra=None):
    d = post(base + "/chat/completions", {"model": m, "messages": [{"role": "user", "content": prompt}], "temperature": 0.9, "max_tokens": 8192},
             {"Authorization": f"Bearer {key}", **(extra or {})})
    return d["choices"][0]["message"]["content"]

CHAIN = []
if G: CHAIN += [("gemini", m, lambda m=m: gemini(m)) for m in ["gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.8-flash", "gemini-flash-latest"]]
if Z: CHAIN += [("zai", m, lambda m=m: oai("https://api.z.ai/api/paas/v4", Z, m)) for m in ["glm-4.7-flash"]]
if Q: CHAIN += [("groq", m, lambda m=m: oai("https://api.groq.com/openai/v1", Q, m)) for m in ["qwen/qwen3.8-27b", "openai/gpt-oss-120b"]]
if O: CHAIN += [("openrouter", m, lambda m=m: oai("https://openrouter.ai/api/v1", O, m, {"X-Title": "hark-novel"})) for m in ["deepseek/deepseek-chat-v3-0324:free", "qwen/qwen3-235b-a22b:free"]]

for attempt in range(3):
    for prov, m, fn in CHAIN:
        try:
            out = fn()
            if out and len(out.strip()) > 50:
                sys.stdout.write(out); sys.stderr.write(f"[llm] model={prov}/{m}\n"); sys.exit(0)
            sys.stderr.write(f"[llm] empty {prov}/{m}\n")
        except urllib.error.HTTPError as e:
            sys.stderr.write(f"[llm] fail {prov}/{m}: {e.code} {e.read()[:150]!r}\n")
        except Exception as e:
            sys.stderr.write(f"[llm] fail {prov}/{m}: {str(e)[:150]}\n")
    time.sleep(60 * (attempt + 1))
sys.stderr.write("[llm] all models failed\n"); sys.exit(1)
