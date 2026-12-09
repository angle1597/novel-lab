#!/usr/bin/env python3
"""由 Actions secrets 生成 ~/.ainovel/config.json（2026-12-09 组装验证）。配置只落在 runner 家目录，绝不进仓库。
分工（第7轮起）：architect/writer/顶层 = 本地中转 gproxy.py（Gemini Flash-Lite，两个 key 轮换），editor = Groq（异族）。不用 Z.ai。模型名先查 Gemini 列表，查不到用仓库现用名。
只打印“哪个角色用哪个 provider/模型”，不打印任何密钥。"""
import json, os, sys, urllib.request

G1, G2, Q = (os.getenv(k, "").strip() for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GROQ_API_KEY"))
if not (G1 or G2): sys.exit("::error::GEMINI_API_KEY / GEMINI_API_KEY_2 都没配，写手没模型可用")

def gmodels(key):
    try:
        req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                                     headers={"x-goog-api-key": key, "User-Agent": "novel-lab/1.0"})
        d = json.load(urllib.request.urlopen(req, timeout=60))
        return [m["name"].split("/", 1)[1] for m in d.get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
    except Exception as e:
        print(f"[config] Gemini 模型列表查询失败：{type(e).__name__}，用默认名", file=sys.stderr); return []

names = gmodels(G1 or G2)
# 只用仓库验证过有免费档的名字（12-09 实测 gemini-omni-1.2-flash 免费档 limit: 0，按“最新”自动挑会挑到它）
CTX = 1000000
# 12-09 首轮：内置 gemini 原生适配器工具 schema 400（"type": [..] Proto field is not repeating）→ 只走 OpenAI 兼容端点。
def r(p, m): return {"provider": p, "model": m}
# 12-09 第3轮：gemini-3-flash 免费档每天只有 20 次，Arbiter 对 429 原地重试不切后备 → 卡死，全程不用 Flash。
# 12-09 第4轮：Gemini 3 走 OpenAI 兼容端点时，多轮工具调用要回传 thought_signature，ainovel-cli v0.7.10 不回传 → HTTP 400；
#   走原生适配器则工具 schema 400（第1轮）。所以 Gemini 3 不能当带工具的角色，只给 Arbiter/规则归一化（无工具、已验证可用）。
#   带工具的角色改用 Z.ai glm-4.7-flash（免费）为主、Groq gpt-oss-120b 为后备；editor 反过来，写评异族。
# 12-09 第5轮：GLM 429 后切到 Groq，Groq 拒收会话里 GLM 留下的 reasoning_content（HTTP 400）→ 僵局。同一会话里不能跨厂商切换，
#   所以带工具的角色后备只用同厂商同格式：glm-4.7-flash → glm-4.5-flash（同 key、不同模型限流）；editor 独立会话用 Groq → glm-4.5-flash。
# 12-09 第7轮（用户：测试就用配额多的模型）：Z.ai 留给游乐园，新底座全走 Gemini Flash-Lite 档，经本地中转 gproxy.py：
#   中转补 thought_signature（真签名按 tool_call id 缓存回补，缺了补官方跳过值）、删跨厂商 reasoning 字段、
#   429 时在 (两个 key × Flash-Lite 候选模型) 之间同格式轮换——引擎只看见一个模型 auto-lite，会话不会因换厂商坏掉。
#   editor 用 Groq gpt-oss-120b（写评异族），后备回中转。
#   第7轮实测：gemini-2.5 系对新用户 404（no longer available），候选只留 3 系；Flash（每天20次）只垫底。
LITES = [m for m in ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-3.6-flash"] if not names or m in names]
if not LITES: sys.exit("::error::Gemini 列表里没有任何 Flash-Lite 候选，模型名要更新")
providers = {"gproxy": {"type": "openai", "base_url": "http://127.0.0.1:8787/v1", "api_key": "local-proxy",
                        "models": [{"name": "auto-lite", "context_window": CTX}]}}
if Q: providers["groq"] = {"type": "openai", "api_key": Q, "base_url": "https://api.groq.com/openai/v1",
                           "models": [{"name": "openai/gpt-oss-120b", "context_window": 128000}],
                           "extra": {"user_agent": "novel-lab-ainovel/1.0"}}
P = r("gproxy", "auto-lite")
roles = {
    "architect": {**P, "fallbacks": []},
    "writer": {**P, "fallbacks": []},
    "editor": ({**r("groq", "openai/gpt-oss-120b"), "fallbacks": [P]} if Q else {**P, "fallbacks": []}),
}
gb, LITE = "gproxy", "auto-lite"
for v in roles.values():   # 单 key 时去掉和主模型重复的后备
    seen = {(v["provider"], v["model"])}; fb = []
    for x in v["fallbacks"]:
        if (x["provider"], x["model"]) not in seen: seen.add((x["provider"], x["model"])); fb.append(x)
    v["fallbacks"] = fb
cfg = {"provider": gb, "model": LITE, "providers": providers, "roles": roles,
       "style": "default", "disable_update_check": True, "notify": {"enabled": False}}
home = os.path.expanduser("~/.ainovel"); os.makedirs(home, exist_ok=True)
p = os.path.join(home, "config.json")
with open(p, "w", encoding="utf-8") as f: json.dump(cfg, f, ensure_ascii=False, indent=2)
os.chmod(p, 0o600)
with open(os.path.join(home, "gproxy_models"), "w") as f: f.write(",".join(LITES))
print(f"- 中转候选模型（按顺序，每个先 key1 后 key2）：{'、'.join(LITES)}")
for k, v in roles.items():
    print(f"- {k}：{v['provider']}/{v['model']}，后备 " + "、".join(f"{x['provider']}/{x['model']}" for x in v["fallbacks"]))
