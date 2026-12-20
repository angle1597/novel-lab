#!/usr/bin/env python3
"""hani 免费模型调用层（改自 datang/work/llm.py，2026-12-19）。
链：Z.ai glm-4.5-flash 优先 → Gemini Flash-Lite（gemini-3.5-flash-lite 等）→ Gemma 4 → Groq → 魔搭（每 job 限 MS_JOB_CAP 次）。
OpenRouter / NVIDIA / mrouter 不接。role="audit" 时 Gemini 在前（校账尽量与写手不同族）。
熔断共享 /tmp/hani_llm_breaker.json：429 每分钟限额熔 60 秒（Groq 429 即等 60 秒）；日额度熔到重置；鉴权错熔 24 小时。
全部熔断时睡到最早恢复，超过 HANI_DEADLINE（epoch 秒）抛 LLMUnavailable——调用方必须让 run 显性失败。"""
import sys, os, re, json, time, datetime, urllib.request, urllib.error

def _key(name):
    v = (os.getenv(name) or "").strip()
    if v and (not v.isascii() or any(c.isspace() for c in v)):
        sys.stderr.write(f"[llm] {name} 含非 ASCII 字符或空格，这家不用\n"); return None
    return v or None

Z, G1, G2, Q, MS = (_key(k) for k in ("ZAI_API_KEY", "GEMINI_API_KEY", "GEMINI_API_KEY_2", "GROQ_API_KEY", "MODELSCOPE_API_KEY"))
GSLOTS = [(n, k) for n, k in ((1, G1), (2, G2)) if k]
MSM = ("Qwen/Qwen3.5-397B-A17B", "deepseek-ai/DeepSeek-V4.1-Flash-1017", "ZhipuAI/GLM-5.2")
MS_CAP = int(os.getenv("MS_JOB_CAP", "10"))
BREAKER, CACHE, MSCOUNT = "/tmp/hani_llm_breaker.json", "/tmp/hani_gemini_models.json", "/tmp/hani_ms_count.json"
UA = "Mozilla/5.0 (X11; Linux x86_64) hark-novel/1.0"
USAGE = []   # 本进程每次成功调用 (role, model, 秒)

class LLMUnavailable(Exception):
    pass

def _err(m):
    sys.stderr.write(m.rstrip() + "\n"); sys.stderr.flush()

def _post(url, body, headers, timeout=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "User-Agent": UA, **headers})
    return json.load(urllib.request.urlopen(req, timeout=timeout or int(os.getenv("LLM_TIMEOUT", "420"))))

def _gmodels():
    if os.path.exists(CACHE):
        try: return json.load(open(CACHE))
        except Exception: pass
    names = []
    if GSLOTS:
        try:
            req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200", headers={"x-goog-api-key": GSLOTS[0][1], "User-Agent": UA})
            d = json.load(urllib.request.urlopen(req, timeout=60))
            names = [m["name"].split("/", 1)[1] for m in d.get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
        except Exception as e:
            _err(f"[llm] Gemini 模型目录拉取失败 {e}")
    if names: json.dump(names, open(CACHE, "w"))
    return names

def _pick(names, must, avoid=()):
    out = [n for n in names if all(k in n for k in must) and not any(a in n for a in avoid)]
    return sorted(out, key=lambda n: ("latest" in n, "preview" in n, "exp" in n, [-ord(c) for c in n]))

def chains():
    names = _gmodels()
    lite = _pick(names, ["flash-lite"], ("image", "tts", "audio", "live")) or ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
    gemma = _pick(names, ["gemma-4"], ("e2b", "e4b")) or ["gemma-4-31b-it", "gemma-4-26b-a4b-it"]
    ZA = [("zai", "glm-4.5-flash")] if Z else []
    GL = [("gemini", m) for m in lite[:2]] if GSLOTS else []
    GE = [("gemini", m) for m in gemma[:2]] if GSLOTS else []
    GQ = [("groq", "openai/gpt-oss-120b"), ("groq", "qwen/qwen3.8-27b")] if Q else []
    MSC = [("modelscope", m) for m in MSM] if MS else []
    return {"draft": ZA + GL + GE + GQ + MSC, "plan": ZA + GL + GE + GQ + MSC, "audit": GL + GE + ZA + GQ + MSC}

def _load():
    try: d = json.load(open(BREAKER))
    except Exception: d = {}
    now = time.time()
    return {k: v for k, v in d.items() if v.get("until", 0) > now}

def _trip(key, secs, why):
    d = _load(); d[key] = {"until": time.time() + secs, "why": why}
    json.dump(d, open(BREAKER, "w")); _err(f"[llm] 熔断 {key} {int(secs)}秒：{why}")

def _gemini_reset():
    now = datetime.datetime.utcnow(); nxt = now.replace(hour=8, minute=5, second=0, microsecond=0)
    if nxt <= now: nxt += datetime.timedelta(days=1)
    return (nxt - now).total_seconds()

def _ms_take():
    day = (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d")
    try: d = json.load(open(MSCOUNT))
    except Exception: d = {}
    if d.get("day") != day: d = {"day": day, "n": 0}
    if d["n"] >= MS_CAP: return False
    d["n"] += 1; json.dump(d, open(MSCOUNT, "w")); return True

def _gemini(m, prompt, json_mode, key):
    gc = {"temperature": 0.9, "maxOutputTokens": 8192 if "gemma" in m else 32768}
    if json_mode and "gemma" not in m: gc["responseMimeType"] = "application/json"
    d = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
              {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gc}, {"x-goog-api-key": key})
    c = (d.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in (c.get("content") or {}).get("parts") or [] if not p.get("thought"))
    return text, c.get("finishReason", "")

def _oai(base, key, m, prompt, json_mode, extra_body=None):
    body = {"model": m, "messages": [{"role": "user", "content": prompt}], "temperature": 0.9,
            "max_tokens": 16384 if ("qwen" in m.lower() and "groq" not in base) or "qwen3.8" in m else (32768 if ("gpt-oss" in m or "glm" in m.lower()) else 8192)}
    if json_mode: body["response_format"] = {"type": "json_object"}
    body.update(extra_body or {})
    d = _post(base + "/chat/completions", body, {"Authorization": f"Bearer {key}"})
    ch = d["choices"][0]
    text = re.sub(r"<think>.*?</think>", "", ch["message"].get("content") or "", flags=re.S)
    return text, ("MAX_TOKENS" if ch.get("finish_reason") == "length" else ch.get("finish_reason", ""))

def _call(prov, m, prompt, json_mode, gkey=None):
    if prov == "gemini": return _gemini(m, prompt, json_mode, gkey)
    if prov == "zai": return _oai("https://api.z.ai/api/paas/v4", Z, m, prompt, json_mode, {"thinking": {"type": "disabled"}})
    if prov == "groq": return _oai("https://api.groq.com/openai/v1", Q, m, prompt, json_mode)
    if prov == "modelscope": return _oai("https://api-inference.modelscope.cn/v1", MS, m, prompt, json_mode)
    raise ValueError(f"未接入的提供方 {prov}")

def _classify(prov, key, code, body):
    low = body.lower()
    if code == 429:
        if prov == "zai" and "1302" in body: return _trip(key, 60, "Z.ai 1302 并发超限")
        daily = any(s in low.replace("_", "").replace(" ", "") for s in ("perday", "daily", "tpd", "rpd"))
        if prov == "gemini" and daily: return _trip(key, _gemini_reset(), "Gemini 日额度用完")
        if daily or (prov == "zai" and any(c in body for c in ("1113", "1308", "1310"))): return _trip(key, 3600, f"{prov} 日额度/余额")
        if prov == "modelscope" and "balance" in low:
            for mm in MSM: _trip(f"modelscope/{mm}", 3600, "魔搭额度用完")
            return
        return _trip(key, 60, "每分钟限额（429 等 60 秒）")
    if code in (401, 403): return _trip(key, 86400, f"鉴权/禁止 {code}")
    if code in (402, 404): return _trip(key, 86400, f"HTTP {code}")
    if code == 400 and ("api key" in low or "api_key" in low): return _trip(key, 86400, "API key 无效")
    if code >= 500: return _trip(key, 90, f"服务端 {code}")

def _gorder():
    if len(GSLOTS) < 2: return [("gemini", k) for _, k in GSLOTS[:1]]
    return [("gemini" if n == 1 else f"gemini#{n}", k) for n, k in GSLOTS]

def generate(prompt, role="draft", json_mode=False, tag="", min_len=None, avoid_prov=()):
    deadline = float(os.getenv("HANI_DEADLINE") or (time.time() + 3600))
    if min_len is None: min_len = 2 if json_mode else 200
    chain = [x for x in chains().get(role, chains()["draft"]) if x[0] not in avoid_prov]
    if avoid_prov and not chain: raise LLMUnavailable(f"除 {avoid_prov} 外没有别的提供方可用（投票要两个不同模型）")
    if not chain: raise LLMUnavailable("没有任何可用的 API key（检查 secrets）")
    while True:
        tried = 0
        for prov, m, gname, gkey in [(p, m, g, k) for p, m in chain for g, k in (_gorder() if p == "gemini" else [(p, None)])]:
            key = f"{gname}/{m}"
            if key in _load(): continue
            if prov == "modelscope" and not _ms_take():
                _trip(key, 86400, f"魔搭本 job 上限 {MS_CAP} 次"); continue
            if time.time() > deadline: raise LLMUnavailable("到 deadline")
            tried += 1; t0 = time.time()
            try:
                for zi in range(3):   # Z.ai 1305 过载 / 1302 并发：同一模型等 20 秒再试两次，尽量让一章用同一个写手
                    try:
                        text, finish = _call(prov, m, prompt, json_mode, gkey); break
                    except urllib.error.HTTPError as e:
                        if prov == "zai" and e.code == 429 and zi < 2:
                            b = e.read().decode("utf-8", "ignore")
                            if "1305" in b or "1302" in b:
                                _err(f"[llm] zai 过载，20 秒后重试 tag={tag}"); time.sleep(20); continue
                            raise urllib.error.HTTPError(e.url, e.code, e.msg, e.hdrs, __import__("io").BytesIO(b.encode()))
                        raise
                if finish == "MAX_TOKENS": _err(f"[llm] 截断 {key} tag={tag}"); continue
                if text and len(text.strip()) >= min_len:
                    USAGE.append((role, key, round(time.time() - t0, 1)))
                    _err(f"[llm] ok {key} role={role} {time.time()-t0:.0f}s tag={tag}")
                    return {"text": text, "model": key, "prov": prov}
                _err(f"[llm] 空/过短 {key} len={len((text or '').strip())} finish={finish} tag={tag} 开头：{(text or '')[:200]!r} 结尾：{(text or '')[-200:]!r}")
            except urllib.error.HTTPError as e:
                body = " ".join(e.read().decode("utf-8", "ignore").split())
                _err(f"[llm] fail {key} HTTP {e.code} tag={tag}: {body[:400]}")
                _classify(prov, key, e.code, body)
            except Exception as e:
                _err(f"[llm] fail {key} {type(e).__name__} tag={tag}: {str(e)[:300]}")
                _trip(key, 90, f"{type(e).__name__}")
        b = _load()
        wake = min([v["until"] for v in b.values()] or [time.time() + 30])
        if tried and wake - time.time() > 30: wake = time.time() + 30
        if wake > deadline: raise LLMUnavailable("全部模型熔断，恢复时间晚于 deadline")
        _err(f"[llm] 全部不可用，等 {int(wake - time.time())} 秒"); time.sleep(max(5, min(wake - time.time(), 900)))

def get_json(prompt, role="audit", tag="", tries=3, avoid_prov=()):
    """要 JSON；解析失败换下一次调用，最多 tries 次，仍失败抛 ValueError（不吞）。"""
    last = ""
    for i in range(tries):
        r = generate(prompt, role, json_mode=True, tag=f"{tag}#{i}", avoid_prov=avoid_prov)
        t = r["text"].strip(); last = t
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
        m = re.search(r"[\{\[].*[\}\]]", t, re.S)
        try: return json.loads(m.group(0) if m else t, strict=False), r["model"]
        except Exception: _err(f"[llm] JSON 解析失败 {r['model']}：{t[:200]}")
    raise ValueError(f"JSON 连续 {tries} 次解析失败：{last[:300]}")
