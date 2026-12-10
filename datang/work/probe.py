#!/usr/bin/env python3
"""免费源连通性探针（2026-12-08 体检加）：每轮 prep 用一句话各打一次魔搭、OpenRouter(:free)、Gemini 第二个 key，
结果写进 Step Summary（只写 提供方/模型/成功或 HTTP 码，不写任何密钥）。探针失败不影响写作（只报告）。"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import llm
P = "用一句中文回答：长安在今天的哪个城市？"
tests = []
if llm.MS: tests.append(("modelscope", "ZhipuAI/GLM-5.2", None))
if llm.GH: tests.append(("ghmodels", "openai/gpt-4.1", None)); tests.append(("ghmodels", "deepseek/DeepSeek-V3-0324", None))
if llm.O: tests.append(("openrouter", "google/gemma-4-31b-it:free", None))
k2 = os.getenv("GEMINI_API_KEY_2")
if k2: tests.append(("gemini#2", "gemma-4-31b-it", k2))
out = []
for prov, m, gk in tests:
    t0 = time.time()
    try:
        text, fin = llm._call("gemini" if prov.startswith("gemini") else prov, m, P, False, gk)
        out.append(f"- 探针 {prov}/{m}：成功 {time.time()-t0:.0f}秒「{text.strip()[:30]}」")
    except Exception as e:
        code = getattr(e, "code", "") or type(e).__name__
        out.append(f"- 探针 {prov}/{m}：失败 {code} {str(e)[:120].replace(chr(10),' ')}")
print("\n".join(out) or "- 探针：魔搭/OpenRouter/Gemini#2 都没配")
