#!/usr/bin/env python3
"""由 Actions secrets 生成 ~/.ainovel/config.json（2026-12-09 组装验证）。配置只落在 runner 家目录，绝不进仓库。
分工（写评异族）：architect=Gemini Flash（key1），writer=Gemini Flash-Lite（key2），editor=Z.ai glm-4.7-flash；
每个角色带 fallbacks，Gemini 两个 key 互备，最后垫 Groq / Z.ai。模型名先查 Gemini 列表，查不到用仓库现用名。
只打印“哪个角色用哪个 provider/模型”，不打印任何密钥。"""
import json, os, sys, urllib.request

G1, G2, Z, Q = (os.getenv(k, "").strip() for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "ZAI_API_KEY", "GROQ_API_KEY"))
if not (G1 or G2): sys.exit("::error::GEMINI_API_KEY / GEMINI_API_KEY_2 都没配，写手没模型可用")
if not (Z or Q): sys.exit("::error::ZAI_API_KEY / GROQ_API_KEY 都没配，评审没有异族模型")

def gmodels(key):
    try:
        req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                                     headers={"x-goog-api-key": key, "User-Agent": "novel-lab/1.0"})
        d = json.load(urllib.request.urlopen(req, timeout=60))
        return [m["name"].split("/", 1)[1] for m in d.get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
    except Exception as e:
        print(f"[config] Gemini 模型列表查询失败：{type(e).__name__}，用默认名", file=sys.stderr); return []

def pick(names, must, avoid, default):
    out = [n for n in names if all(k in n for k in must) and not any(a in n for a in avoid)]
    out.sort(key=lambda n: ("latest" in n, "preview" in n, "exp" in n, [-ord(c) for c in n]))
    return out[0] if out else default

names = gmodels(G1 or G2)
FLASH = pick(names, ["gemini", "flash"], ("lite", "image", "tts", "audio", "live", "thinking"), "gemini-3-flash-preview")
LITE = pick(names, ["gemini", "flash-lite"], ("image", "tts", "audio", "live"), "gemini-3.5-flash-lite")
CTX = 1000000
providers = {}
if G1: providers["gemini"] = {"api_key": G1, "models": [{"name": FLASH, "context_window": CTX}, {"name": LITE, "context_window": CTX}]}
if G2: providers["gemini2"] = {"type": "gemini", "api_key": G2, "models": [{"name": FLASH, "context_window": CTX}, {"name": LITE, "context_window": CTX}]}
if Z: providers["glm"] = {"api_key": Z, "base_url": "https://api.z.ai/api/paas/v4", "models": [{"name": "glm-4.7-flash", "context_window": 128000}]}
if Q: providers["groq"] = {"type": "openai", "api_key": Q, "base_url": "https://api.groq.com/openai/v1",
                           "models": [{"name": "openai/gpt-oss-120b", "context_window": 128000}],
                           "extra": {"user_agent": "novel-lab-ainovel/1.0"}}
ga, gb = ("gemini" if G1 else "gemini2"), ("gemini2" if G2 else "gemini")
def r(p, m): return {"provider": p, "model": m}
alt_judge = [r("glm", "glm-4.7-flash")] if Z else []
alt_judge += [r("groq", "openai/gpt-oss-120b")] if Q else []
roles = {
    "architect": {**r(ga, FLASH), "fallbacks": [r(gb, FLASH), r(ga, LITE), r(gb, LITE)] + alt_judge},
    "writer": {**r(gb, LITE), "fallbacks": [r(ga, LITE), r(gb, FLASH), r(ga, FLASH)] + alt_judge},
    "editor": {**(alt_judge[0]), "fallbacks": alt_judge[1:] + [r(ga, LITE), r(gb, LITE)]},
}
cfg = {"provider": ga, "model": FLASH, "reasoning_effort": "low", "providers": providers, "roles": roles,
       "style": "default", "disable_update_check": True, "notify": {"enabled": False}}
home = os.path.expanduser("~/.ainovel"); os.makedirs(home, exist_ok=True)
p = os.path.join(home, "config.json")
with open(p, "w", encoding="utf-8") as f: json.dump(cfg, f, ensure_ascii=False, indent=2)
os.chmod(p, 0o600)
for k, v in roles.items():
    print(f"- {k}：{v['provider']}/{v['model']}，后备 " + "、".join(f"{x['provider']}/{x['model']}" for x in v["fallbacks"]))
