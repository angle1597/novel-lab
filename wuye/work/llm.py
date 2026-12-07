#!/usr/bin/env python3
"""【wuye 版】在大唐 llm.py 基础上加 LLM_PREFER：逗号分隔的组名顺序（gemma,groq,zai,lite,flash,or），设了就所有用途都按这个顺序，避免挤占大唐常用的 flash-lite/flash。
免费模型按用途分流（2026-12 实测限额）：
- Gemini Flash 每模型仅 20 次/天：只留给细纲/开卷卡(plan)。
- Flash-Lite 每模型 500 次/天、15 RPM：写正文(draft)主力。
- Gemma 4 每模型 14400 次/天、30 RPM：体检修改(fix)和追踪(track)主力。
- Z.ai glm-4.7-flash 只允许 1 个并发：作兜底。Groq 12-14 起 100 次/天且 8K TPM：最后兜底。
遇 429 记入 /tmp/llm_exhausted.json 半小时内跳过。用法: LLM_ROLE=draft python3 work/llm.py prompt.txt"""
import sys, os, re, json, time, urllib.request, urllib.error
prompt = open(sys.argv[1], encoding="utf-8").read() if len(sys.argv) > 1 else sys.stdin.read()
ROLE = os.getenv("LLM_ROLE", "draft")
G, Q, O, Z = os.getenv("GEMINI_API_KEY"), os.getenv("GROQ_API_KEY"), os.getenv("OPENROUTER_API_KEY"), os.getenv("ZAI_API_KEY")
EX = "/tmp/wuye_llm_exhausted.json"; CACHE = "/tmp/gemini_models.json"

def post(url, body, headers, timeout=int(os.getenv("LLM_TIMEOUT", "300"))):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) hark-novel/1.0", **headers})
    return json.load(urllib.request.urlopen(req, timeout=timeout))

def gmodels():
    if os.path.exists(CACHE): return json.load(open(CACHE))
    names = []
    try:
        url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200"
        d = json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"x-goog-api-key": G}), timeout=60))
        names = [m["name"].split("/",1)[1] for m in d.get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
    except Exception as e: sys.stderr.write(f"[llm] list models fail {e}\n")
    json.dump(names, open(CACHE, "w")); return names

def pick(names, must, avoid=()):
    out = [n for n in names if all(k in n for k in must) and not any(a in n for a in avoid)]
    return sorted(out, key=lambda n: ("latest" in n, "preview" in n, "exp" in n, [-ord(c) for c in n]))

def gemini(m):
    d = post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
             {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 1.0, "maxOutputTokens": 16384}},
             {"x-goog-api-key": G})
    c = (d.get("candidates") or [{}])[0]
    fr = c.get("finishReason")
    if fr not in (None, "STOP"): raise RuntimeError(f"finishReason={fr}")   # MAX_TOKENS/SAFETY 等截断稿不收
    return "".join(p.get("text", "") for p in (c.get("content") or {}).get("parts", []) if not p.get("thought"))

def oai(base, key, m, extra=None):
    d = post(base + "/chat/completions", {"model": m, "messages": [{"role": "user", "content": prompt}], "temperature": 0.9, "max_tokens": 8192},
             {"Authorization": f"Bearer {key}", **(extra or {})})
    ch = d["choices"][0]
    if ch.get("finish_reason") not in (None, "stop", "eos"): raise RuntimeError(f"finish_reason={ch.get('finish_reason')}")
    return ch["message"]["content"]

names = gmodels() if G else []
flash = pick(names, ["flash"], ("lite", "image", "tts", "audio", "live", "thinking")) or ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash"]
lite = pick(names, ["flash-lite"], ("image", "tts", "audio", "live")) or ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
gemma = pick(names, ["gemma-4"], ("e2b", "e4b")) or ["gemma-4-31b-it", "gemma-4-26b-a4b-it"]
G_FL = [("gemini", m) for m in flash]; G_LI = [("gemini", m) for m in lite]; G_GE = [("gemini", m) for m in gemma]
ZA = [("zai", "glm-4.7-flash")] if Z else []
GQ = [("groq", "qwen/qwen3.8-27b"), ("groq", "openai/gpt-oss-120b")] if Q else []
# Groq 免费档 TPM 很小，长提示必 413：提示超过 GROQ_MAX_CHARS（默认6000字符）就整组跳过 Groq
GROQ_MAX = int(os.getenv("GROQ_MAX_CHARS", "6000"))
if GQ and len(prompt) > GROQ_MAX:
    sys.stderr.write(f"[llm] skip groq: prompt {len(prompt)} chars > {GROQ_MAX}\n"); GQ = []
OR = [("openrouter", "deepseek/deepseek-chat-v3-0324:free")] if O else []
if not G: G_FL = G_LI = G_GE = []
CHAINS = {"plan": G_FL + G_LI + ZA + G_GE, "draft": G_LI + ZA + G_FL + G_GE + OR + GQ,
          "fix": G_GE + G_LI + ZA + OR + GQ, "track": G_GE + G_LI + ZA + GQ}
CHAIN = CHAINS.get(ROLE, CHAINS["draft"])
PREFER = os.getenv("LLM_PREFER", "").strip()
if PREFER:
    GROUPS = {"gemma": G_GE, "groq": GQ, "zai": ZA, "lite": G_LI, "flash": G_FL, "or": OR}
    CHAIN = [x for g in PREFER.split(",") for x in GROUPS.get(g.strip(), [])]

def exhausted():
    """值是到期时间戳。按天的限额跳过30分钟；按分钟的限额(TPM/RPM)只跳过2分钟，避免把每分钟限流当成用完。"""
    try: d = json.load(open(EX))
    except Exception: d = {}
    return {k: v for k, v in d.items() if v > time.time()}
def mark(k, secs=1800):
    d = exhausted(); d[k] = time.time() + secs; json.dump(d, open(EX, "w"))

call = {"gemini": gemini, "zai": lambda m: oai("https://api.z.ai/api/paas/v4", Z, m),
        "groq": lambda m: oai("https://api.groq.com/openai/v1", Q, m),
        "openrouter": lambda m: oai("https://openrouter.ai/api/v1", O, m, {"X-Title": "hark-novel"})}
for attempt in range(4):
    skip = exhausted()
    for prov, m in CHAIN:
        k = f"{prov}/{m}"
        if k in skip: continue
        try:
            out = call[prov](m)
            if out and len(out.strip()) > 50:
                sys.stdout.write(out); sys.stderr.write(f"[llm] model={k} role={ROLE}\n"); sys.exit(0)
            sys.stderr.write(f"[llm] empty {k}\n")
        except urllib.error.HTTPError as e:
            full = e.read(); body = full[:150]
            msg = " ".join(full.decode("utf-8", "ignore").split())[:260]
            sys.stderr.write(f"[llm] fail {k}: {e.code} {msg}\n")
            if e.code == 429:
                mark(k, 1800 if (b"PerDay" in full or b"per day" in full.lower() or b"daily" in full.lower()) else 120)
            elif e.code == 413: pass   # 只是这条提示太长，不拉黑模型（短提示仍可用）
            elif e.code in (404, 400) and not (prov == "zai" and b"1302" in body): mark(k)
            elif e.code in (500, 502, 503): mark(k, 90)
        except Exception as e:
            sys.stderr.write(f"[llm] fail {k}: {str(e)[:150]}\n")
    time.sleep(45 * (attempt + 1))
sys.stderr.write("[llm] all models failed\n"); sys.exit(1)
