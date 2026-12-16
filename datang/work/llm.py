#!/usr/bin/env python3
"""免费模型调用层（《大唐》）。可 import（generate）也可命令行：LLM_ROLE=draft python3 work/llm.py prompt.txt
分流：plan=Gemini Flash 优先（每模型日额度少）；draft=Flash-Lite；fix/track=Gemma 4（额度最宽）；Z.ai glm-4.7-flash、Groq 兜底。
熔断（同一 runner 内各进程共享 /tmp/datang_llm_breaker.json）：
- 429 每分钟限额 → 熔 60 秒；每日额度 → 熔到重置（Gemini 每天 08:00 UTC = 北京 16:00；其他家熔 1 小时）
- Z.ai 1302（并发超限）→ 熔 60 秒；404/鉴权错 → 熔 24 小时；5xx/超时 → 熔 90 秒
- 全部熔断时不退出，睡到最早到期再试，直到 deadline（环境变量 DATANG_DEADLINE，epoch 秒）用完才抛 LLMUnavailable
返回 dict(text, model, finish)。finish="MAX_TOKENS" 表示被截断，调用方须当作不合格。日志写完整错误码。"""
import sys, os, re, json, time, datetime, urllib.request, urllib.error

G, Q, O, Z = (os.getenv(k) for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "ZAI_API_KEY"))
# 2026-12-08：第二个 Gemini key（GEMINI_API_KEY_2，可空）。两个 key 各自熔断（槽1 熔断名 "gemini/<模型>"，槽2 "gemini#2/<模型>"），
# 按 LLM_LANE 错开首选 key；一个 key 429/日额度熔断后同一模型自动换另一个 key。KEY_2 为空时与单 key 行为完全一致。
GSLOTS = [(i, k) for i, k in ((1, G), (2, os.getenv("GEMINI_API_KEY_2"))) if k]
G = G or (GSLOTS[0][1] if GSLOTS else None)   # 只配了 KEY_2 时也能列模型、进链
NV = os.getenv("NVIDIA_API_KEY")   # 2026-12-10 NVIDIA build.nvidia.com 免费 key（没配 secret 就不进链）；GitHub Models 已于 2026-07-30 退役，别再接
MS = os.getenv("MODELSCOPE_API_KEY")   # 魔搭 api-inference（Qwen 系每日免费额度）；没配 secret 就不进链
MSM = ("ZhipuAI/GLM-5.2", "deepseek-ai/DeepSeek-V4-Pro-0813", "Qwen/Qwen3.5-397B-A17B", "deepseek-ai/DeepSeek-V4.1-Flash-1017", "Qwen/Qwen3.5-122B-A10B", "Qwen/Qwen3.8-27B", "Qwen/Qwen3.8-Flash-Next", "Qwen/Qwen3.5-35B-A3B")   # 魔搭模型表（12-10 18:00 提出来，余额用完整家熔断用）
# 2026-12-08 体检：secret 里混了中文/空格（探针实测 OpenRouter 报 latin-1 编码错）就整家跳过，并显性报出来
def _ascii_key(name, v):
    if v and (not v.isascii() or any(c.isspace() for c in v.strip()) or v != v.strip()):
        v2 = v.strip()
        if v2.isascii() and not any(c.isspace() for c in v2): return v2
        sys.stderr.write(f"[llm] {name} 里有非 ASCII 字符或空格，secret 填错了，这家不用（请重新粘贴纯 key）\n"); return None
    return v
O = _ascii_key("OPENROUTER_API_KEY", O); MS = _ascii_key("MODELSCOPE_API_KEY", MS)
# 2026-12-10 23:55：魔搭账号被封“魔粒限制使用至 2026-12-17 18:04”（403），其余模型报 no provider。
# 封禁期内整家不进链，免得每次调用白撞、评委白等；过期自动恢复。
import time as _t
if MS and _t.time() < 1797501840: MS = None   # 2026-12-17 18:04 CST
# 2026-12-16：魔搭每日调用上限（12-10 封禁时承诺“解封后控量”）。GitHub 每个 job 的 /tmp 不互通，所以按“本 job 当天”计数：
# 同一 job 内多进程共享 /tmp/datang_ms_count.json；到上限后本 job 当天不再调魔搭（熔到北京时间次日 0 点），避免再把账号刷到封禁。
MS_CAP = int(os.getenv("MS_JOB_CAP", "15"))
MSCOUNT = "/tmp/datang_ms_count.json"
def _ms_take():
    day = (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).strftime("%Y-%m-%d")
    try: d = json.load(open(MSCOUNT))
    except Exception: d = {}
    if d.get("day") != day: d = {"day": day, "n": 0}
    if int(d.get("n", 0)) >= MS_CAP: return False
    d["n"] = int(d.get("n", 0)) + 1
    try: json.dump(d, open(MSCOUNT, "w"))
    except OSError: pass
    return True
def _ms_reset_secs():
    now = datetime.datetime.utcnow() + datetime.timedelta(hours=8)
    nxt = (now + datetime.timedelta(days=1)).replace(hour=0, minute=1, second=0, microsecond=0)
    return (nxt - now).total_seconds()
# 2026-12-08：Hugging Face Inference Providers 实测要预付费额度（账号 billingMode=prepaid），不接入。
# OpenRouter 只用 id 以 “:free” 结尾的模型，_call 里再硬校验一次，绝不走付费模型。
SUPQ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "supervisor", "quota.json")
BREAKER = "/tmp/datang_llm_breaker.json"; CACHE = "/tmp/datang_gemini_models.json"
UA = "Mozilla/5.0 (X11; Linux x86_64) hark-novel/1.0"

class LLMUnavailable(Exception):
    pass

def _err(msg):
    sys.stderr.write(msg.rstrip() + "\n"); sys.stderr.flush()

def _post(url, body, headers, timeout=None):
    timeout = timeout or int(os.getenv("LLM_TIMEOUT", "420"))
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "User-Agent": UA, **headers})
    return json.load(urllib.request.urlopen(req, timeout=timeout))

def _gmodels():
    if os.path.exists(CACHE):
        try: return json.load(open(CACHE))
        except Exception: pass
    names = []
    try:
        req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200", headers={"x-goog-api-key": G, "User-Agent": UA})
        d = json.load(urllib.request.urlopen(req, timeout=60))
        names = [m["name"].split("/", 1)[1] for m in d.get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
    except Exception as e:
        _err(f"[llm] list models fail {e}")
    if names: json.dump(names, open(CACHE, "w"))
    return names

def _pick(names, must, avoid=()):
    out = [n for n in names if all(k in n for k in must) and not any(a in n for a in avoid)]
    return sorted(out, key=lambda n: ("latest" in n, "preview" in n, "exp" in n, [-ord(c) for c in n]))

def _nvmodels():
    """NVIDIA 免费目录按名字挑中文强的大模型（目录常变，不写死）。"""
    try:
        req = urllib.request.Request("https://integrate.api.nvidia.com/v1/models", headers={"Authorization": f"Bearer {NV}", "User-Agent": UA})
        ids = [x["id"] for x in json.load(urllib.request.urlopen(req, timeout=20)).get("data", [])]
    except Exception as e:
        sys.stderr.write(f"[llm] NVIDIA 模型目录拉取失败：{e}\n"); return []
    want = ("kimi", "deepseek", "glm", "qwen3", "minimax", "nemotron-3-ultra")
    bad = ("embed", "rerank", "vl", "coder", "guard", "reward", "math", "distill")
    return [m for w in want for m in ids if w in m.lower() and not any(b in m.lower() for b in bad)][:8]

def chains():
    names = _gmodels() if G else []
    flash = _pick(names, ["flash"], ("lite", "image", "tts", "audio", "live", "thinking")) or ["gemini-3.6-flash", "gemini-3-flash-preview"]
    lite = _pick(names, ["flash-lite"], ("image", "tts", "audio", "live")) or ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
    gemma = _pick(names, ["gemma-4"], ("e2b", "e4b")) or ["gemma-4-31b-it", "gemma-4-26b-a4b-it"]
    GF = [("gemini", m) for m in flash] if G else []
    GL = [("gemini", m) for m in lite] if G else []
    GE = [("gemini", m) for m in gemma] if G else []
    ZA = [("zai", "glm-4.7-flash"), ("zai", "glm-4.5-flash")] if Z else []   # 12-10 20:50：4.7 常 1302/1305，评委只剩 zai 时整票作废；4.5-flash 同 key 可用，接在后面兜底
    GQ = [("groq", "openai/gpt-oss-120b"), ("groq", "qwen/qwen3.8-27b")] if Q else []
    OR = [("openrouter", m) for m in ("google/gemma-4-31b-it:free", "nvidia/nemotron-3-ultra-550b-a55b:free", "google/gemma-4-26b-a4b-it:free")] if O else []
    MSC = [("modelscope", m) for m in MSM] if MS else []
    GHM = [("nvidia", m) for m in _nvmodels()] if NV else []
    base = {"plan": GF + GL + GE + MSC + GHM + GQ + ZA + OR, "draft": GL + GE + MSC + GHM + GF + GQ + ZA + OR,
            "fix": GE + GL + MSC + GHM + GQ + ZA + OR, "track": GE + GL + GQ + MSC + GHM + ZA + OR}
    # 分路错峰（2026-12-08）：写作并行 6–7 路，每路按 LLM_LANE 把 draft/fix/track 链按“提供方”轮转起点，
    # 让各路首选不同的模型/密钥，避免同一分钟一起撞同一家的限流；熔断后照常顺链往下切。
    lane = int(os.getenv("LLM_LANE") or 0)
    if lane:
        for r in ("draft", "fix", "track"):
            c = base[r]; groups = []
            for x in c:
                if not groups or groups[-1][0][0] != x[0] or (x[0] == "gemini" and ("gemma" in x[1]) != ("gemma" in groups[-1][0][1])): groups.append([x])
                else: groups[-1].append(x)
            # 只在主力组（Gemini Flash-Lite/Flash、Gemma、魔搭、Groq）之间轮转首选；Z.ai（并发 1）和 OpenRouter 免费档（日额度小）始终垫底
            head = [g for g in groups if g[0][0] not in ("zai", "openrouter")]; tail = [g for g in groups if g[0][0] in ("zai", "openrouter")]
            if head:
                i = lane % len(head)
                base[r] = [y for g in head[i:] + head[:i] + tail for y in g]
    # 2026-12-09 自动监工：LLM_PREFER=groq,zai,modelscope 把这些提供方提到每条链最前（“换另一模型族重写1次”用），其余顺序不变、照常熔断切换
    pref = [x.strip() for x in os.getenv("LLM_PREFER", "").split(",") if x.strip()]
    if pref:
        for r in list(base):
            front = [x for p in pref for x in base[r] if x[0] == p]
            base[r] = front + [x for x in base[r] if x not in front]
    return base

def _load():
    try: d = json.load(open(BREAKER))
    except Exception: d = {}
    now = time.time()
    # 2026-12-09 自动监工：supervisor/quota.json 记着别的 run 撞到的“日额度用完”，新 run 一开始就跳过这些 key，不再每个 run 撞一遍 429
    try:
        for k, v in json.load(open(SUPQ, encoding="utf-8")).items():
            if k not in d and float(v.get("until", 0)) > now: d[k] = {"until": float(v["until"]), "why": "监工记录：" + str(v.get("why", ""))}
    except (OSError, ValueError, KeyError, TypeError, AttributeError): pass
    return {k: v for k, v in d.items() if v.get("until", 0) > now}

def _trip(key, secs, why):
    d = _load(); d[key] = {"until": time.time() + secs, "why": why}
    json.dump(d, open(BREAKER, "w"))
    _err(f"[llm] 熔断 {key} {int(secs)}秒：{why}")

def _gemini_reset_secs():
    now = datetime.datetime.utcnow()
    nxt = now.replace(hour=8, minute=5, second=0, microsecond=0)
    if nxt <= now: nxt += datetime.timedelta(days=1)
    return (nxt - now).total_seconds()

def _gemini(m, prompt, json_mode, gkey=None):
    gc = {"temperature": 1.0, "maxOutputTokens": 8192 if "gemma" in m else 32768}
    if json_mode and "gemma" not in m: gc["responseMimeType"] = "application/json"
    d = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
              {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gc}, {"x-goog-api-key": gkey or G})
    c = (d.get("candidates") or [{}])[0]
    parts = (c.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    return text, c.get("finishReason", "")

def _oai(base, key, m, prompt, json_mode, extra=None):
    body = {"model": m, "messages": [{"role": "user", "content": prompt}], "temperature": 0.9,
            "max_tokens": (16384 if "qwen" in m else 32768) if ("gpt-oss" in m or "glm" in m or "qwen" in m) else 8192}   # 2026-12-08 Groq qwen3.8-27b 上限 16384，32768 每次都 400
    if json_mode: body["response_format"] = {"type": "json_object"}
    d = _post(base + "/chat/completions", body, {"Authorization": f"Bearer {key}", **(extra or {})})
    ch = d["choices"][0]
    text = re.sub(r"<think>.*?</think>", "", ch["message"].get("content") or "", flags=re.S)
    fr = ch.get("finish_reason", "")
    return text, ("MAX_TOKENS" if fr == "length" else fr)

def _call(prov, m, prompt, json_mode, gkey=None):
    if prov == "gemini": return _gemini(m, prompt, json_mode, gkey)
    if prov == "nvidia": return _oai("https://integrate.api.nvidia.com/v1", NV, m, prompt, json_mode)
    if prov == "modelscope": return _oai("https://api-inference.modelscope.cn/v1", MS, m, prompt, json_mode)
    if prov == "openrouter" and not m.endswith(":free"): raise ValueError(f"拒绝非免费 OpenRouter 模型 {m}")
    if prov == "zai": return _oai("https://api.z.ai/api/paas/v4", Z, m, prompt, json_mode)
    if prov == "groq": return _oai("https://api.groq.com/openai/v1", Q, m, prompt, json_mode)
    return _oai("https://openrouter.ai/api/v1", O, m, prompt, json_mode, {"X-Title": "hark-novel"})

def _classify(prov, key, code, body):
    low = body.lower()
    if code == 429:
        if prov == "zai" and "1302" in body: return _trip(key, 60, "Z.ai 1302 并发超限")
        daily = "perday" in low.replace("_", "").replace(" ", "") or "per day" in low or "daily" in low or "tpd" in low or "rpd" in low
        if prov == "gemini" and daily: return _trip(key, _gemini_reset_secs(), "Gemini 日额度用完，熔到北京16:00重置")
        if daily or (prov == "zai" and ("1113" in body or "1308" in body or "1310" in body)): return _trip(key, 3600, f"{prov} 日额度/余额")
        # 12-10 18:00：魔搭 429 "insufficient balance" 是当天免费额度用完，不是每分钟限流；原来熔 60 秒，
        # 每次调用把 8 个魔搭模型挨个撞一遍（17:18、17:25 整条链白跑），改为魔搭整家熔 1 小时
        if prov == "modelscope" and ("insufficient balance" in low or "balance" in low):
            for mm in MSM: _trip(f"modelscope/{mm}", 3600, "魔搭余额/日额度用完，整家熔 1 小时")
            return
        return _trip(key, 60, "每分钟限额")
    if code in (401, 403):
        if prov == "groq" and "1010" in body: return _trip(key, 3600, "Groq 1010（UA 被拦）")
        return _trip(key, 86400, f"鉴权/禁止 {code}")
    if code == 402: return _trip(key, 86400, "要付费/额度用完（402），不用")
    if code == 404: return _trip(key, 86400, "模型不存在")
    if code == 413: return None      # 本次请求太大，换下一个模型，不熔
    if code == 400:
        if "api key" in low or "api_key" in low: return _trip(key, 86400, "API key 无效")
        return None
    if code >= 500: return _trip(key, 90, f"服务端 {code}")
    return None

def _gorder():
    """本路的 Gemini key 尝试顺序：[(熔断名前缀, key)]。按 LLM_LANE 轮转首选槽，让各路分摊到两个 key。"""
    if len(GSLOTS) < 2: return [("gemini", k) for _, k in GSLOTS[:1]]
    i = (int(os.getenv("LLM_GKEY_LANE") or os.getenv("LLM_LANE") or 0) + 0) % len(GSLOTS)   # 2026-12-10 LLM_GKEY_LANE 只错开 Gemini key，不轮转模型链
    return [("gemini" if n == 1 else f"gemini#{n}", k) for n, k in GSLOTS[i:] + GSLOTS[:i]]

def family(prov, m=""):
    """模型族（2026-12-10）：抽取与复核/裁决要用不同族。Gemini 与 Gemma 同属谷歌族。"""
    return "google" if prov == "gemini" else prov

def generate(prompt, role="draft", json_mode=False, deadline=None, tag="", keep=None, min_len=None):
    """min_len：2026-12-10 短答（投票只回一个字母）要传 1，否则正确答案被当空回复丢弃、整条链白烧。keep(prov, model) -> bool：2026-12-10 只在链里留下满足条件的模型（换模型族重问、给 3-flash 省额度用）。"""
    deadline = deadline or float(os.getenv("DATANG_DEADLINE") or (time.time() + 3600))
    if min_len is None: min_len = 2 if json_mode else 21   # {"issues":[]} 只有 13 字，是合法的“没问题”
    chain = chains().get(role) or chains()["draft"]
    if keep: chain = [(p, m) for p, m in chain if keep(p, m)]
    if not chain: raise LLMUnavailable("没有任何可用的 API key" + ("（按 keep 过滤后为空）" if keep else ""))
    while True:
        tried = 0
        for prov, m, gname, gkey in [(p, m, g, k) for p, m in chain for g, k in (_gorder() if p == "gemini" else [(p, None)])]:
            key = f"{gname}/{m}"
            if key in _load(): continue
            if prov == "modelscope" and not _ms_take():
                _trip(key, _ms_reset_secs(), f"魔搭本 job 调用上限 {MS_CAP} 次"); continue
            if time.time() > deadline: raise LLMUnavailable("到 deadline")
            tried += 1
            try:
                text, finish = _call(prov, m, prompt, json_mode, gkey)
                if text and len(text.strip()) >= min_len:
                    _err(f"[llm] ok model={key} role={role} finish={finish} tag={tag}")
                    return {"text": text, "model": key, "finish": finish}
                _err(f"[llm] empty {key} finish={finish} tag={tag}")
            except urllib.error.HTTPError as e:
                body = " ".join(e.read().decode("utf-8", "ignore").split())
                _err(f"[llm] fail {key} HTTP {e.code} tag={tag}: {body[:600]}")
                _classify(prov, key, e.code, body)
            except Exception as e:
                _err(f"[llm] fail {key} {type(e).__name__} tag={tag}: {str(e)[:300]}")
                if isinstance(e, UnicodeError): _trip(key, 86400, "请求头编码错（key 含非 ASCII）")
                if "timed out" in str(e).lower(): _trip(key, 90, "超时")
        b = _load()
        if b:
            wake = min(v["until"] for v in b.values())
            if tried and wake - time.time() > 30: wake = time.time() + 30   # 本轮有模型没熔，只是返回空/出错：短等再试
        else:
            wake = time.time() + 30
        if wake > deadline: raise LLMUnavailable("全部模型熔断，最早恢复时间晚于 deadline")
        _err(f"[llm] 全部不可用，等 {int(wake - time.time())} 秒")
        time.sleep(max(5, min(wake - time.time(), 900)))

if __name__ == "__main__":
    p = open(sys.argv[1], encoding="utf-8").read() if len(sys.argv) > 1 else sys.stdin.read()
    try:
        r = generate(p, os.getenv("LLM_ROLE", "draft"), os.getenv("LLM_JSON") == "1")
    except LLMUnavailable as e:
        _err(f"[llm] {e}"); sys.exit(3)
    sys.stdout.write(r["text"]); _err(f"[llm] model={r['model']} finish={r['finish']}")
