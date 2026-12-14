#!/usr/bin/env python3
"""把外部全书核查（datang/eval/2026-12-14-prepublish-audit.md）拆成逐章工单（2026-12-14）。
按条目块切分（编号条/### H 块/[章|类|级] 条），取严重度与所涉章号，按首个章号归档；跨章条目同时抄到所涉各章。
输出 datang/work/review/audit_orders/NNN.json（{n, items:[{sev, primary, chapters, text}]}）与 summary.json。只读核查文档，不改正文。"""
import json, os, re, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "datang/eval/2026-12-14-prepublish-audit.md")
OUT = os.path.join(ROOT, "datang/work/review/audit_orders")
lines = open(SRC, encoding="utf-8").read().split("\n")
start = next(i for i, l in enumerate(lines) if l.startswith("## 八、"))
START = re.compile(r"^(\d+\.\s|### H\d+|- \[|\d+\.\s*\[)")
blocks, cur, seg, secsev = [], None, (1, 20), ""
for l in lines[start:]:
    m = re.match(r"^# 《大唐》第(\d+)\D+(\d+)章", l)
    if m: seg = (int(m.group(1)), int(m.group(2)))
    hm = re.match(r"^#+\s*.*?([高中低])(?:严重度)?\s*[（(]", l) or re.match(r"^#+\s*([高中低])\b", l)
    if l.startswith("#"): secsev = hm.group(1) if hm else ("" if not l.startswith("### H") else secsev)
    if l.startswith("#") and not l.startswith("### H"):
        if cur: blocks.append(cur); cur = None
        if "梗概" in l: cur = None
        continue
    if START.match(l.strip()):
        if cur: blocks.append(cur)
        cur = {"seg": seg, "text": l.strip(), "secsev": secsev}
    elif re.match(r"^\|\s*\d+\s*\|", l.strip()) and re.search(r"\|\s*[高中低]\s*\|", l):
        if cur: blocks.append(cur)
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        blocks.append({"seg": seg, "text": "第" + cells[1] + "章｜" + "｜".join(cells[2:])}); cur = None
    elif cur and l.strip():
        if l.strip().startswith("|"): continue
        cur["text"] += "\n" + l.strip()
    elif cur and not l.strip() and cur["text"].count("\n") > 6:
        blocks.append(cur); cur = None
if cur: blocks.append(cur)
def chs(t, seg):
    out = []
    for m in re.finditer(r"第?(\d{1,3})(?:\s*[-–—→、/～~]\s*(\d{1,3}))?\s*章?", t[:160]):
        a = int(m.group(1)); b = int(m.group(2)) if m.group(2) else a
        if not (1 <= a <= 320): continue
        if b < a or b - a > 25: b = a
        for n in range(a, b + 1):
            if n not in out: out.append(n)
    out = [n for n in out if seg[0] - 25 <= n <= seg[1] + 25] or [seg[0]]
    return out
orders, n_items, sev_ct = {}, 0, {"高": 0, "中": 0, "低": 0, "?": 0}
for b in blocks:
    t = b["text"]
    if len(t) < 25: continue
    s = re.search(r"[｜|]\s*([高中低])\s*[｜|\]*]|严重度[:：]?\s*([高中低])|([高中低])严重", t)
    sev = next((g for g in (s.groups() if s else ()) if g), "?")
    if sev == "?": sev = b.get("secsev") or "?"
    c = chs(re.sub(r"^(?:\d+\.\s*|### H\d+\s*|- )", "", t), b["seg"]); n_items += 1; sev_ct[sev] += 1
    for n in c:
        orders.setdefault(n, []).append({"sev": sev, "primary": c[0], "chapters": c, "text": t[:1200]})
os.makedirs(OUT, exist_ok=True)
for n, items in orders.items():
    items.sort(key=lambda x: "高中低?".index(x["sev"]))
    json.dump({"n": n, "items": items}, open(os.path.join(OUT, f"{n:03d}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
summ = {"items": n_items, "sev": sev_ct, "chapters_with_orders": len(orders),
        "missing": [n for n in range(1, 321) if n not in orders]}
json.dump(summ, open(os.path.join(OUT, "summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(summ, ensure_ascii=False))
