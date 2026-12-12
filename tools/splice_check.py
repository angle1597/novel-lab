#!/usr/bin/env python3
"""拼接章筛查（2026-12-13 总编加）：找“同一场戏写了两遍、措辞不同”的章。
机器走查和逐字查重都抓不到这种意思重写的两版拼接（第14/15/25/28章就是这样漏过去的），只能让模型读。
每章一问，只报：第二遍从哪句开始、到哪句结束；引文必须能在原文找到才算。结果只出报告，不自动删——由总编核对后手改。
输出：datang/work/final/splice/state.json、datang/work/final/splice_report.md
"""
import argparse, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import full_reader as FR
import re
def parse(s):
    s = re.sub(r"```(?:json)?", "", s or ""); dec = json.JSONDecoder()
    for m in re.finditer(r"\{", s):
        for f in (s[m.start():], re.sub(r",\s*([}\]])", r"\1", s[m.start():])):
            try:
                o, _ = dec.raw_decode(f)
                if isinstance(o, dict) and "dup" in o: return o
            except Exception: continue
    return None
OUT = os.path.join(FR.DT, "work", "final", "splice"); STATE = os.path.join(OUT, "state.json")
REPORT = os.path.join(FR.DT, "work", "final", "splice_report.md")
P = """你是网文总编，专查一种错误：同一章里，同一场戏或同一段情节被写了两遍（第二遍措辞不同，但人物、事件、对话意思基本一样，像两个草稿拼在了一起）。
正常的呼应、回忆一句带过、同一动作重复一两次，都不算。只有“一整段情节（至少五六段）重演”才算。
读下面第{n}章，只输出一个 JSON：
{{"dup": true或false, "first_start": "第一遍开头的原句（逐字照抄）", "second_start": "第二遍开头的原句（逐字照抄）", "second_end": "第二遍最后一句原句（逐字照抄）", "why": "一句话说两遍重的是什么"}}
没有就输出 {{"dup": false}}。

{text}"""
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--frm", type=int, default=31); ap.add_argument("--to", type=int, default=320)
    ap.add_argument("--minutes", type=int, default=300); a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True); deadline = time.time() + a.minutes * 60
    os.environ.setdefault("DATANG_DEADLINE", str(int(deadline)))
    import llm as L
    st = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {"done": {}}
    fails = 0
    for n in range(a.frm, a.to + 1):
        if time.time() > deadline - 90: FR.log("到时间，下轮接着查"); break
        text = FR.read(n)
        if text is None: continue
        if st["done"].get(str(n), {}).get("fp") == FR.fp(text): continue
        o = None
        for i in range(2):
            try:
                r = L.generate(P.format(n=n, text=text), role="track", json_mode=True, deadline=deadline, tag=f"splice_{n}")
            except Exception as e:
                if type(e).__name__ != "LLMUnavailable": raise
                FR.log(f"免费模型不可用：{e}"); o = "STOP"; break
            o = parse(r["text"])
            if o: o["_model"] = r.get("model"); break
            FR.log(f"第{n}章 JSON 解析失败：{r['text'][:120]!r}")
        if o == "STOP": break
        if not o:
            fails += 1
            if fails >= 3: FR.log("连续 3 章 JSON 失败，停"); break
            continue
        fails = 0
        rec = {"fp": FR.fp(text), "dup": bool(o.get("dup")), "model": o.get("_model")}
        if rec["dup"]:
            s2 = FR.fuzzy_find(str(o.get("second_start", "")), text); s1 = FR.fuzzy_find(str(o.get("first_start", "")), text)
            rec.update(verified=bool(s2 and s1), first=(s1 or (0, ""))[1][:60], second=(s2 or (0, ""))[1][:60],
                       end=str(o.get("second_end", ""))[:60], why=str(o.get("why", ""))[:80])
        st["done"][str(n)] = rec
        FR.log(f"第{n}章 拼接={rec['dup']}{'（已核实）' if rec.get('verified') else ''}｜{rec['model']}")
        json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    hits = sorted((int(k), v) for k, v in st["done"].items() if v.get("dup") and v.get("verified"))
    lines = [f"# 拼接章筛查（{FR.now()}）", f"已查 {len(st['done'])} 章，疑似拼接且引文核实 {len(hits)} 章。", ""]
    for n, v in hits:
        lines.append(f"- 第{n}章：{v['why']}｜第一遍起「{v['first']}」｜第二遍起「{v['second']}」｜止「{v['end']}」")
    open(REPORT, "w", encoding="utf-8").write("\n".join(lines) + "\n")
if __name__ == "__main__": main()
