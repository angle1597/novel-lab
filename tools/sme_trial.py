#!/usr/bin/env python3
"""SME（jack66g/spatial-memory-engine，Apache-2.0）小试（2026-12-09）。只读正文，结果写 results/sme_trial.md。
用大唐前30章分块建库（每块≈300字，metadata 带章号），检索两个用户实际碰到的问题，看前5条命中里有没有正确证据：
  Q1 第17章陆兴汉走出御帐后在哪、和谁说话（正确：先和裴蘅说话，往土山工棚走，半路牛黑子跟上；原文误写“刚走出地道”）
  Q2 李世民何时首次见陆兴汉（正确：第10章帅帐前远望并问名，第11章召见对话；第17章“草民…叩见陛下”像初见，是错）
两种向量：hashing（离线零配置，SME 默认）和 Gemini 嵌入（OpenAI 兼容接口，有 GEMINI_API_KEY 时）。
再用 LLM 只看命中块回答，人工比对。对照组：continuity/cards.py 台账卡（不调模型）。"""
import json, os, re, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from sme.config import SMEConfig
from sme.engine import SpatialMemoryEngine

QS = [("Q1", "第17章 陆兴汉走出御帐以后在哪里，和谁说话", lambda h: h["ch"] == 17 and re.search(r"牛黑子|工棚|裴大夫", h["text"])),
      ("Q2", "李世民第一次见到陆兴汉是哪一章", lambda h: h["ch"] in (10, 11) and re.search(r"李世民|朕", h["text"]))]

def chunks(n_max=30, size=300):
    out = []
    for n in range(1, n_max + 1):
        p = os.path.join(ROOT, "datang", "novel", "chapters", f"第{n:03d}章.md")
        if not os.path.exists(p): continue
        paras = [x.strip() for x in open(p, encoding="utf-8").read().split("\n") if x.strip() and not x.startswith("#")]
        buf = ""
        for x in paras:
            buf += x + "\n"
            if len(buf) >= size: out.append((n, f"第{n}章：" + buf.strip())); buf = ""
        if buf: out.append((n, f"第{n}章：" + buf.strip()))
    return out

def build(mode):
    c = SMEConfig()
    if mode == "gemini":
        c.embedding.provider = "openai"; c.embedding.base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
        c.embedding.api_key = os.environ["GEMINI_API_KEY"]; c.embedding.model = os.getenv("SME_EMB_MODEL", "gemini-embedding-001")
        c.embedding.dim = int(os.getenv("SME_EMB_DIM", "3072")); c.embedding.batch_size = 8
    return SpatialMemoryEngine(c)

def run(mode, data):
    t0 = time.time(); eng = build(mode); print(f"[{mode}] 建库开始 {len(data)} 块", flush=True)
    step = 32 if mode == "hashing" else 8   # Gemini 免费嵌入有每分钟 token 限额：每 8 块歇 8 秒，429 等 40 秒重试
    for i in range(0, len(data), step):
        part = data[i:i + step]
        for tr in range(4):
            try: eng.add_many([t for _, t in part], metadata={"book": "datang"}); break
            except Exception as e:
                if "429" not in str(e) or tr == 3: raise
                print(f"[{mode}] 429，等40秒", flush=True); time.sleep(40)
        print(f"[{mode}] 已入库 {i + len(part)}", flush=True)
        if mode != "hashing": time.sleep(8)
    tb = time.time() - t0; res = {}
    for q, text, ok in QS:
        hits = eng.search(text, top_k=5)
        L = []
        for h in hits:
            m = getattr(h, "memory", h); t = getattr(m, "text", str(m))
            ch = int(re.match(r"第(\d+)章", t).group(1)) if re.match(r"第(\d+)章", t) else 0
            L.append({"ch": ch, "text": t[:160].replace("\n", " "), "score": round(float(getattr(h, "score", 0) or 0), 3)})
        res[q] = {"hits": L, "correct_in_top5": any(ok(x) for x in L)}
    return {"mode": mode, "build_s": round(tb, 1), "chunks": len(data), "res": res}

def answer(q, hits):
    try:
        sys.path.insert(0, os.path.join(ROOT, "datang", "work")); import llm
        ctx = "\n".join(f"[{i+1}] {h['text']}" for i, h in enumerate(hits))
        os.environ["DATANG_DEADLINE"] = str(time.time() + 150)
        r = llm.generate(f"只根据下面检索到的小说片段回答问题，答不了就说“片段不足”。一句话。\n问题：{q}\n片段：\n{ctx}", role="track", tag="sme_ans")
        return r["text"].strip()[:200]
    except Exception as e:
        return f"（未调用模型：{type(e).__name__}）"

def main():
    data = chunks(); out = []
    modes = ["hashing"] + (["gemini"] if os.getenv("GEMINI_API_KEY") else [])
    for m in modes:
        try: r = run(m, data)
        except Exception as e: r = {"mode": m, "error": f"{type(e).__name__}: {str(e)[:300]}"}
        if "res" in r and os.getenv("SME_ANSWER", "1") == "1":
            for q, text, _ in QS: r["res"][q]["llm_answer"] = answer(text, r["res"][q]["hits"])
        out.append(r); print(json.dumps(r, ensure_ascii=False, indent=1))
    sys.path.insert(0, os.path.join(ROOT, "continuity")); import cards
    cardtxt = cards.block("datang", 18, "李世民") + "\n" + cards.people("datang", 31, ["李世民"])
    md = ["# SME 小试结果（大唐前30章）", f"生成：{time.strftime('%Y-%m-%d %H:%M')} UTC", ""]
    for r in out:
        md.append(f"## 向量：{r['mode']}")
        if "error" in r: md.append(f"- 失败：{r['error']}"); continue
        md.append(f"- 建库 {r['chunks']} 块，用时 {r['build_s']} 秒")
        for q, text, _ in QS:
            x = r["res"][q]; md.append(f"- {q} {text}：前5命中含正确证据 = {x['correct_in_top5']}；模型据命中回答：{x.get('llm_answer','')}")
            md += [f"  - 第{h['ch']}章 {h['score']} {h['text'][:80]}" for h in x["hits"]]
    md += ["", "## 对照：台账卡（continuity/cards.py，不调模型）", "```", cardtxt[:2500], "```"]
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    open(os.path.join(ROOT, "results", "sme_trial.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")

if __name__ == "__main__":
    main()
