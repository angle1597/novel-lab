#!/usr/bin/env python3
"""章缝检查（2026-12-13 总编加）：只看相邻两章的接缝——第n章最后一段 + 第n+1章开头一段，
查时间/地点/在场人物/伤情物件/刚发生的事 是否接得上，以及下一章开头是否把上一章结尾重演一遍（如164/165）。
走查管官职兵力生死、通读管章内，这道补“章与章之间”的断裂。只出报告不改稿。
输出：datang/work/final/seam/state.json、datang/work/final/seam_report.md
"""
import argparse, json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import full_reader as FR
OUT = os.path.join(FR.DT, "work", "final", "seam"); STATE = os.path.join(OUT, "state.json")
REPORT = os.path.join(FR.DT, "work", "final", "seam_report.md")
P = """你是网文总编，只查两章之间的接缝。下面是第{a}章的结尾和第{b}章的开头（中间没有省略其他章）。
判断它们接不接得上，只报读者会觉得“不对劲”的硬伤：
1 时间：季节、天色、日期倒退或无交代地跳了很远；
2 地点：上一章人在甲地，下一章无交代就在乙地；
3 人物：上一章已离开、受重伤、被关押的人，下一章无交代地照常出现；或称谓/官职突变；
4 状态：刚发生的事（谁死了、东西丢了、命令已下）下一章当没发生；
5 重演：下一章开头把上一章结尾的场面、对话重新写一遍。
自然的场景切换、章首换视角不算。没有硬伤就输出 {{"ok": true}}。
有就只输出一个 JSON：{{"ok": false, "kind": "时间/地点/人物/状态/重演", "quote_a": "第{a}章里的原句（逐字照抄）", "quote_b": "第{b}章里的原句（逐字照抄）", "why": "一句话"}}

【第{a}章结尾】
{ta}

【第{b}章开头】
{tb}"""
def body(t): return t.split("\n", 1)[1] if t.startswith("#") else t
def parse(s):
    s = re.sub(r"```(?:json)?", "", s or ""); dec = json.JSONDecoder()
    for m in re.finditer(r"\{", s):
        try:
            o, _ = dec.raw_decode(s[m.start():])
            if isinstance(o, dict) and "ok" in o: return o
        except Exception: continue
    return None
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--frm", type=int, default=1); ap.add_argument("--to", type=int, default=319)
    ap.add_argument("--minutes", type=int, default=300); ap.add_argument("--span", type=int, default=1300); a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True); deadline = time.time() + a.minutes * 60
    os.environ.setdefault("DATANG_DEADLINE", str(int(deadline)))
    import llm as L
    st = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {"done": {}}
    fails = 0
    for n in range(a.frm, a.to + 1):
        if time.time() > deadline - 90: FR.log("到时间，下轮接着查"); break
        A, B = FR.read(n), FR.read(n + 1)
        if A is None or B is None: continue
        ta, tb = body(A).strip()[-a.span:], body(B).strip()[:a.span]
        key = FR.fp(ta + "|" + tb)
        if st["done"].get(str(n), {}).get("fp") == key: continue
        o = None
        for i in range(2):
            try:
                r = L.generate(P.format(a=n, b=n + 1, ta=ta, tb=tb), role="track", json_mode=True, deadline=deadline, tag=f"seam_{n}")
            except Exception as e:
                if type(e).__name__ != "LLMUnavailable": raise
                FR.log(f"免费模型不可用：{e}"); o = "STOP"; break
            o = parse(r["text"])
            if o: o["_model"] = r.get("model"); break
            FR.log(f"第{n}/{n+1}章 JSON 解析失败：{r['text'][:120]!r}")
        if o == "STOP": break
        if not o:
            fails += 1
            if fails >= 3: FR.log("连续 3 次 JSON 失败，停"); break
            continue
        fails = 0
        rec = {"fp": key, "ok": bool(o.get("ok")), "model": o.get("_model")}
        if not rec["ok"]:
            qa = FR.fuzzy_find(str(o.get("quote_a", "")), A); qb = FR.fuzzy_find(str(o.get("quote_b", "")), B)
            rec.update(verified=bool(qa and qb), kind=str(o.get("kind", ""))[:6], qa=(qa or (0, ""))[1][:60], qb=(qb or (0, ""))[1][:60], why=str(o.get("why", ""))[:80])
        st["done"][str(n)] = rec
        FR.log(f"第{n}/{n+1}章 接缝={'通' if rec['ok'] else rec.get('kind')}{'（已核实）' if rec.get('verified') else ''}｜{rec['model']}")
        json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    hits = sorted((int(k), v) for k, v in st["done"].items() if not v.get("ok") and v.get("verified"))
    lines = [f"# 章缝检查（{FR.now()}）", f"已查 {len(st['done'])} 处接缝，疑似断裂且引文核实 {len(hits)} 处。", ""]
    for n, v in hits: lines.append(f"- 第{n}→{n+1}章【{v['kind']}】{v['why']}｜前「{v['qa']}」｜后「{v['qb']}」")
    open(REPORT, "w", encoding="utf-8").write("\n".join(lines) + "\n")
if __name__ == "__main__": main()
