#!/usr/bin/env python3
"""探测免费端点 → 生成 LiteLLM 配置（两个模型组：writer / judge）。不打印密钥。
SHARE=并行 job 数（同一把 Gemini key 的 RPM 平分）。输出 lab/litellm.yaml、$OUT/probe.json"""
import os, json, re, time, urllib.request, urllib.error
G, Z, Q = os.getenv("GEMINI_API_KEY"), os.getenv("ZAI_API_KEY"), os.getenv("GROQ_API_KEY")
SHARE = max(1, int(os.getenv("SHARE", "2"))); OUT = os.getenv("OUT", "out"); os.makedirs(OUT, exist_ok=True)
UA = "Mozilla/5.0 (X11; Linux x86_64) novel-lab/1.0"
rep = {"share": SHARE}

def call(url, headers=None, data=None, timeout=180):
    h = {"User-Agent": UA, "Content-Type": "application/json", **(headers or {})}
    t = time.time()
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=h, data=data), timeout=timeout)
        return r.status, dict(r.headers), r.read().decode(), round(time.time() - t, 1)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()[:300], round(time.time() - t, 1)
    except Exception as e:
        return 0, {}, str(e)[:200], round(time.time() - t, 1)

def chat(base, key, model, text, max_tokens=16):
    s, h, b, dt = call(base + "/chat/completions", {"Authorization": f"Bearer {key}"},
                       json.dumps({"model": model, "messages": [{"role": "user", "content": text}], "max_tokens": max_tokens}).encode())
    return {"status": s, "secs": dt, "err": None if s == 200 else b[:200]}

# --- Gemini：列模型
ids = []
if G:
    s, h, b, _ = call("https://generativelanguage.googleapis.com/v1beta/models?pageSize=300", {"x-goog-api-key": G})
    rep["gemini_list_status"] = s
    if s == 200:
        ids = [m["name"].split("/")[-1] for m in json.loads(b).get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
rep["gemini_ids"] = ids
gemma = [i for i in ids if i.startswith("gemma-4") and "31b" in i] + [i for i in ids if i.startswith("gemma-4") and "26b" in i]
ver = lambda i: [int(x) for x in re.findall(r"\d+", i)[:2]]
flash = sorted([i for i in ids if re.fullmatch(r"gemini-3\.\d+-flash", i)], key=ver, reverse=True)
lite = sorted([i for i in ids if re.fullmatch(r"gemini-3\.\d+-flash-lite", i)], key=ver, reverse=True)
GB = "https://generativelanguage.googleapis.com/v1beta/openai"
probe = {}
big = "下面是一段测试文本，请只回复“收到”。\n" + ("规则怪谈副本里，第七条规则写着：午夜之后不要回应任何敲门声。" * 600)  # ≈ 2 万 token
for m in gemma[:1] + flash[:1] + lite[:1]:
    probe[m] = {"small": chat(GB, G, m, "只回复：好")}
    if m in gemma[:1]:
        probe[m]["big_20k"] = chat(GB, G, m, big)
rep["gemini_probe"] = probe
gemma_ok = bool(gemma) and probe[gemma[0]]["small"]["status"] == 200
gemma_big_ok = gemma_ok and probe[gemma[0]].get("big_20k", {}).get("status") == 200
rep["gemma_picked"] = gemma[0] if gemma else None
rep["gemma_small_ok"], rep["gemma_big_ok"] = gemma_ok, gemma_big_ok

# --- Z.ai glm-4.7-flash
ZB = "https://api.z.ai/api/paas/v4"
rep["zai_probe"] = chat(ZB, Z, "glm-4.7-flash", "只回复：好", 64) if Z else "no key"
zai_ok = Z and rep["zai_probe"]["status"] == 200
# --- Groq（Cloudflare 拦默认 UA，已带浏览器 UA）
QB = "https://api.groq.com/openai/v1"
rep["groq_probe"] = chat(QB, Q, "openai/gpt-oss-120b", "只回复：好", 64) if Q else "no key"
groq_ok = Q and rep["groq_probe"]["status"] == 200

dep = []
def add(group, model, key_env, rpm, extra=None):
    p = {"model": model, "api_key": f"os.environ/{key_env}", "rpm": max(1, rpm)}
    p.update(extra or {})
    dep.append({"model_name": group, "litellm_params": p})
d = lambda x: int(x * 0.8 / SHARE)
# 写手：Gemma 4 31B（30 RPM/14400 RPD）；它扛不住长上下文时由 Flash-Lite（15 RPM/500 RPD）、Flash（5 RPM/20 RPD）兜底
if gemma_ok:
    add("writer", f"gemini/{gemma[0]}", "GEMINI_API_KEY", d(30))
for m in lite[:2]: add("writer-b", f"gemini/{m}", "GEMINI_API_KEY", d(15))
for m in flash[:2]: add("writer-b", f"gemini/{m}", "GEMINI_API_KEY", d(5))
if not gemma_ok:
    for x in [x for x in dep if x["model_name"] == "writer-b"]: x["model_name"] = "writer"
# 评审：glm-4.7-flash（Z.ai 国际站，免费，约 1 并发）；Groq gpt-oss-120b 备
if zai_ok:
    add("judge", "openai/glm-4.7-flash", "ZAI_API_KEY", d(20), {"api_base": ZB, "max_parallel_requests": 1})
if groq_ok:
    add("judge-b", "groq/openai/gpt-oss-120b", "GROQ_API_KEY", d(30), {"tpm": int(8000 * 0.8 / SHARE), "extra_headers": {"User-Agent": UA}})
groups = {x["model_name"] for x in dep}
if "writer" not in groups: raise SystemExit("没有可用写手模型")
if "judge" not in groups:
    for x in [x for x in dep if x["model_name"] == "judge-b"]: x["model_name"] = "judge"
    groups = {x["model_name"] for x in dep}
if "judge" not in groups:
    rep["judge_note"] = "glm 与 groq 都不可用，评审退回写手模型"
fall = []
wf = [g for g in ["writer-b", "judge"] if g in groups]
if wf: fall.append({"writer": wf})
jf = [g for g in ["judge-b", "writer", "writer-b"] if g in groups and g != "judge"]
if "judge" in groups and jf: fall.append({"judge": jf})
if "writer-b" in groups: fall.append({"writer-b": [g for g in ["judge"] if g in groups]})
L = ["model_list:"]
for x in dep:
    L += [f"  - model_name: {x['model_name']}", "    litellm_params:"] + [f"      {k}: {json.dumps(v)}" for k, v in x["litellm_params"].items()]
if "judge" not in groups:  # 别名
    L += ["  - model_name: judge", "    litellm_params:"] + [f"      {k}: {json.dumps(v)}" for k, v in dep[0]["litellm_params"].items()]
L += ["router_settings:", "  routing_strategy: usage-based-routing-v2", "  num_retries: 5", "  retry_after: 20",
      "  allowed_fails: 3", "  cooldown_time: 60", "  enable_pre_call_checks: true",
      f"  fallbacks: {json.dumps(fall)}", f"  context_window_fallbacks: {json.dumps(fall)}",
      "litellm_settings:", "  drop_params: true", "  request_timeout: 900", "  num_retries: 5", "  callbacks: lab_ledger.ledger",
      "general_settings:", "  master_key: sk-local-only"]
open("lab/litellm.yaml", "w").write("\n".join(L) + "\n")
open("lab/litellm-nocb.yaml", "w").write("\n".join(l for l in L if "lab_ledger" not in l) + "\n")
rep["deployments"] = [(x["model_name"], x["litellm_params"]["model"], x["litellm_params"]["rpm"]) for x in dep]
rep["fallbacks"] = fall
json.dump(rep, open(f"{OUT}/probe.json", "w"), ensure_ascii=False, indent=1)
print(json.dumps({k: rep[k] for k in ["gemma_picked", "gemma_small_ok", "gemma_big_ok", "deployments", "fallbacks"]}, ensure_ascii=False))
